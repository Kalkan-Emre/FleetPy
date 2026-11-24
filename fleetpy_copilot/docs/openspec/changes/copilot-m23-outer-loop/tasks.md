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

- [ ] 5.1 Implement `session/controller.py::run_turn(...)` wrapping unchanged `generate_config(prompt, provider, constant=confirmed, tracer=span("turn"))`; merge candidate via `apply_mutation(..., source="agent")` (depends on 1.3) (ref: "The controller drives the outer loop over the unchanged inner engine")
- [ ] 5.2 Classify outcomes: `GeneratedConfig`→status ready; `NeedsInput`→surface slots; failures surfaced truthfully (ref: same)
- [ ] 5.3 Option A: append follow-up free text to prior intent; re-inject continuity as `constant` + one-line summary; assert no transcript sent to provider (ref: "Option A free-text follow-ups", "The controller re-injects continuity without a transcript")

## 6. tests — controller

- [ ] 6.1 Integration (MockProvider): scripted multi-turn conversation under-specified→`NeedsInput`→answer→`GeneratedConfig`, with carried confirmed containing both turns' values (ref: "A multi-turn conversation reaches a config")
- [ ] 6.2 Unit: a bad re-parse becomes correction/`NeedsInput`, never a `GeneratedConfig` with a bad value (ref: "A bad parse cannot become a bad config")
- [ ] 6.3 Regression: provider prompt payload carries no prior-turn transcript (stateless-provider guarantee)
- [ ] 6.4 Suite green (commit gate)

## 7. session/changeawareness + session/gaps

- [ ] 7.1 Implement `session/changeawareness.py` — pure detector over param_history: ≥2 changes, change-after-confirm, revert→sweep-candidate; reports which param + why; no side effects (ref: "Deterministic churn detection…", "Revert detection…", "Detection has no side effects on the config")
- [ ] 7.2 Wire the controller to raise a clarifying follow-up on a flag instead of silent overwrite (depends on 5.2) (ref: "A flag drives a clarifying follow-up, never a silent choice")
- [ ] 7.3 Implement `session/gaps.py` — surface/track/resolve LLM-flagged knowledge gaps, distinct from mandatory slots; enforce no-double-ask (ref: "Knowledge gaps are first-class…", "Knowledge gaps are distinct from schema-mandatory slots")

## 8. tests — change-awareness + gaps

- [ ] 8.1 Unit: exact flag conditions (5,10,8→flag; single set→no flag; change-after-confirm→flag; A→B→A→revert/sweep-candidate)
- [ ] 8.2 Unit: detector mutates nothing (confirmed/history/pipeline untouched)
- [ ] 8.3 Unit: mandatory stays a `Slot` (blocking), advisory stays a `knowledge_gap` (non-blocking); a param never appears in both the same turn; open gap does not block `GeneratedConfig`
- [ ] 8.4 Suite green (commit gate)

## 9. service — /sessions* routes + SSE (additive)

- [ ] 9.1 Add `sse-starlette` import-guarded in `service/service.py` (like the FastAPI guard); declare the dep in `requirements.txt` + `environment.yml` pip: block + `fleetpy_copilot/requirements.txt` (reconcile the missing `requirements-test.txt` reference) (ref: design Open Question)
- [ ] 9.2 Add routes `POST /sessions`, `GET /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/turn` (SSE), `PATCH /sessions/{id}/config`, `POST /sessions/{id}/run`; keep `POST /generate` + `GET /health` intact (depends on 5.x, 3.x) (ref: "Streamed turns update chat and artifact", "Direct inline config editing…", "One-click Run…")
- [ ] 9.3 v1 Run: serialize CSVs via `core.serialize.write_config_pair` into `studies/`, set status `run`, persist; do NOT launch a sim (ref: "One-click Run writes the config and saves the session (v1)")

## 10. tests — service

- [ ] 10.1 Integration: `/sessions*` via `httpx.AsyncClient` + `ASGITransport` + MockProvider; cumulative "through step N" turn flow; PATCH edit goes through `apply_mutation(source=user)` and re-validates (ref: "Inline edit updates server state")
- [ ] 10.2 Unit: core imports without `sse-starlette` installed (confined dependency) (ref: "Core has no UI dependency")
- [ ] 10.3 Unit: Run gated on readiness; Run writes CSVs + saves, no sim launched
- [ ] 10.4 Suite green (commit gate)

## 11. service/static — the 3-pane chat GUI

- [ ] 11.1 Build `service/static/index.html` (+ small `app.js`/`app.css`): 3-pane CSS grid — session sidebar | chat thread | config panel; serve via `StaticFiles` (ref: "Three-pane chat UI served by the existing service")
- [ ] 11.2 Chat thread: scrollable history, composer, SSE-streamed replies, clarification questions rendered as copilot turns (ref: "Streamed turns update chat and artifact", "Scrollable history")
- [ ] 11.3 Config panel: params grouped by module, annotated valid/defaulted/invalid/missing-mandatory; click-to-edit → `PATCH …/config`; lock/pin; Rules tab with dry-run badge; Run button enabled on `ready` (ref: "Direct inline config editing…", "Visible rule layer and honest dry-run badge")
- [ ] 11.4 Sidebar: list past sessions (click to load) + new-study scope picker

## 12. live + E2E verification

- [ ] 12.1 Live service: run `COPILOT_PROVIDER=mock python -m fleetpy_copilot`, drive `/sessions*`, read the colorful trace + `logs/req-*.json`
- [ ] 12.2 Live GUI (chrome-devtools MCP): new session → send message → watch stream + panel fill → scroll history → inline-edit a param (state updates + re-validate) → change a param twice (clarification fires) → Run on ready
- [ ] 12.3 Add one Playwright happy-path E2E asserting the dry-run badge == actual `dryrun.py` verdict on `ir_only`; skip-if-unavailable; declare `pytest-playwright` (optional dev) in manifests (ref: "Badge equals the real pipeline verdict")
- [ ] 12.4 Suite green under `.venv` (and confirm collection under conda if deps changed)

## 13. docs — update canonical docs + diagrams, archive the change

- [ ] 13.1 Update `/Users/I776244/Desktop/IDP/docs/copilot/` 02 (state model as-built), 05 (flip M2.3→BUILT; fix stale 313→current count), 01 (M2.3 ✅; v1 Run scope + documented full-loop future), 06 (UI as-built; flip ⬜ testing rows that are now ✅)
- [ ] 13.2 Update HTML diagrams (`fleetpy-copilot-architecture.html`, `validation-layer-diagram.html`) to show the outer loop / session layer / GUI
- [ ] 13.3 Re-copy the updated docs into the gitignored `fleetpy_copilot/docs/copilot/`
- [ ] 13.4 Document the full-loop future requirement (Run launches `run_scenarios.py` + streams progress) in design.md / doc 01
- [ ] 13.5 Archive the OpenSpec change (`openspec-archive-change`) once implementation is complete and the suite is green
