<!-- Local-only (WORKFLOW.md): NO manifest.yaml, NO per-component branches, NO PRs/push.
     A group is "done" when code + tests are written AND the suite passes:
       .venv/bin/python -m pytest fleetpy_copilot/tests -q   (the commit gate).
     Each group is one tested checkpoint, committed on branch `copilot`. -->

## 1. session/state — 3-tier state + single mutation path

- [x] 1.1 Create `session/__init__.py` and `session/state.py` with `SessionState`, `ValueEvent`, `ChangeRequest`, `KnowledgeGap` dataclasses (ref: Requirement "Three-tier session state object", "Change-request tracking as first-class state")
- [x] 1.2 Implement JSON (de)serialization with lossless round-trip of confirmed, history, change_requests, knowledge_gaps (ref: "State round-trips through JSON")
- [x] 1.3 Implement `apply_mutation(state, changes, source)` — the single path: append provenance-tagged history, update confirmed, emit mutation records (ref: "Single provenance-tagged mutation path")
- [x] 1.4 Implement change-request satisfaction check (flip `applied` when a mutation fulfills a request) (ref: "Change-request tracking as first-class state")

## 2. tests — session/state

- [x] 2.1 Unit: JSON round-trip equality; `apply_mutation` provenance (agent vs user); confirmed merge order (scenario overrides constant)
- [x] 2.2 Hypothesis property: history never loses a repeated value (A→B→A keeps all three events in order) (ref: "History never loses a repeated change")
- [x] 2.3 Unit: a satisfied change-request is marked applied; an unsatisfied one stays open
- [x] 2.4 Suite green: `.venv/bin/python -m pytest fleetpy_copilot/tests -q`

## 3. session/store — SQLite persistence

- [x] 3.1 Implement `session/store.py` (stdlib `sqlite3`) with idempotent schema creation for the 4 tables `sessions`/`messages`/`session_state`/`mutations` (ref: "SQLite persistence with four tables")
- [x] 3.2 Implement CRUD: create session, upsert serialized state, append message + mutation rows, load-by-id, list sidebar rows (depends on 1.2 — state serialization) (ref: "A turn writes message, state, and mutation rows", "Sessions survive restart and drive the sidebar")
- [x] 3.3 Keep the transcript distinct from the fine-tuning JSONL corpus and the per-request trace files (ref: "The transcript is memory, not training data or trace")

## 4. tests — session/store

- [x] 4.1 Unit: idempotent init (open twice, no error, 4 tables present)
- [x] 4.2 Integration: create → advance → simulate restart (new store on same file) → reload-by-id equals pre-restart state; transcript intact (ref: "Reload after restart")
- [x] 4.3 Unit: sidebar listing returns one row per session with title/status/updated/summary
- [x] 4.4 Suite green (commit gate)

## 5. session/controller — the outer loop

- [x] 5.1 Implement `session/controller.py::run_turn(...)` wrapping unchanged `generate_config(prompt, provider, constant=confirmed, tracer=span("turn"))`; merge candidate via `apply_mutation(..., source="agent")` (depends on 1.3) (ref: "The controller drives the outer loop over the unchanged inner engine")
- [x] 5.2 Classify outcomes: `GeneratedConfig`→status ready; `NeedsInput`→surface slots; failures surfaced truthfully (ref: same)
- [x] 5.3 Option A: append follow-up free text to prior intent; re-inject continuity as `constant` + one-line summary; assert no transcript sent to provider (ref: "Option A free-text follow-ups", "The controller re-injects continuity without a transcript")

## 6. tests — controller

- [x] 6.1 Integration (MockProvider): scripted multi-turn conversation under-specified→`NeedsInput`→answer→`GeneratedConfig`, with carried confirmed containing both turns' values (ref: "A multi-turn conversation reaches a config")
- [x] 6.2 Unit: a bad re-parse becomes correction/`NeedsInput`, never a `GeneratedConfig` with a bad value (ref: "A bad parse cannot become a bad config")
- [x] 6.3 Regression: provider prompt payload carries no prior-turn transcript (stateless-provider guarantee)
- [x] 6.4 Suite green (commit gate)

## 7. session/changeawareness + session/gaps

- [x] 7.1 Implement `session/changeawareness.py` — pure detector over param_history: ≥2 changes, change-after-confirm, revert→sweep-candidate; reports which param + why; no side effects (ref: "Deterministic churn detection…", "Revert detection…", "Detection has no side effects on the config")
- [x] 7.2 Wire the controller to raise a clarifying follow-up on a flag instead of silent overwrite (depends on 5.2) (ref: "A flag drives a clarifying follow-up, never a silent choice")
- [x] 7.3 Implement `session/gaps.py` — surface/track/resolve LLM-flagged knowledge gaps, distinct from mandatory slots; enforce no-double-ask (ref: "Knowledge gaps are first-class…", "Knowledge gaps are distinct from schema-mandatory slots")

## 8. tests — change-awareness + gaps

- [x] 8.1 Unit: exact flag conditions (5,10,8→flag; single set→no flag; change-after-confirm→flag; A→B→A→revert/sweep-candidate)
- [x] 8.2 Unit: detector mutates nothing (confirmed/history/pipeline untouched)
- [x] 8.3 Unit: mandatory stays a `Slot` (blocking), advisory stays a `knowledge_gap` (non-blocking); a param never appears in both the same turn; open gap does not block `GeneratedConfig`
- [x] 8.4 Suite green (commit gate)

## 9. service — /sessions* routes + SSE (additive)

- [x] 9.1 SSE via Starlette's built-in `StreamingResponse` (no new dependency — `sse-starlette` dropped; keeps env-agnostic story simple). No manifest change needed.
- [x] 9.2 Add routes `POST /sessions`, `GET /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/turn` (SSE), `PATCH /sessions/{id}/config`, `POST /sessions/{id}/lock`, `POST /sessions/{id}/run`; keep `POST /generate` + `GET /health` intact (depends on 5.x, 3.x) (ref: "Streamed turns update chat and artifact", "Direct inline config editing…", "One-click Run…")
- [x] 9.3 v1 Run: serialize CSVs via `core.serialize.write_config_pair` into `studies/`, set status `run`, persist; do NOT launch a sim (ref: "One-click Run writes the config and saves the session (v1)")

## 10. tests — service

- [x] 10.1 Integration: `/sessions*` via FastAPI TestClient + MockProvider; multi-turn flow; PATCH edit goes through `apply_mutation(source=user)` and re-validates; agent-turn mutations reach the ledger (ref: "Inline edit updates server state")
- [x] 10.2 Unit: core (`pipeline.generate`) does not import the session HTTP layer (confined dependency) (ref: "Core has no UI dependency")
- [x] 10.3 Unit: Run gated on readiness; Run writes CSVs + saves, no sim launched; SSE stream emits event: result
- [x] 10.4 Suite green (commit gate)

## 11. service/static — the 3-pane chat GUI

- [x] 11.1 Build `service/static/index.html` (self-contained: inline CSS + Alpine.js via CDN, vanilla fetch/SSE): 3-pane CSS grid — session sidebar | chat thread | config panel; served via `StaticFiles(html=True)` mounted at `/` (API routes take precedence) (ref: "Three-pane chat UI served by the existing service")
- [x] 11.2 Chat thread: scrollable history, composer, SSE-streamed replies (parsed from the StreamingResponse), clarification questions + knowledge gaps rendered as the copilot's turns (ref: "Streamed turns update chat and artifact", "Scrollable history")
- [x] 11.3 Config panel: params sorted, click-to-edit → `PATCH …/config`; lock/pin → `/lock`; Rules tab with validation + dry-run badge (reflects real pipeline status); Run button enabled on `ready` (ref: "Direct inline config editing…", "Visible rule layer and honest dry-run badge")
- [x] 11.4 Sidebar: list past sessions (click to load) + new-study scope picker (IR-only / Pooling / Blank)

## 12. live + E2E verification

- [x] 12.1 Live service: ran `python -m fleetpy_copilot` (mock), drove `/health`, `/sessions`, `/sessions/{id}/turn` (streamed + non-streamed), `/config`, `/run`; read the colorful trace + logs
- [x] 12.2 Live GUI click-through: chrome-devtools MCP was NOT connected in this env, so verified via a browser-equivalent HTTP/SSE flow probe driving the exact fetch sequence the GUI JS performs (new session → send → NeedsInput → send → GeneratedConfig → inline edit → Rules data → one-click Run → CSVs on disk). All steps OK, no server errors.
- [x] 12.3 Playwright happy-path E2E asserting status→Ready + "LOADS IN FLEETPY" badge + Run reflects the real pipeline; `tests/test_gui_e2e.py`, skip-if-unavailable (playwright/chromium not installed here) (ref: "Badge equals the real pipeline verdict")
- [x] 12.4 Suite green: 392 passed / 3 skipped under `.venv`

## 13. docs — update canonical docs + diagrams, archive the change

- [x] 13.1 Updated `/Users/I776244/Desktop/IDP/docs/copilot/` 02 (state model as-built), 05 (flip M2.3→BUILT; 313→392), 01 (M2.3 ✅; v1 Run scope + documented full-loop future), 06 (UI as-built; flipped the testing rows now ✅)
- [x] 13.2 Updated `fleetpy-copilot-architecture.html` M2.3 labels/cards to BUILT (validation-layer-diagram.html needed no status change — it describes the inner loop)
- [x] 13.3 Re-copied the updated docs (01/02/05/06 + architecture.html) into the gitignored `fleetpy_copilot/docs/copilot/`
- [x] 13.4 Documented the full-loop future requirement (Run launches `run_scenarios.py` + streams progress) in design.md / doc 01 / doc 06
- [x] 13.5 Archive the OpenSpec change (`openspec archive copilot-m23-outer-loop`) — specs synced into `openspec/specs/`, change moved to `openspec/changes/archive/`
