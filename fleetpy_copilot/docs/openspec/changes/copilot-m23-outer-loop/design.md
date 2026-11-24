## Context

The copilot today is a single-shot pipeline (`pipeline/generate.py::generate_config`) behind a
stateless FastAPI service (`service/service.py`, `POST /generate`). The inner engine — provider →
5-check validate → serialize → dry-run, with a bounded repair loop (≤2 LLM calls/turn) and four typed
outcomes — is built and tested (350 passed / 2 skipped). The outer conversation loop, session state,
change-awareness, persistence, and a GUI are specified (doc 01 §M2.3, doc 02, doc 05, doc 06) but not
built. This change builds them as a new `session/` sub-package plus additive service routes and a thin
UI, **without modifying the inner engine**.

**Constraints (non-negotiable):** FleetPy `src/` stays read-only; the `Provider` stays stateless and
the `{param:value}` contract is unchanged; the closed-vocabulary validator is the authority and
dry-run (`load_simulation_environment`, never `.run()`) is the gold gate; env-agnostic (runs under
conda and pip; stdlib + pytest preferred); local-only git on branch `copilot` (WORKFLOW.md).

## Module impact

- **New `fleetpy_copilot/session/`** — the whole outer loop:
  - `state.py`: `SessionState` + `ValueEvent`/`ChangeRequest`/`KnowledgeGap`; JSON (de)serialize;
    `apply_mutation(state, changes, source)` — the single provenance-tagged merge path.
  - `changeawareness.py`: pure churn/revert detection over `param_history`.
  - `gaps.py`: knowledge-gap surfacing + resolution (distinct from mandatory slots).
  - `controller.py`: the outer-loop controller; one `run_turn(...)` that wraps the unchanged
    `generate_config(constant=confirmed, tracer=span("turn"))`, merges the candidate via
    `apply_mutation`, and classifies the outcome.
  - `store.py`: SQLite persistence (stdlib `sqlite3`), 4 tables.
- **Modified additively** — `service/service.py` gains `/sessions*` routes + SSE and serves
  `service/static/` via `StaticFiles`; `POST /generate`, `GET /health`, `handle_generate`, `make_app`
  stay intact. `service/__init__.py` re-exports new symbols. The SSE dependency is import-guarded like
  the existing FastAPI guard, so the core imports without it.
- **Unchanged** — `pipeline/generate.py` (plug-in is `constant=` + a `span("turn")`, the seam at
  `pipeline/trace.py:11-13`); all of `core/` and `llm/` reused.

Fit to the existing pipeline: the controller is a thin layer *above* `handle_generate`-style calls —
it owns memory and turn flow; the inner engine still owns every pipeline step.

## Goals / Non-Goals

**Goals:**
- A server-side controller that drives `NeedsInput → ask → merge → repeat → GeneratedConfig` across
  turns, one session = one experiment design.
- 3-tier state + two first-class fields (`change_requests`, `knowledge_gaps`) with a single mutation
  path recording provenance (agent vs user).
- Deterministic change-awareness that surfaces a clarifying follow-up instead of silent overwrite.
- SQLite persistence that survives restart and drives a chat-history sidebar.
- A thin htmx+Alpine 3-pane GUI with streamed turns, click-to-edit config, a visible rule layer, and
  a one-click Run (v1: write CSVs + save).

**Non-Goals:**
- Launching a real FleetPy simulation on Run (v1 writes CSVs + saves; the full loop is documented as
  future). Blocked by gurobi + job-management scope.
- Any change to the `Provider` protocol, the `{param:value}` contract, or the inner repair loop.
- Reviving LiteLLM / structured-decoding libs / a React SPA.
- Sending chat transcripts to the LLM (provider stays stateless).

## Decisions

### 1. Server-side controller owns state (not the client)

The controller and 3-tier state live on the server, above the stateless `generate_config`. The GUI is
thin; it posts free-text turns and renders results.

**Alternatives considered:**
- Client holds `confirmed` + history, passes `constant=` each request: rejected — state logic in JS
  is hard to unit-test, and the Run action needs server-side state anyway.

### 2. Typed `SessionState` with per-field merge rules; derived facts not persisted

Adopt LangGraph's reducer/channel idea *without the dependency*: scalars overwrite, lists append;
validation/dry-run/completeness/`turn_context` are recomputed, never stored as truth.

**Alternatives considered:**
- Full event-sourcing / CRDT: rejected — overkill for a single-user tool; the mutation ledger gives
  enough provenance.
- Mutable dict only: rejected — silently overwrites repeated changes, losing the substrate for
  change-awareness, revert, and lock.

### 3. One `apply_mutation` path for both agent and GUI writes

Both the controller's candidate merge and a GUI inline edit go through one function that appends
provenance-tagged history and logs the ledger. This single path is the one mechanism behind
provenance, human/agent reconciliation, and churn detection.

**Alternatives considered:**
- Separate agent-merge and GUI-edit paths: rejected — two paths drift and double the reconciliation
  surface.

### 4. Option A free-text follow-ups (LLM re-parses)

The user always types free text; each turn appends the new intent and the LLM re-parses the whole
thing; the validator backstops. Chosen per doc 02 — keeps every message natural language with ~no new
parsing code; a bad parse becomes a correction/`NeedsInput`, never a bad config.

**Alternatives considered:**
- Deterministic slot-answer parser (Option B): rejected — narrow, can't handle fuzzy/free-form edits;
  only earns its keep if per-turn LLM cost becomes a problem.

### 5. SQLite (stdlib) for persistence

One DB file, 4 tables (`sessions`, `messages`, `session_state`, `mutations`). Zero new dependency
(honors env-agnostic); queryable for the sidebar; the transcript is memory/audit only, never sent to
the LLM and distinct from the fine-tuning JSONL corpus.

**Alternatives considered:**
- JSON files per session: rejected — weaker for listing/search in the sidebar.
- In-memory only: rejected — loses history across restart, contradicting the sidebar requirement.

### 6. htmx + Alpine served by FastAPI; SSE for streaming

Static `index.html` + htmx/Alpine via `StaticFiles` — no Node/build step, one process, 3-pane layout
is CSS grid. Streaming via `sse-starlette` `EventSourceResponse` (one-way server→browser, simpler and
more robust than WebSockets for a local tool). One genuinely new dep, confined to the service.

**Alternatives considered:**
- Chainlit: rejected — archived/unmaintained.
- Streamlit/Gradio/Reflex: rejected — fight the custom 3-pane editable-artifact layout or replace the
  FastAPI layer.
- React SPA: deferred — only if generative-UI artifacts become mandatory.

### 7. Change-awareness is deterministic detection, prompted asking

Pure logic over `param_history` (≥2 changes, change-after-confirm, or revert) raises a flag; the
asking is a normal follow-up turn. No LLM in detection → deterministic and testable; no silent config
mutation.

### 8. Knowledge gaps are first-class and distinct from mandatory slots

Mandatory missing params stay `NeedsInput`/`Slot` (blocking, schema-derived); knowledge gaps are
LLM-surfaced advisory design choices (non-blocking, tracked/resolved). The two never merge and never
double-ask the same param in one turn.

## Risks / Trade-offs

- **[Risk] A GUI edit is silently clobbered by the next agent turn.** → The merge path respects
  user-locked params; provenance in history makes the clobber visible; lock/pin prevents the agent
  overwriting a pinned param.
- **[Risk] Change-awareness false positives** (legitimate sweep flagged as indecision). → Detection
  is deterministic and explainable; tests assert exact trigger conditions; reverts are framed as
  sweep candidates rather than errors.
- **[Risk] SSE fragility** (client disconnect, buffering). → `sse-starlette` keep-alive +
  `X-Accel-Buffering: no`; a partial stream followed by the final `event: config` must still leave
  consistent server state (the turn's state write is atomic, independent of stream delivery).
- **[Risk] Lossy summarization** of the one-line state summary. → The authoritative config lives in
  `confirmed` and is re-derived; the summary is for persona/continuity only, never the source of
  truth.
- **[Risk] New dependency breaks env-agnostic collection.** → `sse-starlette` import-guarded in the
  service; core imports without it; declared in all manifests; Playwright dev dep is
  skip-if-unavailable so CI stays deterministic.
- **[Trade-off] +1 LLM call/turn** for Option A re-parse. → Accepted per doc 02; the validator
  backstop and natural-language UX are worth it.

## Test & verification plan

- **Unit / hypothesis property** — `state.py` (JSON round-trip; history never loses a repeated value;
  merge order scenario-over-constant), `changeawareness.py` (exact flag conditions; no side effects),
  `gaps.py` (gap ≠ slot; no double-ask), `store.py` (idempotent init; restart survival).
- **Integration (MockProvider, deterministic, offline)** — `controller.py` scripted multi-turn
  conversation reaches `GeneratedConfig` with carried state; cumulative "through step N" flows.
- **Service** — `/sessions*` via `httpx.AsyncClient` + `ASGITransport` with MockProvider; assert the
  provider prompt carries no transcript (stateless-provider regression).
- **Dry-run honesty** — one E2E asserts the GUI dry-run badge == the real `dryrun.py` verdict on the
  `ir_only` case (the load-bearing test).
- **Live** — run `python -m fleetpy_copilot`, drive endpoints, read the colorful trace; GUI driven
  interactively via the `chrome-devtools` MCP + one Playwright happy-path (skip-if-unavailable).
- **Env-agnostic** — the suite MUST collect under both conda and pip; new deps declared in all
  manifests; live/Playwright tests skip-if-unavailable.
- **Gate** — `.venv/bin/python -m pytest fleetpy_copilot/tests -q` green before each commit.

## Open Questions

- **`requirements-test.txt` drift** — the OpenSpec config and docs reference
  `fleetpy_copilot/requirements-test.txt`, which does not exist; test deps currently live in
  `fleetpy_copilot/requirements.txt`. Reconcile (create the file, or correct the config/docs) when
  touching manifests. Leaning: correct the docs/config to the single `requirements.txt` already in
  use.
- **SSE transport** — RESOLVED: used Starlette's built-in ``StreamingResponse`` (ships with
  fastapi) rather than adding ``sse-starlette``. No new dependency, so the env-agnostic story
  needs no manifest change; adequate for one-way SSE on a local tool. The turn route supports both
  streamed (default) and non-streamed (`stream:false`) responses.
