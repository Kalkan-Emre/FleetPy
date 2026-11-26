## Context

Builds on the M2.4 two-agent loop. Two session memory tiers (`change_requests`, `knowledge_gaps`)
were read-only dead state with no producer. This adds the producer (the reasoner emits, the
controller records) reusing all existing infrastructure. Invariants: reasoner plans only, config
flows through `apply_mutation`, provider stateless, validator/dry-run authority, env-agnostic,
local-only `copilot`, inner repair loop stays off.

## Goals / Non-Goals

**Goals:** populate + track + resolve + surface knowledge gaps and change requests; give the reasoner
a churn/intent signal it can use.

**Non-Goals:** no new config writer (reasoner never writes config); no new dependency; no UI change
(Dev panel already renders both); not the graphify or auto-improve follow-ons.

## Decisions

### 1. Reasoner emits, controller records
The reasoner already sees the full state and authors the reply, so it decides what to flag; the
controller writes it through the existing `gaps.add_gap` / `ChangeRequest` + `mark_satisfied_requests`
/ `resolve_satisfied_gaps`. **Alternative (deterministic detection):** rejected as the primary path —
it cannot flag soft/advisory design gaps the schema doesn't model; the deterministic churn detector
is still fed in as a hint.

### 2. Gaps woven into the reply, not a separate UI block
Keeps the chat natural and non-naggy; the Dev panel carries the structured view. **Alternative
(suggestion chips):** rejected for now as potentially naggy; revisit if users want click-to-resolve.

### 3. Tolerant parsing, never raises
Consistent with the existing `ask`/`defaults` handling: malformed gap/change entries and unknown
param names are dropped; the turn still succeeds.

## Risks / Trade-offs

- **[Risk] Reasoner over-flags gaps (naggy).** → Prompt says "only what genuinely matters, empty list
  is fine"; gaps are advisory and auto-resolve; surfaced woven, not listed.
- **[Risk] A change request never gets marked applied** (extractor didn't set the value). → It stays
  `applied=false` and visible in the Dev panel + reasoner context, so the next turn can re-address it.
- **[Risk] churn values are unhashable/dict-typed.** → Serialized via the prompt builder's
  `json.dumps(default=str)`; verified.

## Test & verification plan

- Unit: `parse_plan` for both new fields (tolerant, name-filtered, empty default).
- Integration (role-aware mock): gap recorded + auto-resolved; change request recorded + marked
  applied across turns; the formerly-dead lists assert non-empty; context carries churn + flags.
- Regression: all prior flows green (question-answered, defaults, data-grounding, inner-loop-off,
  provider-error, dev panel).
- Live: dev route shows gaps populating/resolving and change requests marked applied across a
  two-turn chat (verified).
- Gate: `.venv/bin/python -m pytest fleetpy_copilot/tests -q`.

## Open Questions

- None blocking. Whether to let the user click-to-resolve a gap (suggestion chips) is deferred.
