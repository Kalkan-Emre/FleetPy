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
