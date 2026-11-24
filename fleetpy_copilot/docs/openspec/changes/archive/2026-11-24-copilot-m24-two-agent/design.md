## Context

Builds on the M2.3 outer loop. The single-verb controller funneled every message into
config-extraction; a question could not be answered and the ask was a raw-name dump. This adds a
reasoner (Agent 1) above the unchanged extractor (Agent 2). Invariants: FleetPy `src/` untouched;
providers stateless; validator the authority; dry-run the gold gate; `apply_mutation` the single
writer; env-agnostic; local-only `copilot`.

## Goals / Non-Goals

**Goals:** route intent (build/question/manual_review/smalltalk); answer questions in prose; humanize
the ask; propose newcomer-safe defaults; react to manual edits — all while keeping the extractor and
its JSON contract unchanged.

**Non-Goals:** no change to the extractor prompt / `{param:value}` contract / the four outcomes; the
reasoner never writes config; no new runtime dependency; no sim launch.

## Decisions

### 1. Two roles on one model
Reasoner and extractor are two prompt templates on the same `Provider`/model (+ the existing model
picker). One key, one config surface. **Alternative (separate models per role):** rejected — more
config for no clear win on a single-user tool.

### 2. Reasoner plans; extractor writes
The reasoner names params to ask/default and may answer; it never emits config values. Config is
mutated only via `apply_mutation` (`agent` extractor / `agent_default` reasoner-proposed / `user`
GUI). **Alternative (reasoner writes defaults directly):** rejected — muddies the single-writer
invariant.

### 3. Total, fallback-safe plan parsing
`parse_plan` never raises; a bad/absent plan → `build` (extractor-only), so a stateless provider with
no `reason()` still works and a flaky reasoner can't wedge the loop.

### 4. Role-aware MockProvider for deterministic tests
`MockProvider(plans=[…])` scripts reasoner replies; without `plans` it returns a safe build plan (and
a manual_review plan when the context says so), so every pre-M2.4 test is unaffected.

## Risks / Trade-offs

- **[Risk] +1 LLM call/turn** → accepted; reasoner prompt + catalog slice kept small.
- **[Risk] reasoner plan drift** → total parser + build fallback; param names filtered to real ones.
- **[Risk] manual-edit reaction loops** → the review turn is reasoner-only (`run_extractor=false`),
  never re-triggers itself; a provider error degrades to a note.
- **[Risk] stateless-provider guarantee** → the reasoner context is a curated state summary, not a
  chat transcript; asserted in tests.

## Test & verification plan

- Unit: `parse_plan` (tolerant/fallback), `build_context` (summary not transcript), defaults
  (curated/safe), humanized ask (labels, no re-ask).
- Integration (role-aware mock): the screenshot regression (question answered, not re-dumped),
  defaults reduce the ask, manual_review reacts without the extractor, carried state.
- Service: recent-messages context; `PATCH /config` → reaction; `sources` exposed.
- Live: role-aware mock launcher drives the real `/sessions*` + SSE (build → humane ask → explain →
  manual edit → reaction). Collect under conda + pip; gate `.venv/bin/python -m pytest
  fleetpy_copilot/tests -q`.

## Open Questions

- The manual-edit reaction can surface as `Clarify` (change-awareness) rather than a plain `Answer`
  when the edit churns a param — currently acceptable (it's a useful flag). Revisit if noisy.
