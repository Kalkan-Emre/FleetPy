"""Tests for session/reasoner.py — the plan schema + tolerant parse (M2.4 group 3)."""
from fleetpy_copilot.session.reasoner import (
    TurnPlan, parse_plan, build_context, run_reasoner,
    INTENT_BUILD, INTENT_QUESTION, INTENT_MANUAL_REVIEW,
)
from fleetpy_copilot.session.state import SessionState, apply_mutation


# --- parse_plan: tolerant, never raises ----------------------------------------

def test_parse_full_plan():
    p = parse_plan({
        "intent": "question", "answer": "sim_env picks the simulation loop.",
        "ask": ["sim_env"], "defaults": ["random_seed"],
        "run_extractor": False, "notes": "user asked for an explanation",
    })
    assert p.intent == INTENT_QUESTION and p.run_extractor is False
    assert p.ask == ["sim_env"] and p.defaults == ["random_seed"]
    assert "simulation loop" in p.answer


def test_parse_unknown_intent_coerced_to_build():
    p = parse_plan({"intent": "banana"})
    assert p.intent == INTENT_BUILD


def test_parse_filters_unknown_param_names():
    p = parse_plan({"intent": "build", "ask": ["sim_env", "not_a_param", "end_time"]})
    assert p.ask == ["sim_env", "end_time"]  # junk dropped


def test_parse_non_mapping_is_safe_build():
    assert parse_plan("nonsense").intent == INTENT_BUILD
    assert parse_plan(["a", "b"]).run_extractor is True


def test_run_extractor_default_depends_on_intent():
    # a question defaults to NOT running the extractor; a build does
    assert parse_plan({"intent": "question"}).run_extractor is False
    assert parse_plan({"intent": "build"}).run_extractor is True
    assert parse_plan({"intent": "manual_review"}).run_extractor is True
    # explicit value always wins
    assert parse_plan({"intent": "question", "run_extractor": True}).run_extractor is True


def test_safe_build_fallback():
    p = TurnPlan.safe_build()
    assert p.intent == INTENT_BUILD and p.run_extractor is True


# --- build_context: curated summary, not a transcript --------------------------

def test_build_context_summarizes_state():
    st = SessionState(session_id="s1")
    st.turn = 1
    apply_mutation(st, {"fleet_size": 5}, source="agent")
    apply_mutation(st, {"end_time": 7200}, source="user")
    ctx = build_context(st, "explain these", open_slots=["sim_env"])
    assert ctx["user_message"] == "explain these"
    assert ctx["current_config"] == {"fleet_size": 5, "end_time": 7200}
    assert "end_time" in ctx["manual_edits"]      # last source was user
    assert "fleet_size" not in ctx["manual_edits"]
    assert ctx["open_slots"] == ["sim_env"]
    assert "param_history" in ctx


def test_build_context_injects_data_facts_for_named_entity():
    st = SessionState(session_id="s1")
    ctx = build_context(st, "compare example_network and sumo_example")
    facts = ctx["data_facts"]
    assert "network:example_network" in facts
    assert "network:sumo_example" in facts
    assert facts["network:example_network"]["nodes"] > 0


def test_build_context_data_facts_empty_when_none_named():
    st = SessionState(session_id="s1")
    ctx = build_context(st, "make the fleet bigger")
    assert ctx["data_facts"] == {}


# --- run_reasoner: fallback when no reason() -----------------------------------

class _NoReasonProvider:
    def generate(self, prompt, *, correction=None, schema_hint=None):
        return {}


class _ReasonProvider:
    def __init__(self, plan):
        self.plan = plan
        self.seen = None
    def reason(self, context):
        self.seen = context
        return self.plan
    def generate(self, prompt, *, correction=None, schema_hint=None):
        return {}


def test_run_reasoner_without_reason_method_falls_back():
    p = run_reasoner(_NoReasonProvider(), {"user_message": "hi"})
    assert p.intent == INTENT_BUILD and "no reasoner role" in p.notes


def test_run_reasoner_parses_plan():
    prov = _ReasonProvider({"intent": "question", "answer": "because", "run_extractor": False})
    p = run_reasoner(prov, {"user_message": "why?"})
    assert p.intent == INTENT_QUESTION and p.answer == "because"
    assert prov.seen == {"user_message": "why?"}  # context passed through


def test_run_reasoner_swallows_exception():
    class _Boom:
        def reason(self, context): raise RuntimeError("boom")
        def generate(self, *a, **k): return {}
    p = run_reasoner(_Boom(), {})
    assert p.intent == INTENT_BUILD and "failed" in p.notes


# --- M2.7: knowledge_gaps + change_requests in the plan ------------------------

def test_parse_knowledge_gaps():
    p = parse_plan({"intent": "build", "knowledge_gaps": [
        {"topic": "op_fleet_composition", "question": "How many vehicles?"},
        {"topic": "", "question": "dropped (no topic)"},      # malformed -> dropped
        {"question": "dropped (no topic key)"},
    ]})
    assert p.knowledge_gaps == [{"topic": "op_fleet_composition", "question": "How many vehicles?"}]


def test_parse_change_requests_keeps_known_params():
    p = parse_plan({"intent": "build", "change_requests": [
        {"params": {"end_time": 3600, "not_a_param": 9}, "text": "make it an hour"},
        {"params": {}, "text": "empty dropped"},
        {"text": "no params dropped"},
    ]})
    assert len(p.change_requests) == 1
    assert p.change_requests[0]["params"] == {"end_time": 3600}  # junk param filtered
    assert p.change_requests[0]["text"] == "make it an hour"


def test_parse_new_fields_default_empty_and_never_raise():
    p = parse_plan({"intent": "build"})
    assert p.knowledge_gaps == [] and p.change_requests == []
    # garbage shapes tolerated
    p2 = parse_plan({"knowledge_gaps": "nope", "change_requests": {"x": 1}})
    assert p2.knowledge_gaps == [] and p2.change_requests == []


def test_build_context_includes_churn_and_change_request_flags():
    from fleetpy_copilot.session.state import apply_mutation, ChangeRequest
    st = SessionState(session_id="s1")
    # churn: fleet size changed twice
    st.turn = 1; apply_mutation(st, {"nr_mod_operators": 1}, source="agent")
    st.turn = 2; apply_mutation(st, {"nr_mod_operators": 2}, source="user")
    st.turn = 3; apply_mutation(st, {"nr_mod_operators": 3}, source="user")
    st.change_requests.append(ChangeRequest(params={"nr_mod_operators": 3}, turn=3, text="three", applied=True))
    ctx = build_context(st, "ok")
    # churn hint present for the repeatedly-changed param
    churn_params = [c["param"] for c in ctx["churn"]]
    assert "nr_mod_operators" in churn_params
    # change_requests carry applied + text so the reasoner can reason about them
    assert ctx["change_requests"][0]["applied"] is True
    assert ctx["change_requests"][0]["text"] == "three"
