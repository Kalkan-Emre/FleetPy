## Why

Two of the three session "memory" tiers were dead state: read everywhere but written nowhere.
`change_requests` had no producer (no `ChangeRequest(...)` call existed), and `knowledge_gaps` was
only ever resolved/filtered (`gaps.add_gap()` had no caller). So the copilot could neither track a
user's request to change an already-set value nor proactively flag an under-specified design choice,
which made the chat feel shallow and forgetful.

## Intent Source

Plain-text input (2026-11-26): "some hidden states are stale we do not touch them, we should use
them effectively so we know what the user wants." Roadmap step C (chosen first; A=full graphify,
B=LLM-judge auto-improve follow).

## Milestone

**M2.7** — live hidden states (builds on the M2.4 two-agent loop).

## What Changes

- The reasoner plan gains `knowledge_gaps` (`[{topic, question}]`, advisory design-choice flags) and
  `change_requests` (`[{params, text}]`, detected changes to already-set values). The reasoner emits
  them; the controller records them via the existing `gaps.add_gap` / `ChangeRequest` + the already
  wired `mark_satisfied_requests` / `resolve_satisfied_gaps`.
- Gaps surface woven into the reasoner's authored `message` (non-blocking); the Dev panel already
  renders both structurally.
- `build_context` adds a `churn` hint (reuses `changeawareness.detect`) and keeps the `applied`/`text`
  flags on change requests so the reasoner can reason about intent.
- **NOT breaking:** reasoner still plans, never writes config; config flows only through
  `apply_mutation`; provider stateless; validator/dry-run the authority. PROMPT_VERSION v3→v4.

## Capabilities

### New Capabilities
- `live-intent-states` — the reasoner writes knowledge_gaps + change_requests into session state, and
  they are tracked, resolved, and surfaced across turns.

### Modified Capabilities
- Extends `reasoner-orchestrator` (M2.4) additively; no tracked-spec delta needed beyond the new
  capability.

## Scope & Impact

- Modified: `session/reasoner.py` (plan fields + parse + context churn), `llm/_prompting.py` (reasoner
  prompt + version bump), `session/controller.py` (the writer). No new module.
- Reused: `session/gaps.py`, `session/state.py` (`ChangeRequest`, `mark_satisfied_requests`),
  `session/changeawareness.py`, the Dev panel.
- FleetPy `src/` untouched. Env-agnostic, no new dependency. Local-only `copilot`.
