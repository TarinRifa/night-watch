# Night Watch implementation status

Updated: 10 December 2026. This document records what has been completed in this repository and what remains before the RUET online preliminary submission. `[x]` means completed and verified where a result is stated; `[ ]` means still to do.

## Completed, in implementation order

### 1. Read the task and choose the architecture

- [x] Read the supplied `Night_Watch_Problem_Statement.pdf`, `Night_Watch_Rule_Language.pdf`, and `Night_Watch_Night_0.json` completely before coding.
- [x] Check the public [RUET AI Hackathon rulebook](https://csefest.ruet.ac.bd/media/documents/2026-12/968f6c68-e94f-43de-a58d-06efd47c7ff7.pdf) for repository, AI assistant, and submission rules.
- [x] Choose Python 3.12, FastAPI, a modular monolith, one Uvicorn worker, process-local session state, and no frontend. The grader calls `GET /health` and `POST /decide`.

### 2. Create the backend project

- [x] Add `main.py`, the `nightwatch` package, dependency lists, `.gitignore`, `.env.example`, Dockerfile, Render configuration, and README.
- [x] Add a private local `.env` and load it with `python-dotenv`. Git ignores `.env`; it is absent from the GitHub commit. Set `GEMINI_API_KEY` and `GEMINI_MODEL` there for local use.

### 3. Implement the banking engine

- [x] Isolate balances, event history, holds, frozen accounts, analyst capacity, fraud-confirmed payees, rules, and responses by `session_id`.
- [x] Validate event envelopes, timestamps, required fields, event types, enum values, positive amounts, and account references before an invalid event can take a sequence slot.
- [x] Implement incoming credits, available-balance checks, debits, HOLD reservations, hourly HOLD capacity, and the HOLD-to-APPROVE capacity override.
- [x] Implement INTERNAL transfer receiver credits, analyst LEGIT capture, FRAUD release, repeated verdict handling, payee fraud confirmation, and permanent account FREEZE.
- [x] Compute published event facts, built-in facts, and history features from processed events in sequence order. Rule updates can read earlier history.
- [x] Evaluate condition trees deterministically with strict JSON types, missing-fact behavior, Unicode NFC case-insensitive substring matching, priority order, and stop flags.

### 4. Implement spoken-rule compilation and sequencing

- [x] Add a small deterministic parser for common SIM-swap wording and Gemini compilation for other spoken rules through `google-genai` JSON output.
- [x] Cache compiled rulesets by a hash of their contents and validate Gemini output shape, operators, types, outcome words, freeze, and stop flags before use.
- [x] Replace rules on `RULES_UPDATE`, retaining the previous ruleset if compilation fails. A compilation failure takes its sequence turn and returns `422 COMPILATION_FAILED`.
- [x] Add per-session asynchronous locks, pending sequence slots, a configurable gap timer, duplicate response replay, payload-mismatch detection, and stale-sequence rejection.

### 5. Verify locally and connect GitHub

- [x] Replay all seven official Night 0 deliveries, including the out-of-order wave, against the running HTTP API: **7/7 expected responses matched**.
- [x] Run the automated tests covering Night 0, duplicates, gaps, holds, INTERNAL settlement, freeze, validation, and selected facts: **6 tests passed** on the last run.
- [x] Verify a live Gemini request returns `READY` and a simple spoken rule compiles correctly with `gemini-3.5-flash-lite`. The earlier `gemini-2.5-flash` setting was rejected by Google and was replaced.
- [x] Run the service locally on `http://127.0.0.1:8000` and verify `GET /health` returns HTTP 200 with `{"status":"ok"}`. FastAPI's interactive documentation is at `/docs`.
- [x] Create the private [TarinRifa/night-watch](https://github.com/TarinRifa/night-watch) GitHub repository and push the backend. The latest implementation commit before this document is `be7d7ad` on `main`.

## Remaining work, in priority order

### Contest and team setup

- [ ] Obtain and read the separate `Night_Watch_Participant_Guidelines` file mentioned by the problem statement. It was not among the three files available to this project; the public rulebook has been checked.
- [ ] Invite the intended collaborator **only if they are a member of the registered team**. The repository can remain private while teammates collaborate. Do not share the problem or solution with other teams during the live round.
- [ ] Replace the Gemini key that was pasted into chat, then update the local `.env` and later the hosting provider's secret setting. Never commit a key.

### Hardening before submission

- [ ] Test more spoken rules and paraphrases, nested `all`/`any`/`not` conditions, every published feature, rule updates, and multiple matching rules. The live Gemini check covered one simple rule; hidden contest rules are not available.
- [ ] Expand request and sequencing tests for about 30 concurrent requests, duplicate requests while pending, invalid events followed by valid events at the same sequence, missing sequences, and the eight-second response limit.
- [ ] Review the rule engine against additional organizer examples if provided. Night 0 and the current unit tests do not establish correctness for every hidden night.

### Public deployment and submission

- [ ] Deploy the Docker service to a stable **public HTTPS** host. Keep exactly one worker and one replica because sessions are currently stored in memory. Configure `GEMINI_API_KEY` as a host secret and `GEMINI_MODEL=gemini-3.5-flash-lite`.
- [ ] Test the deployed `/health` and `/decide` endpoints, replay Night 0 against the deployed URL, and check response time and concurrent-night behavior there. Localhost is not an accepted submission URL.
- [ ] Submit the HTTPS base URL, GitHub repository URL, deployed commit hash, and required explanation video through the official form before the stated deadline. Check the latest organizer instructions for the exact form and repository-access method.
- [ ] After the deadline, make the repository public **or** grant the organizers access, as required by the rulebook. Keep the deployed API online and unchanged through the announced evaluation period. The public rulebook says through finalist announcement on **14 December 2026, 10:00 PM Bangladesh time**; confirm any update in the separate participant guidelines.

## Current limits

- Session state is in memory. A restart loses active nights; SQLite recovery was intentionally deferred until the core behavior worked.
- Gemini rule translation has strict local validation, but only one new live rule was checked. Test broader organizer wording before relying on hidden-case accuracy.
- The local server and its `/docs` page are for development. They do not satisfy the public HTTPS deployment requirement.
