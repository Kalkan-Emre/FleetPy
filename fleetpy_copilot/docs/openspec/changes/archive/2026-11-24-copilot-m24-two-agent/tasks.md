<!-- Local-only (WORKFLOW.md): no manifest, no branches, no PRs. A group is done when
     code + tests are written AND `.venv/bin/python -m pytest fleetpy_copilot/tests -q` passes.
     This change was implemented group-by-group; all groups complete. -->

## 1. smart defaults
- [x] 1.1 `session/defaults.py` — curated SMART_DEFAULTS, STUDY_SHAPING, `proposable_defaults` (ref: "Smart defaults reduce the ask")
- [x] 1.2 Tests `test_defaults.py` (safe/known/disjoint/filtering) + suite green

## 2. humanized ask
- [x] 2.1 `session/ask.py` — `humanize_asks` (label+doc+example from catalog, de-dupe, no re-ask) + `render_ask_text` (ref: "Missing params are asked in human terms")
- [x] 2.2 Tests `test_ask.py` + suite green

## 3. reasoner plan + prompt
- [x] 3.1 `session/reasoner.py` — `TurnPlan`, tolerant `parse_plan`, `build_context`, `run_reasoner` (ref: "The reasoner emits a validated turn plan")
- [x] 3.2 `_prompting.build_reasoner_system`/`build_reasoner_prompt`; PROMPT_VERSION v3 + changelog
- [x] 3.3 Tests `test_reasoner.py` + suite green

## 4. role-aware provider
- [x] 4.1 `MockProvider(plans=…)` role-aware `reason()`; `reason()` on OpenAICompat + Anthropic providers (ref: "Provider without a reasoner still works")
- [x] 4.2 Tests + suite green

## 5. controller two-agent loop
- [x] 5.1 `controller.run_turn` = reason → defaults → (extractor) → compose; `question`/`manual_review` → `OUTCOME_ANSWER`; humanized ask in `_classify`; `apply_mutation(source=agent_default)` lock-aware (ref: "A question is answered…", "The reasoner plans; the extractor writes")
- [x] 5.2 Tests incl. the screenshot regression + suite green

## 6. service wiring
- [x] 6.1 `run_turn` passes recent_messages; `edit_config` auto-triggers `review_manual_edit`; `turn_result_json`+`state_json` carry ask_items/intent/defaults_applied/sources (ref: "A manual config edit triggers a copilot reaction")
- [x] 6.2 Tests + suite green

## 7. GUI
- [x] 7.1 Answer turns as prose (no chips); humanized ask_items; manual-edit reaction shown; `agent_default` → "assumed" marker; live HTTP/SSE flow probe
- [x] 7.2 Suite green

## 8. docs + OpenSpec
- [x] 8.1 Update canonical docs (01/02/05) + re-copy into package
- [x] 8.2 Archive this change (`openspec archive copilot-m24-two-agent`)
