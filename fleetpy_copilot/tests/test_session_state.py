"""Tests for session/state.py — the 3-tier state, the single mutation path,
change-request satisfaction, and lossless JSON round-trip.

Covers tasks group 2 (session/state) of the copilot-m23-outer-loop change:
  - JSON round-trip equality (confirmed, history, change_requests, knowledge_gaps)
  - apply_mutation provenance (agent vs user) + merge order
  - property: history never loses a repeated value (A->B->A keeps all three)
  - satisfied change-request flips applied; unsatisfied stays open
"""
from hypothesis import given, strategies as st

from fleetpy_copilot.session import state as S
from fleetpy_copilot.session.state import (
    SessionState, ValueEvent, ChangeRequest, KnowledgeGap,
    apply_mutation, mark_satisfied_requests,
)


# --- apply_mutation: provenance + merge ----------------------------------------

def test_apply_mutation_records_provenance_agent_vs_user():
    st_ = SessionState(session_id="s1")
    st_.turn = 1
    recs = apply_mutation(st_, {"fleet_size": 5}, source="agent")
    assert st_.confirmed["fleet_size"] == 5
    assert len(recs) == 1 and recs[0].source == "agent" and recs[0].new == 5 and recs[0].old is None
    assert st_.param_history["fleet_size"][-1].source == "agent"

    st_.turn = 2
    recs = apply_mutation(st_, {"fleet_size": 8}, source="user")
    assert st_.confirmed["fleet_size"] == 8
    assert recs[0].source == "user" and recs[0].old == 5 and recs[0].new == 8
    assert [e.source for e in st_.param_history["fleet_size"]] == ["agent", "user"]


def test_apply_mutation_noop_on_equal_value():
    st_ = SessionState(session_id="s1")
    apply_mutation(st_, {"end_time": 7200}, source="agent")
    recs = apply_mutation(st_, {"end_time": 7200}, source="agent")  # same value
    assert recs == []  # no spurious record
    assert len(st_.param_history["end_time"]) == 1  # history not polluted


def test_apply_mutation_respects_lock_against_agent_not_user():
    st_ = SessionState(session_id="s1", locked=["end_time"])
    apply_mutation(st_, {"end_time": 7200}, source="user")  # user sets it
    # agent cannot overwrite a locked param
    recs = apply_mutation(st_, {"end_time": 3600}, source="agent")
    assert recs == [] and st_.confirmed["end_time"] == 7200
    # but a user edit can
    recs = apply_mutation(st_, {"end_time": 3600}, source="user")
    assert st_.confirmed["end_time"] == 3600 and len(recs) == 1


def test_merge_order_multiple_params_in_iteration_order():
    st_ = SessionState(session_id="s1")
    recs = apply_mutation(st_, {"a": 1, "b": 2, "c": 3}, source="agent")
    assert [r.param for r in recs] == ["a", "b", "c"]


# --- property: history never loses a repeated value ----------------------------

@given(values=st.lists(st.integers(min_value=0, max_value=3), min_size=1, max_size=12))
def test_history_retains_every_distinct_consecutive_change(values):
    """Every value that actually *changes* the param must appear in history, in
    order — a plain dict would overwrite; the history must not."""
    st_ = SessionState(session_id="s1")
    expected = []
    prev = object()
    for i, v in enumerate(values):
        st_.turn = i
        apply_mutation(st_, {"p": v}, source="agent")
        if v != prev:
            expected.append(v)
        prev = v
    got = [e.value for e in st_.param_history.get("p", [])]
    assert got == expected


def test_history_keeps_a_to_b_to_a():
    st_ = SessionState(session_id="s1")
    for i, v in enumerate([5, 10, 5]):
        st_.turn = i
        apply_mutation(st_, {"fleet_size": v}, source="agent")
    assert [e.value for e in st_.param_history["fleet_size"]] == [5, 10, 5]


# --- change-request satisfaction -----------------------------------------------

def test_satisfied_request_marked_applied():
    st_ = SessionState(session_id="s1")
    st_.change_requests.append(ChangeRequest(params={"end_time": 7200}, turn=1, text="2 hours"))
    assert st_.change_requests[0].applied is False
    apply_mutation(st_, {"end_time": 7200}, source="agent")
    newly = mark_satisfied_requests(st_)
    assert len(newly) == 1 and st_.change_requests[0].applied is True


def test_unsatisfied_request_stays_open():
    st_ = SessionState(session_id="s1")
    st_.change_requests.append(ChangeRequest(params={"end_time": 7200}, turn=1))
    apply_mutation(st_, {"end_time": 3600}, source="agent")  # agent ignored the ask
    newly = mark_satisfied_requests(st_)
    assert newly == [] and st_.change_requests[0].applied is False


# --- JSON round-trip ------------------------------------------------------------

def test_state_json_round_trip_equal():
    st_ = SessionState(session_id="sess-123")
    st_.turn = 1
    apply_mutation(st_, {"fleet_size": 5, "end_time": 7200}, source="agent")
    st_.turn = 2
    apply_mutation(st_, {"fleet_size": 10}, source="user")
    st_.change_requests.append(ChangeRequest(params={"fleet_size": 10}, turn=2, text="make it 10", applied=True))
    st_.knowledge_gaps.append(KnowledgeGap(topic="demand_scale", question="Scale demand?", turn=1))
    st_.locked = ["end_time"]
    st_.summary = "fleet 10, 2h"
    st_.status = S.STATUS_READY

    reloaded = SessionState.from_json(st_.to_json())
    assert reloaded.to_json() == st_.to_json()
    assert reloaded.confirmed == {"fleet_size": 10, "end_time": 7200}
    assert [e.value for e in reloaded.param_history["fleet_size"]] == [5, 10]
    assert [e.source for e in reloaded.param_history["fleet_size"]] == ["agent", "user"]
    assert reloaded.change_requests[0].applied is True
    assert reloaded.knowledge_gaps[0].topic == "demand_scale"
    assert reloaded.locked == ["end_time"]


def test_json_round_trip_through_json_module():
    import json
    st_ = SessionState(session_id="s1")
    apply_mutation(st_, {"fleet_size": 5}, source="agent")
    blob = json.dumps(st_.to_json())
    reloaded = SessionState.from_json(json.loads(blob))
    assert reloaded.confirmed == {"fleet_size": 5}


# --- derived turn context -------------------------------------------------------

def test_derive_turn_context():
    st_ = SessionState(session_id="s1")
    assert S.derive_turn_context(st_) == S.TURN_EMPTY
    apply_mutation(st_, {"fleet_size": 5}, source="agent")
    assert S.derive_turn_context(st_, missing_mandatory=3) == S.TURN_PARTIAL
    assert S.derive_turn_context(st_, missing_mandatory=0, ready=True) == S.TURN_COMPLETE
