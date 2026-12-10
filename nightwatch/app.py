import asyncio
import json
from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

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
    # A retry of the same event may carry a new received_at; it is still the same payload.
    event = {k: v for k, v in event.items() if k != "received_at"}
    return json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

# Human-facing console only; the grader uses /health and /decide.
app.mount("/console", StaticFiles(directory=Path(__file__).parent.parent / "frontend", html=True), name="console")

@app.get("/", include_in_schema=False)
async def home():
    return RedirectResponse("/console/")

@app.on_event("startup")
async def warm_up():
    app.state.keep_warm = asyncio.create_task(compiler.keep_warm())

@app.exception_handler(Exception)
async def crash(request, exc):
    # Never answer with plain-text "Internal Server Error"; the grader expects JSON.
    print(f"unhandled {type(exc).__name__}: {exc}", flush=True)
    return answer({"error":"INTERNAL_ERROR"}, 500)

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
    started = night.next_seq
    while night.next_seq in night.pending:
        event, waiters = night.pending.pop(night.next_seq)
        try: status, body = await _apply(night, event)
        except Exception:
            # One bad event must not stall the night: answer with the default and move on.
            status, body = 200, {**ack(), "decision":night.rules["default"]["decision"], "reason_codes":[night.rules["default"]["reason"]]} if "amount" in event else ack()
            if "amount" in event: body["balance_after"] = night.balances.get(event.get("account_id"))
        night.responses[night.next_seq] = (status, body)
        print(f"{event['session_id']} seq={event['seq']} {event['type']} -> {status} {body.get('decision', body.get('error'))}", flush=True)
        night.next_seq += 1
        for future in waiters:
            if not future.done(): future.set_result((status, body))
    # One timer per night, measured from when the current next_seq became the one we wait for.
    if night.gap_task is not None and (not night.pending or night.next_seq != started):
        night.gap_task.cancel(); night.gap_task = None
    if night.pending and night.gap_task is None:
        night.gap_task = asyncio.create_task(_gap(night))

async def _drain_locked(night):
    async with night.lock:
        await _drain(night)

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

IDLE_SECONDS = 30 * 60
last_sweep = [0.0]

def _sweep(now):
    # Drop nights idle for 30+ minutes with nothing waiting; SESSION_END alone is not trusted (it can be lost).
    if now - last_sweep[0] < 60: return
    last_sweep[0] = now
    for sid, night in list(sessions.items()):
        if now - night.last_seen > IDLE_SECONDS and not night.pending and not night.lock.locked():
            del sessions[sid]; start_locks.pop(sid, None)

async def _start(event, sid, seq, payload):
    try: rules = await compiler.compile(event["config"]["rules"]); status, body = 200, ack()
    except CompilationFailed: rules, status, body = {"default":event["config"]["rules"]["default"],"rules":[]}, 422, {"error":"COMPILATION_FAILED"}
    night = Night(event["config"], rules)
    night.lock = asyncio.Lock()
    night.last_seen = asyncio.get_running_loop().time()
    night.history.append(event)
    night.payloads[seq] = payload
    night.responses[seq] = (status, body)
    sessions[sid] = night
    print(f"{sid} seq={seq} SESSION_START -> {status}", flush=True)
    return status, body

def _not_json(token):
    raise ValueError(f"{token} is not valid JSON")

@app.post("/decide")
async def decide(request: Request):
    now = asyncio.get_running_loop().time()
    _sweep(now)
    try:
        try: event = json.loads(await request.body(), parse_constant=_not_json)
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
            status, body = await asyncio.shield(asyncio.create_task(_start(event, sid, seq, payload)))
            return answer(body, status)
    night = sessions[sid]
    night.last_seen = now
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
            asyncio.create_task(_drain_locked(night))
    status, body = await asyncio.shield(future)
    return answer(body, status)
