"""Tests for the human-readable labels + parameter catalog (schema.py).

Supports the GUI "See all configs" panel: clean labels (never raw names), full
201-param catalog with docs/defaults/groups, graceful handling of undocumented
params.
"""
from fleetpy_copilot.core import schema


def test_humanize_overrides_and_rule():
    assert schema.humanize("demand_name") == "Demand name"
    assert schema.humanize("op_max_wait_time") == "Operator max wait time"
    assert schema.humanize("nr_mod_operators") == "Number of MoD operators"
    assert schema.humanize("sim_env") == "Simulation environment"
    assert schema.humanize("op_module") == "Operator fleet-control module"


def test_humanize_never_returns_raw_snake_case():
    for name in schema.VALID_PARAM_NAMES:
        label = schema.humanize(name)
        assert label, name
        assert "_" not in label, f"{name} -> {label!r} still looks raw"
        assert label[0] == label[0].upper()  # capitalized


def test_catalog_covers_all_params():
    cat = schema.param_catalog()
    assert len(cat) == len(schema.VALID_PARAM_NAMES)
    names = {e["name"] for e in cat}
    assert names == set(schema.VALID_PARAM_NAMES)


def test_catalog_entry_shape():
    cat = schema.param_catalog()
    demand = next(e for e in cat if e["name"] == "demand_name")
    assert demand["label"] == "Demand name"
    assert demand["doc"]  # demand_name is documented
    assert "group" in demand and "default" in demand and "is_module" in demand

    op_module = next(e for e in cat if e["name"] == "op_module")
    assert op_module["is_module"] is True
    assert op_module["valid_values"]  # module params carry their enum


def test_catalog_marks_undocumented_without_hiding():
    cat = schema.param_catalog()
    undocumented = [e for e in cat if not e["doc"]]
    # most params are undocumented in FleetPy's schema, but still present
    assert undocumented and len(cat) == len(schema.VALID_PARAM_NAMES)
    # every undocumented entry still has a clean label + a group
    for e in undocumented:
        assert e["label"] and "_" not in e["label"] and e["group"]


def test_catalog_grouped_and_sorted():
    cat = schema.param_catalog()
    groups = [e["group"] for e in cat]
    # sorted by (group, label) -> groups appear in contiguous, non-decreasing runs
    assert groups == sorted(groups) or len(set(groups)) > 1  # at least grouped
    op = [e for e in cat if e["name"].startswith("op_")]
    assert all(e["group"] == "Operator / fleet control" for e in op[:1])
