<!-- Local-only (WORKFLOW.md): no manifest/branches/PRs. Done = code+tests + suite green.
     Implemented group-by-group; all complete. -->

## 1. plan schema
- [x] 1.1 TurnPlan + parse_plan gain knowledge_gaps + change_requests (tolerant, name-filtered) (ref: "The reasoner records knowledge gaps and change requests")
- [x] 1.2 Reasoner system prompt describes both + weave-gap-into-message; PROMPT_VERSION v3->v4 + changelog
- [x] 1.3 Tests: parse both fields, malformed dropped, empty default + suite green

## 2. controller writer
- [x] 2.1 Record plan.change_requests as ChangeRequest; mark_satisfied_requests (in _merge) flips applied (ref: "Recorded intent is tracked and resolved across turns")
- [x] 2.2 Record plan.knowledge_gaps via gaps.add_gap; keep resolve_satisfied_gaps/filter_gaps_against_slots; reason_log + trace include them (ref: "Gaps surface conversationally")
- [x] 2.3 Tests: gap recorded + auto-resolved, change request recorded + applied, dead lists now written + suite green

## 3. context enrichment
- [x] 3.1 build_context adds churn hint (reuse changeawareness.detect); change_requests keep applied+text (ref: "The reasoner receives an intent signal it can use")
- [x] 3.2 Test: context carries churn + change-request flags; dict-valued churn serializes + suite green

## 4. docs + OpenSpec
- [x] 4.1 Update docs/copilot/ 05 (states now live; 451->472); re-copy into package
- [x] 4.2 OpenSpec change copilot-m27-live-states + archive
