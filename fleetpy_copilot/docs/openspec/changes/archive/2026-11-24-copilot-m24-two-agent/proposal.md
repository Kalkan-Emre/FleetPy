## Why

A live GUI session showed the chat was not smooth: a message like "explain these parameters" was
funneled into config-extraction and ignored (the copilot re-dumped the same raw slot list), and the
ask itself was an opaque, repeated dump of internal param names. The copilot had exactly one verb —
extract config — so questions, explanations, and reactions to manual edits were impossible.

## Intent Source

Plain-text input + a screenshot of a live `hai` session (2026-11-24); design discussed with the user
(two-agent approach). Approved plan: `/Users/I776244/.claude/plans/lucky-wishing-whisper.md`.

## Milestone

**M2.4** — two-agent conversation (builds on the M2.3 outer loop). Does not change the extractor
contract or revive deferred deps.

## What Changes

- **New Reasoner (Agent 1)** — an LLM call that reads the curated session state + recent messages +
  schema catalog and emits a small JSON **plan** (`intent` / `answer` / `ask` / `defaults` /
  `run_extractor` / `notes`). It routes intent (build / question / manual_review / smalltalk),
  answers questions in prose, proposes smart defaults, and decides whether to invoke the extractor.
  **The reasoner plans; it never writes config.**
- **Extractor (Agent 2 = existing `generate_config`) unchanged** — still the single config writer via
  `apply_mutation`.
- **Humanized ask** — missing params are rendered with friendly label + doc + example/valid-values
  (from `schema.param_catalog`), never re-asking a confirmed param.
- **Smart defaults** — a curated newcomer-safe map (`random_seed=0`, `nr_mod_operators=1`, …); the
  reasoner proposes which to auto-fill, applied via `apply_mutation(source="agent_default")` and
  shown as "assumed" in the GUI; study-shaping params are never defaulted.
- **Manual-edit reaction** — a `PATCH /config` auto-triggers a reasoner-only `manual_review` turn.
- **NOT breaking:** the `Provider` protocol gains an *optional* `reason()`; `generate`/the extractor
  prompt/the `{param:value}` contract are unchanged; a provider without `reason()` degrades to
  extractor-only.

## Capabilities

### New Capabilities
- `reasoner-orchestrator` — Agent 1: the plan schema, intent routing, question answering, and the
  reasoner→defaults→extractor→compose turn loop.
- `conversation-ergonomics` — smart defaults + humanized asks + manual-edit reaction (the
  smoothness fixes).

### Modified Capabilities
- None as a tracked-spec delta beyond additive extension of `outer-loop-controller` (M2.3), captured
  here under the new capabilities.

## Scope & Impact

- **New:** `session/reasoner.py`, `session/defaults.py`, `session/ask.py`.
- **Modified additively:** `session/controller.py` (two-agent `run_turn`), `llm/_prompting.py`
  (reasoner prompt; `PROMPT_VERSION` v3), `llm/provider.py` + `llm/providers.py` (role-aware mock +
  `reason()`), `service/sessions.py` + `service/service.py` (recent-messages context, manual-review
  trigger, `sources`), `service/static/index.html`.
- **FleetPy `src/` untouched** (read-only import). **Env-agnostic** — no new dependency (reasoner
  reuses the existing provider + stdlib). **Local-only** git on `copilot`, suite green per commit.
