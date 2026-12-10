# Night Watch

A fraud rule engine for a bank's overnight shift, built for Mission 01 of the BYTE CITY AI Hackathon (RUET CSE Fest 2K27).

The service receives a night of banking events, which may arrive late, more than once or out of order. It processes them strictly by sequence number and answers each one with a decision. The bank's fraud rules arrive as plain English; Gemini compiles each rule into an exact condition, and a deterministic engine applies it to a per-night ledger.

- `GET /health` returns `{"status":"ok"}`.
- `POST /decide` takes one event and returns its decision or error. This is the graded API.
- `GET /` redirects to `/console/`, a small duty console for people. It replays a night file such as Night 0 against `/decide`, compares each answer with the expected one, and sends single events by hand, including invalid ones.

## Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| Web framework and server | FastAPI on Uvicorn, one worker |
| State | In memory, keyed by session; no database |
| Rule compiler (AI) | Google Gemini `gemini-3.5-flash-lite` through the `google-genai` SDK, JSON output, temperature 0 |
| Console | One HTML file with plain JavaScript in `frontend/`, no build step |
| Tests | pytest, HTTPX |
| Hosting | Docker on Render (`render.yaml`), one instance |

## Run locally

```bash
python3.12 -m venv .venv
# activate the environment, then:
pip install -r requirements-dev.txt
cp .env.example .env        # then put your Gemini key(s) in .env
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

Open http://127.0.0.1:8000 for the console.

Environment variables (read from `.env` locally, from the host's secret settings in production; never commit keys):

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Required for rule texts outside the built-in Night 0 wording |
| `GEMINI_API_KEY_2` | Optional second key from another Google project; used for backup and retry requests |
| `GEMINI_MODEL` | Defaults to `gemini-3.5-flash-lite` |

## Tests

```bash
pytest -q                                  # unit tests, no key needed
python tests/scenarios.py                  # live checks against http://127.0.0.1:8000
python tests/scenarios.py https://<host>   # the same checks against a deployment
```

The unit tests cover the Night 0 fixture (`tests/night0.json`), duplicates and payload mismatches, the gap timer and stale sequences, hold capacity, analyst verdicts, freezes, internal transfers, rule ordering and empty conditions, crash recovery, dropped connections and the compiler's caching and retries. `tests/scenarios.py` runs 74 checks over HTTP: validation codes, all event types, out-of-order waves, 30 concurrent withdrawals, isolation between nights and live rule updates. `tests/wording_check.py` sends tricky rule wordings to Gemini and compares the compiled conditions.

## Deploy

The Dockerfile runs one Uvicorn worker and listens on the host's `PORT`. On Render, import the repository as a Docker web service using `render.yaml`, then set `GEMINI_API_KEY` (and optionally `GEMINI_API_KEY_2`) in the service's environment. Check `/health` and run `tests/scenarios.py` against the live URL.

Keep exactly one instance and one worker: each night's state lives in process memory, so a restart or a second instance loses nights in progress. Use a plan that does not sleep when idle, and turn off auto-deploy after the final deploy so the service stays unchanged through the evaluation period.

## How it works

- `nightwatch/app.py` handles requests: per-session locks, the reorder buffer and gap timer, stored responses for duplicates, idle-night cleanup after 30 minutes, and a JSON answer even on unexpected errors. Each event is processed in its own task, so a dropped connection cannot leave it half done.
- `nightwatch/validation.py` checks each event's shape and returns the exact 400 code before the event takes its sequence slot.
- `nightwatch/engine.py` runs the decision pipeline: money in, frozen account, funds, rules, hold capacity, freeze, then the money effect. It also applies analyst verdicts and tracks confirmed fraudulent payees.
- `nightwatch/features.py` computes every fact and feature in the published keyword table from the night's history.
- `nightwatch/compiler.py` turns each rule's English into a condition. The outcome (decision, reason, freeze, stop) is read from the rule's fixed wording; only the condition comes from Gemini, and it is checked against the keyword table and operator list before use. Results are cached by rule text, concurrent requests for the same text share one call, and slow or failed calls are retried on the other key within a 7.2-second budget.

## AI models and tools used

- **In the product:** Google Gemini `gemini-3.5-flash-lite` compiles rule texts into conditions. Only rule texts are sent to it, never event data.
- **AI coding assistants:** OpenAI Codex and Anthropic Claude (Claude Code) were used to write and test the code, as the rulebook requires us to disclose.

## Credits

- Libraries: FastAPI, Uvicorn, Google `google-genai`, python-dotenv, HTTPX and pytest.
- Console fonts: Newsreader, Public Sans and JetBrains Mono, from Google Fonts.
- The problem statement, rule language, keyword table and Night 0 fixture are from the BYTE CITY organisers.
