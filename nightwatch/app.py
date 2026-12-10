import asyncio
import json
from collections import defaultdict

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .compiler import RuleCompiler, CompilationFailed
from .engine import Night, ack
from .validation import BadEvent, validate

app = FastAPI(title="Night Watch")
sessions = {}
compiler = RuleCompiler()
start_locks = defaultdict(asyncio.Lock)

def answer(body, status=200):
    return JSONResponse(body, status_code=status)

def error(code):
    return answer({"error":code}, 409 if code in {"PAYLOAD_MISMATCH","STALE_SEQ"} else 422 if code == "COMPILATION_FAILED" else 400)

def canonical(event):
    return json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

@app.get("/health")
async def health():
    return {"status":"ok"}

async def _apply(night, event):
    if event["type"] == "RULES_UPDATE":
        try: event["_compiled"] = await compiler.compile(event["rules"])
        except CompilationFailed:
            night.history.append(event)
            return 422, {"error":"COMPILATION_FAILED"}
    return 200, night.process(event)

async def _drain(night):
    while night.next_seq in night.pending:
        event, waiters = night.pending.pop(night.next_seq)
        status, body = await _apply(night, event)
        night.responses[night.next_seq] = (status, body)
        night.next_seq += 1
        for future in waiters:
            if not future.done(): future.set_result((status, body))
    if night.pending and night.gap_task is None:
        night.gap_task = asyncio.create_task(_gap(night))
    elif not night.pending and night.gap_task is not None:
        night.gap_task.cancel(); night.gap_task = None

async def _gap(night):
    try:
        await asyncio.sleep(night.config["gap_timeout_ms"] / 1000)
        async with night.lock:
            night.gap_task = None
            if night.pending:
                night.next_seq = min(night.pending)
                await _drain(night)
    except asyncio.CancelledError:
        return

@app.post("/decide")
async def decide(request: Request):
    try:
        try: event = await request.json()
        except Exception: raise BadEvent("MALFORMED_JSON") from None
        validate(event, sessions)
    except BadEvent as exc:
        return error(exc.code)
    sid, seq = event["session_id"], event["seq"]
    payload = canonical(event)
    if event["type"] == "SESSION_START":
        async with start_locks[sid]:
            if sid in sessions:
                night = sessions[sid]
                if seq in night.payloads:
                    if night.payloads[seq] != payload: return error("PAYLOAD_MISMATCH")
                    status, body = night.responses[seq]
                    return answer(body, status)
                return error("STALE_SEQ")
            try: rules = await compiler.compile(event["config"]["rules"]); status, body = 200, ack()
            except CompilationFailed: rules, status, body = {"default":event["config"]["rules"]["default"],"rules":[]}, 422, {"error":"COMPILATION_FAILED"}
            night = Night(event["config"], rules)
            night.lock = asyncio.Lock()
            night.history.append(event)
            night.payloads[seq] = payload
            night.responses[seq] = (status, body)
            sessions[sid] = night
            return answer(body, status)
    night = sessions[sid]
    async with night.lock:
        if seq in night.payloads:
            if night.payloads[seq] != payload: return error("PAYLOAD_MISMATCH")
            if seq in night.responses:
                status, body = night.responses[seq]
                return answer(body, status)
            future = asyncio.get_running_loop().create_future()
            night.pending[seq][1].append(future)
        elif seq < night.next_seq:
            return error("STALE_SEQ")
        else:
            future = asyncio.get_running_loop().create_future()
            night.payloads[seq] = payload
            night.pending[seq] = (event, [future])
            await _drain(night)
    status, body = await future
    return answer(body, status)
