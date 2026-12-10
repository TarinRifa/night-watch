# Night Watch RUET backend

Python 3.12 FastAPI service for the RUET CSE Fest Night Watch preliminary. The graded API is `GET /health` and `POST /decide`. Opening the base URL (`/`, redirects to `/console/`) shows a small duty console: it replays a night file such as Night 0 against `/decide`, checks each answer against the expected one, and sends single raw events (including invalid ones) by hand. It is plain HTML and JavaScript in `frontend/` with no build step.

## Run locally

```bash
python3.12 -m venv .venv
# activate the environment, then:
pip install -r requirements-dev.txt
export GEMINI_API_KEY='your-key-from-Google-AI-Studio'
export GEMINI_MODEL='gemini-3.5-flash-lite'
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
pytest -q
```

For local use, put your replacement key after `GEMINI_API_KEY=` in the private `.env` file; the app loads it automatically. On PowerShell, you may instead set `$env:GEMINI_API_KEY` and `$env:GEMINI_MODEL`. Keep the key in deployment environment variables, not in Git. The offline compiler covers only the published Night 0 wording. Gemini is needed for other spoken rules.

## Deploy

The Dockerfile runs one Uvicorn worker and honors the host's `PORT`. Import this repository as a Render Blueprint using `render.yaml`, or build the same Dockerfile on another HTTPS host. The Blueprint selects one paid `0.5c-512mb` instance in Singapore. Set `GEMINI_API_KEY` in the host's secret settings and optionally set `GEMINI_MODEL`. Check `/health`, replay Night 0, and keep the service running through the required evaluation period. Do not use multiple workers or replicas: session state is process memory. A restart loses active nights.

## Design

`nightwatch.app` owns request handling, per-session locks, pending sequence slots, gap timers, and stored responses. `validation` checks request shape and account references before a sequence slot is taken. `engine` applies credits, debits, holds, analyst verdicts, freeze, and rule outcomes. `features` implements the published fact and feature table from processed sequence history. `compiler` caches a hash of each ruleset and compiles spoken rules using `google-genai` structured JSON; outputs are checked for tree shape, types, and outcome words before the deterministic engine evaluates them.

The supplied Night 0 fixture is in `tests/night0.json`. Tests cover its out-of-order wave, duplicate and mismatch responses, gap timeout, hold capacity, internal transfer settlement, freeze, and selected feature semantics. A separate live check confirmed Gemini API access and compilation of a simple spoken rule with `gemini-3.5-flash-lite`; the automated tests do not require a key.

## Credits and contest guidance

Framework and libraries: FastAPI, Uvicorn, HTTPX, pytest, and Google's `google-genai`. OpenAI Codex and Anthropic Claude (Claude Code) were used as AI coding assistants. The console uses the IBM Plex Sans and IBM Plex Mono fonts from Google Fonts. The official problem statement, rule language, and Night 0 fixture were supplied by the participant. The public [RUET AI Hackathon rulebook](https://csefest.ruet.ac.bd/media/documents/2026-12/968f6c68-e94f-43de-a58d-06efd47c7ff7.pdf) requires crediting libraries and AI assistants, regular commits to a new repository, and an unchanged deployed API after the deadline. Verify the separate `Night_Watch_Participant_Guidelines` with the organizers; it was not supplied with the three files available here.
