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
