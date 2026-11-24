## Why

The copilot is **multi-turn conversational by design**, but today only the single-shot inner engine
is built: `generate_config` runs one turn and the service is fully stateless (no memory between
requests). The outer loop — a real chat where the user refines one experiment design across turns,
sees and hand-edits the config between messages, is asked to clarify when under-specified or
indecisive, and runs it with one click — is specified (M2.3) but not built. This change builds it so
the copilot stops being a one-shot endpoint and becomes the conversational tool the design always
described.

## Intent Source

Plain-text input (user request, 2026-11-24) + the approved plan at
`/Users/I776244/.claude/plans/let-s-plan-the-outer-dynamic-kernighan.md`. Design already specified in
`docs/copilot/` 01 §M2.3, 02 "Conversation state management", 05 "Conversation state model",
06 (UI/UX).

## Milestone

**M2.3** — Conversational slot-filling / the outer loop (doc 01). Also lands the optional UI surface
(doc 06 / M3.6) as a thin front-end over the existing pipeline. Does **not** revive LiteLLM or
structured-decoding libs as prerequisites.

## What Changes

- **New server-side session controller** that wraps the unchanged `generate_config` and drives the
  outer loop `NeedsInput → ask → merge → repeat → GeneratedConfig` across turns. Each session = one
  experiment design.
- **3-tier session state** (current param dict + turn/phase context & summary + per-param value
  history) with **two new first-class fields**: `change_requests` (user-requested changes with an
  `applied` flag so the controller can verify a change landed) and `knowledge_gaps` (LLM-surfaced
  under-specified *design choices*, kept **distinct** from schema-mandatory `NeedsInput`/`Slot`).
- **Single `apply_mutation` merge path** — both agent proposals and direct GUI edits write through
  one provenance-tagged function; the mutation ledger is the one mechanism behind provenance,
  human/agent reconciliation, and change-awareness.
- **Change-awareness** — deterministic churn/revert detection over per-param history surfaces a
  clarifying follow-up instead of silently taking the latest value.
- **SQLite persistence** (stdlib) — sessions, messages, serialized state, and the mutation ledger
  survive restart and populate a chat-history sidebar.
- **New HTTP surface** on the existing service: `/sessions` (create/list/get),
  `/sessions/{id}/turn` (free-text turn, SSE-streamed), `/sessions/{id}/config` (direct edit),
  `/sessions/{id}/run` (v1: write CSVs + save; no sim launch).
- **Thin chat GUI** — FastAPI-served htmx + Alpine, 3-pane (session sidebar | chat thread |
  click-to-edit config panel with a visible Rules/dry-run tab), one-click Run.
- **NOT breaking:** the `Provider` protocol, the stateless `{param:value}` contract,
  `generate_config`, `POST /generate`, and `GET /health` are all unchanged. The provider stays
  stateless — no transcript is sent to the LLM; the controller re-injects a *summarized* state.

## Capabilities

### New Capabilities
- `session-state` — the 3-tier state model, the two new first-class fields, and the single
  `apply_mutation` merge path with provenance.
- `outer-loop-controller` — the server-side controller that wraps `generate_config` (Option A
  free-text re-parse; the turn loop to `GeneratedConfig`).
- `change-awareness` — deterministic churn/revert detection over per-param history → clarification.
- `knowledge-gaps` — LLM-surfaced under-specified design choices, tracked and resolved, distinct
  from schema-mandatory slots.
- `session-persistence` — SQLite store (4 tables), restart survival, chat-history sidebar source.
- `chat-gui` — the htmx/Alpine 3-pane front-end + SSE + one-click Run, served by FastAPI.

### Modified Capabilities
- None as a tracked-spec delta: `copilot-service-observability` was not archived into
  `openspec/specs/`, so there is no tracked `service-surface` base to diff against. The additive
  `/sessions*` routes + SSE are specified under the **new** `chat-gui` and `outer-loop-controller`
  capabilities; the existing `POST /generate` and `GET /health` stay unchanged.

## Scope & Impact

- **New package** `fleetpy_copilot/session/`: `state.py`, `changeawareness.py`, `gaps.py`,
  `controller.py`, `store.py`.
- **Modified additively**: `service/service.py` (new routes + SSE; existing surface intact),
  `service/__init__.py` (re-exports), new `service/static/` (GUI assets).
- **Unchanged**: `pipeline/generate.py` (controller plugs in via `constant=` + a `span("turn")` —
  the seam already built at `pipeline/trace.py:11-13`); all of `core/` and `llm/` reused as-is.
- **FleetPy `src/` stays UNTOUCHED** — read-only import only. Confirmed.
- **Env-agnostic**: SQLite is stdlib (no dep). One genuinely new runtime dep, **`sse-starlette`**,
  confined to `service/service.py` behind an import guard like the existing FastAPI guard. Optional
  dev dep **`pytest-playwright`** is skip-if-unavailable (mirrors the live-provider skip). Both, when
  added, are declared in all manifests — root `requirements.txt`, `environment.yml` pip: block, and
  `fleetpy_copilot/requirements.txt`. (Note: the config references `requirements-test.txt`, which does
  not exist — reconcile when touching manifests.)
- **v1 Run scope**: `/sessions/{id}/run` writes the two config CSVs into `studies/` and saves the
  session; it does **not** launch a simulation (blocked by gurobi + job-management scope). The
  **full-loop future** — launch `run_scenarios.py` in the background and stream progress to the GUI —
  is documented as a future requirement in design.md and doc 01.
- **Local-only git** (WORKFLOW.md): tested checkpoints on branch `copilot`, never pushed.
