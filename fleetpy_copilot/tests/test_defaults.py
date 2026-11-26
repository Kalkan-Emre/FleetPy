"""Tests for session/defaults.py — curated newcomer-safe defaults (M2.4 group 1)."""
from fleetpy_copilot.session import defaults
from fleetpy_copilot.core import schema


def test_smart_defaults_are_all_known_params():
    for p in defaults.SMART_DEFAULTS:
        assert schema.is_known_param(p), f"{p} is not a real FleetPy param"


def test_no_study_shaping_param_has_a_default():
    # the two sets must be disjoint — we never auto-fill something that defines the study
    assert not (set(defaults.SMART_DEFAULTS) & defaults.STUDY_SHAPING)


def test_proposable_defaults_filters_missing_only():
    missing = ["random_seed", "nr_mod_operators", "end_time", "fleet_unknownparam"]
    out = defaults.proposable_defaults(missing, confirmed={})
    assert out == {"random_seed": 0, "nr_mod_operators": 1}
    # end_time is study-shaping -> excluded; unknown param -> excluded


def test_proposable_skips_already_confirmed():
    out = defaults.proposable_defaults(["random_seed", "user_max_decision_time"],
                                       confirmed={"random_seed": 42})
    assert out == {"user_max_decision_time": 0}  # random_seed already set, left alone


def test_proposable_empty_when_nothing_safe():
    out = defaults.proposable_defaults(["sim_env", "op_module", "network_name"], confirmed={})
    assert out == {}  # all study-shaping


def test_default_for_and_has_default():
    assert defaults.smart_default_for("random_seed") == 0
    assert defaults.has_default("random_seed") is True
    assert defaults.smart_default_for("sim_env") is None
    assert defaults.has_default("sim_env") is False
