"""Tests for session/controller.py — the conversational outer loop (tasks group 6).

Driven by MockProvider (deterministic, offline). Covers:
  - a multi-turn conversation: under-specified -> NeedsInput -> answer ->
    GeneratedConfig, carrying confirmed across turns
  - a bad re-parse becomes NeedsInput/correction, never a bad GeneratedConfig
  - the provider receives NO prior-turn transcript (stateless-provider guarantee)
  - agent merges go through apply_mutation (history + provenance)
"""
import pytest

from fleetpy_copilot.llm.provider import MockProvider
from fleetpy_copilot.core import schema
from fleetpy_copilot.session.state import SessionState, STATUS_READY
from fleetpy_copilot.session.controller import (
    Controller, OUTCOME_GENERATED, OUTCOME_NEEDS_INPUT, OUTCOME_CLARIFY,
)
from fleetpy_copilot.tests import _fixtures


@pytest.fixture
def good_config():
    return _fixtures.load_merged("constant_config_ir.csv", "example_ir_only.csv", 0)


def test_multi_turn_reaches_generated_config(good_config):
    # turn 1: drop one mandatory param -> NeedsInput; turn 2: full config -> Generated
    missing_key = "sim_env"
    partial = {k: v for k, v in good_config.items() if k != missing_key}
    provider = MockProvider([partial, good_config])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")

    r1 = ctrl.run_turn(state, "ir-only on the example network")
    assert r1.outcome == OUTCOME_NEEDS_INPUT
    assert missing_key in {s.name for s in r1.slots}
    # the settled params were carried into confirmed already
    assert state.confirmed and missing_key not in state.confirmed

    r2 = ctrl.run_turn(state, f"use sim_env {good_config[missing_key]}")
    assert r2.outcome == OUTCOME_GENERATED, r2.assistant_message
    assert state.status == STATUS_READY
    # carried state: both turns' params present
    assert state.confirmed[missing_key] == good_config[missing_key]
    assert state.turn == 2


def test_bad_reparse_never_becomes_bad_config(good_config):
    # the model keeps returning an invalid module value; repair budget exhausts ->
    # must NOT be a GeneratedConfig carrying the bad value
    bad = dict(good_config)
    bad["op_module"] = "NotARealFleetControl"
    provider = MockProvider([bad])  # never fixes itself
    ctrl = Controller(provider, do_dry_run=False, max_repairs=1)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "ir-only")
    assert r.outcome != OUTCOME_GENERATED
    # confirmed must never hold the hallucinated enum as an accepted value
    assert state.confirmed.get("op_module") != "NotARealFleetControl" or state.status != STATUS_READY


def test_provider_receives_no_transcript(good_config):
    """Stateless-provider guarantee: across turns the provider only ever sees the
    accumulated NL intent + correction — never a replayed chat transcript of prior
    assistant messages."""
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    provider = MockProvider([partial, good_config])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    ctrl.run_turn(state, "ir-only on example network")
    ctrl.run_turn(state, "use sim_env from the example")

    # every recorded prompt is plain accumulated user intent — no assistant turns,
    # no JSON config blob, no "role:" transcript markers injected by the controller
    for call in provider.calls:
        p = call["prompt"]
        assert "assistant" not in p.lower()
        assert "}" not in p  # no serialized config dict smuggled in as history
    # the 2nd-turn prompt is the accumulated intent (Option A), containing turn-1 text
    assert "ir-only on example network" in provider.calls[-1]["prompt"]


def test_agent_merge_records_history(good_config):
    provider = MockProvider([good_config])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "ir-only on example network")
    assert r.outcome == OUTCOME_GENERATED
    # a representative param now has an agent-tagged history event
    some_param = next(iter(good_config))
    assert state.param_history[some_param][-1].source == "agent"
    assert set(r.mutated) <= set(state.confirmed)


def test_churn_raises_clarification_instead_of_ready(good_config):
    """A param changed across turns must trigger OUTCOME_CLARIFY, not a silent
    ready — the config stays non-ready until the user resolves the churn."""
    cfg_a = dict(good_config)
    cfg_a["op_fleet_composition"] = {"default_vehtype": 5}
    cfg_b = dict(good_config)
    cfg_b["op_fleet_composition"] = {"default_vehtype": 10}
    provider = MockProvider([cfg_a, cfg_b])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")

    r1 = ctrl.run_turn(state, "ir-only, 5 vehicles")
    assert r1.outcome == OUTCOME_GENERATED  # first time, no churn yet

    r2 = ctrl.run_turn(state, "actually make it 10 vehicles")
    assert r2.outcome == OUTCOME_CLARIFY
    assert r2.clarifications and any("op_fleet_composition" in q for q in r2.clarifications)
    assert state.status != "ready"  # not silently finalized


# --- M2.4 two-agent loop -------------------------------------------------------

from fleetpy_copilot.session.controller import OUTCOME_ANSWER


def test_question_is_answered_not_slot_dumped(good_config):
    """The screenshot regression: 'explain these parameters' must be ANSWERED by the
    reasoner, not funneled into extraction and re-dumped as slots."""
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    provider = MockProvider(
        responses=[partial],
        plans=[
            {"intent": "build", "run_extractor": True,                 # turn 1: build
             "message": "Got it, a 5 vehicle immediate response study. I just need the sim environment."},
            {"intent": "question", "run_extractor": False,             # turn 2: explain
             "message": "sim_env selects the simulation loop; rq_file is the demand file."},
        ],
    )
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")

    r1 = ctrl.run_turn(state, "5 vehicles, immediate-response, 2h on the example network")
    assert r1.outcome == OUTCOME_NEEDS_INPUT
    # the reasoner-authored prose is surfaced (not the canned template), chips still provided
    assert r1.ask_items and r1.assistant_message.startswith("Got it, a 5 vehicle")

    r2 = ctrl.run_turn(state, "explain these parameters")
    assert r2.outcome == OUTCOME_ANSWER
    assert "simulation loop" in r2.assistant_message
    assert r2.slots == []  # NOT a slot dump
    # the extractor was NOT called a second time for the question turn
    assert len(provider.calls) == 1


def test_describe_data_answered_with_facts_not_extracted():
    """Asking 'what is example_network?' is a question turn: the reasoner answers from
    data facts, the extractor is never consulted, and it is not a slot dump."""
    provider = MockProvider(
        responses=[],  # extractor must NOT be called
        plans=[
            {"intent": "question", "run_extractor": False,
             "message": "example_network has 7617 nodes and 11366 edges, CRS EPSG:32632."},
        ],
    )
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")

    r = ctrl.run_turn(state, "what is example_network?")
    assert r.outcome == OUTCOME_ANSWER
    assert "7617 nodes" in r.assistant_message
    assert r.slots == []
    assert len(provider.calls) == 0  # extractor never called


def test_reasoner_defaults_are_applied_via_mutation(good_config):
    partial = {k: v for k, v in good_config.items() if k not in ("sim_env", "random_seed")}
    provider = MockProvider(
        responses=[partial],
        plans=[{"intent": "build", "run_extractor": True,
                "defaults": ["random_seed"], "ask": ["sim_env"]}],
    )
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "a small IR study")
    assert "random_seed" in r.defaults_applied
    assert state.confirmed["random_seed"] == 0
    # the default was written with agent_default provenance
    assert state.param_history["random_seed"][-1].source == "agent_default"


def test_manual_review_reacts_without_extractor(good_config):
    provider = MockProvider(
        responses=[good_config],
        plans=[{"intent": "manual_review", "run_extractor": False,
                "answer": "You set end_time=3600; everything else still looks consistent."}],
    )
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "(manual edit: end_time=3600)", manual_review=True)
    assert r.outcome == OUTCOME_ANSWER and "end_time=3600" in r.assistant_message
    assert len(provider.calls) == 0  # extractor never called


def test_humanized_ask_does_not_repeat_confirmed(good_config):
    # turn 1 settles everything except sim_env; the ask must not include settled params
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    provider = MockProvider(responses=[partial], plans=[{"intent": "build", "run_extractor": True}])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "ir-only on example network")
    asked = {it["name"] for it in r.ask_items}
    assert asked <= {"sim_env"}  # only the genuinely-missing one
    assert not (asked & set(state.confirmed))  # never re-ask a confirmed param


def test_invalid_file_backed_value_not_accepted_and_surfaced(good_config):
    """Regression (logs 2026-11-24): the model returned network_name='NetworkBasic'
    and demand_name='example' — present but INVALID (no such data/ dir). They must
    NOT be merged into confirmed, and the user must be told they were rejected."""
    bad = dict(good_config)
    bad["network_name"] = "NetworkBasic"   # a type, not a real data/networks/ dir
    bad["demand_name"] = "example"         # not a real data/demand/ dir (it's example_demand)
    bad.pop("sim_env")                     # also missing a mandatory -> NeedsInput (as in the real session)
    provider = MockProvider(responses=[bad], plans=[{"intent": "build", "run_extractor": True}])
    ctrl = Controller(provider, do_dry_run=False)
    state = SessionState(session_id="s1")
    r = ctrl.run_turn(state, "ir-only on the example network")
    assert r.outcome == OUTCOME_NEEDS_INPUT
    # the invalid values were rejected, not silently accepted into confirmed
    assert state.confirmed.get("network_name") != "NetworkBasic"
    assert state.confirmed.get("demand_name") != "example"
    # and the user is told they were invalid
    assert "network_name" in r.other_errors and "demand_name" in r.other_errors
    assert "weren't valid" in r.assistant_message


def test_reasoner_message_is_surfaced_on_build(good_config):
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    prov = MockProvider(responses=[partial],
        plans=[{"intent":"build","run_extractor":True,
                "message":"Nice, three vehicles with a six minute wait. Which sim environment?"}])
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    r = ctrl.run_turn(st, "immediate-response, 3 vehicles, 6 min wait")
    assert r.assistant_message.startswith("Nice, three vehicles")
    assert "—" not in r.assistant_message  # no em dash


def test_reasoner_failure_is_surfaced_not_silent(good_config):
    from fleetpy_copilot.session import reasoner as R
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    class _FlakyReason(MockProvider):
        def reason(self, context):
            raise RuntimeError("reasoner down")
    prov = _FlakyReason(responses=[partial])
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    r = ctrl.run_turn(st, "immediate-response, 3 vehicles")
    # still produces a usable NeedsInput (extractor ran), but tells the user it struggled
    assert r.outcome == OUTCOME_NEEDS_INPUT
    assert "trouble" in r.assistant_message.lower()


# --- M2.7: the formerly-dead hidden states are now written ---------------------

def test_reasoner_knowledge_gap_is_recorded(good_config):
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    prov = MockProvider(responses=[partial], plans=[{
        "intent": "build", "run_extractor": True,
        "message": "Good start. One thing worth deciding is the fleet size.",
        "knowledge_gaps": [{"topic": "op_fleet_composition", "question": "How many vehicles?"}],
    }])
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    r = ctrl.run_turn(st, "an immediate-response study")
    # the gap is now actually stored (was dead state before)
    topics = [g.topic for g in st.knowledge_gaps]
    assert "op_fleet_composition" in topics
    assert st.knowledge_gaps[0].status == "open"


def test_reasoner_change_request_recorded_then_applied(good_config):
    # turn 1 builds with end_time=7200; turn 2 the user changes it to 3600 and the
    # reasoner flags a change_request + the extractor returns the new value.
    cfg2 = dict(good_config); cfg2["end_time"] = 3600
    prov = MockProvider(
        responses=[good_config, cfg2],
        plans=[
            {"intent": "build", "run_extractor": True},
            {"intent": "build", "run_extractor": True,
             "message": "Sure, switching the horizon to one hour.",
             "change_requests": [{"params": {"end_time": 3600}, "text": "make it 1h"}]},
        ],
    )
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    ctrl.run_turn(st, "ir-only on example network, 2h")
    assert st.confirmed["end_time"] == 7200
    ctrl.run_turn(st, "actually make it 1 hour")
    # the change request was recorded AND marked applied once confirmed reflected it
    assert st.change_requests, "change_requests should no longer be dead"
    assert st.change_requests[-1].params == {"end_time": 3600}
    assert st.change_requests[-1].applied is True
    assert st.confirmed["end_time"] == 3600


def test_gap_auto_resolves_when_param_set(good_config):
    prov = MockProvider(
        responses=[good_config],
        plans=[{"intent": "build", "run_extractor": True,
                "knowledge_gaps": [{"topic": "end_time", "question": "How long?"}]}],
    )
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    ctrl.run_turn(st, "a full ir study")  # good_config includes end_time -> gap resolves
    end_gap = [g for g in st.knowledge_gaps if g.topic == "end_time"]
    assert end_gap and end_gap[0].status == "resolved"


# --- M3.0: code-graph grounding into the reasoner context ----------------------

def test_question_turn_grounds_from_graph_when_available(good_config, monkeypatch):
    # capture the context the reasoner receives
    import fleetpy_copilot.session.reasoner as R
    seen = {}
    orig = R.build_context
    def spy(state, user_text, **kw):
        ctx = orig(state, user_text, **kw)
        seen["knowledge"] = ctx.get("knowledge")
        return ctx
    monkeypatch.setattr(R, "build_context", spy)

    from fleetpy_copilot.knowledge import graph as kg
    kg.clear_cache()
    prov = MockProvider(responses=[good_config],
        plans=[{"intent": "question", "run_extractor": False,
                "message": "Those fleet controls differ in how they assign vehicles."}])
    ctrl = Controller(prov, do_dry_run=False)
    st = SessionState(session_id="s1")
    st.confirmed["op_module"] = "PoolingIRSOnly"  # a module param in play -> candidates
    ctrl.run_turn(st, "how do the fleet control modules differ?")
    if kg.graph_available():
        assert seen["knowledge"]  # grounding was computed + passed into context
        assert "src/fleetctrl/" in seen["knowledge"]
    else:
        assert seen["knowledge"] in (None, "")  # no graph -> no grounding, unchanged


def test_no_graph_leaves_context_knowledge_empty(good_config, monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_GRAPH_DIR", str(tmp_path / "none"))
    from fleetpy_copilot.knowledge import graph as kg
    kg.clear_cache()
    import fleetpy_copilot.session.reasoner as R
    seen = {}
    orig = R.build_context
    monkeypatch.setattr(R, "build_context",
                        lambda s, u, **kw: seen.setdefault("k", orig(s, u, **kw).get("knowledge")) or orig(s, u, **kw))
    prov = MockProvider(responses=[good_config], plans=[{"intent": "build", "run_extractor": True}])
    ctrl = Controller(prov, do_dry_run=False)
    ctrl.run_turn(SessionState(session_id="s1"), "ir-only on example network")
    assert seen.get("k") in (None, "")
    kg.clear_cache()
