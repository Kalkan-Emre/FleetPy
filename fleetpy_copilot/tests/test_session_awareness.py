"""Tests for session/changeawareness.py and session/gaps.py (tasks group 8).

Change-awareness: deterministic churn/revert detection over param_history; exact
flag conditions; no side effects. Gaps: advisory, distinct from mandatory slots;
no double-ask; an open gap does not block.
"""
from fleetpy_copilot.session.state import SessionState, apply_mutation, KnowledgeGap
from fleetpy_copilot.session import changeawareness as ca
from fleetpy_copilot.session import gaps as gaps_mod


def _history(state, param, values, source="agent", confirmed_idx=None):
    for i, v in enumerate(values):
        state.turn = i
        apply_mutation(state, {param: v}, source=source,
                       confirmed=(confirmed_idx is not None and i == confirmed_idx))


# --- change-awareness: exact flag conditions -----------------------------------

def test_two_or_more_changes_flag():
    st = SessionState(session_id="s1")
    _history(st, "fleet_size", [5, 10, 8])
    flags = ca.detect(st)
    assert len(flags) == 1
    f = flags[0]
    assert f.param == "fleet_size" and f.values == [5, 10, 8]
    assert ca.REASON_MULTI_CHANGE in f.reasons


def test_single_set_does_not_flag():
    st = SessionState(session_id="s1")
    _history(st, "end_time", [7200])
    assert ca.detect(st) == []


def test_change_after_confirm_flags():
    st = SessionState(session_id="s1")
    # value confirmed at index 0, then changed
    _history(st, "fleet_size", [5, 9], confirmed_idx=0)
    flags = ca.detect(st)
    assert flags and ca.REASON_CHANGE_AFTER_CONFIRM in flags[0].reasons


def test_revert_flags_sweep_candidate():
    st = SessionState(session_id="s1")
    _history(st, "fleet_size", [5, 10, 5])  # A -> B -> A
    flags = ca.detect(st)
    assert flags and ca.REASON_REVERT in flags[0].reasons
    assert flags[0].sweep_candidate is True


def test_detect_has_no_side_effects():
    st = SessionState(session_id="s1")
    _history(st, "fleet_size", [5, 10, 8])
    before = st.to_json()
    ca.detect(st)
    assert st.to_json() == before  # unchanged


def test_flags_sorted_most_changed_first():
    st = SessionState(session_id="s1")
    _history(st, "a", [1, 2])          # 1 change
    _history(st, "b", [1, 2, 3, 4])    # 3 changes
    flags = ca.detect(st)
    assert [f.param for f in flags] == ["b", "a"]


def test_unhashable_values_do_not_crash_revert():
    st = SessionState(session_id="s1")
    # dict-valued params (e.g. op_fleet_composition) arrive for some FleetPy params
    _history(st, "op_fleet_composition", [{"default": 5}, {"default": 10}, {"default": 5}])
    flags = ca.detect(st)
    assert flags and ca.REASON_REVERT in flags[0].reasons


# --- gaps: distinct from mandatory slots ---------------------------------------

def test_add_and_resolve_gap():
    st = SessionState(session_id="s1")
    gaps_mod.add_gap(st, "demand_scale", "Scale the demand?")
    assert len(gaps_mod.open_gaps(st)) == 1
    assert gaps_mod.resolve_gap(st, "demand_scale") is True
    assert gaps_mod.open_gaps(st) == []


def test_add_gap_does_not_duplicate_open_topic():
    st = SessionState(session_id="s1")
    gaps_mod.add_gap(st, "demand_scale", "Scale?")
    gaps_mod.add_gap(st, "demand_scale", "Scale again?")
    assert len(gaps_mod.open_gaps(st)) == 1


def test_gap_filtered_out_when_it_is_a_mandatory_slot():
    st = SessionState(session_id="s1")
    gaps_mod.add_gap(st, "sim_env", "Which sim env?")
    gaps_mod.add_gap(st, "demand_scale", "Scale demand?")
    # sim_env is a mandatory slot this turn -> must NOT also surface as a gap
    surfaced = gaps_mod.filter_gaps_against_slots(st, ["sim_env"])
    topics = {g.topic for g in surfaced}
    assert topics == {"demand_scale"}


def test_resolve_satisfied_gap_when_param_set():
    st = SessionState(session_id="s1")
    gaps_mod.add_gap(st, "demand_scale", "Scale demand?")
    apply_mutation(st, {"demand_scale": 1.5}, source="user")
    done = gaps_mod.resolve_satisfied_gaps(st)
    assert done == ["demand_scale"] and gaps_mod.open_gaps(st) == []
