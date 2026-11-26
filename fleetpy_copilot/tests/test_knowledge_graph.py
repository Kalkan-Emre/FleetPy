"""Tests for knowledge/graph.py — optional FleetPy code-graph grounding (M3.0).

The graph-present cases use the real graph at knowledge_graph/graphify-out/ and
skip if it hasn't been built. The no-graph case is the CI default and must be a
clean no-op (every function returns None/False), proving the copilot is unchanged
without a graph.
"""
import pytest

from fleetpy_copilot.knowledge import graph as kg


# --- no-graph fallback (CI default: COPILOT_GRAPH_DIR points nowhere) -----------

def test_no_graph_is_clean_noop(monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_GRAPH_DIR", str(tmp_path / "nonexistent"))
    kg.clear_cache()
    assert kg.graph_available() is False
    assert kg.explain("PoolingIRSOnly") is None
    assert kg.compare(["PoolingIRSOnly", "RidePoolingBatchAssignmentFleetcontrol"]) is None
    assert kg.query("how do fleet controls differ?", candidates=["PoolingIRSOnly"]) is None
    kg.clear_cache()


def test_import_does_not_pull_in_graphify():
    # env-agnostic: importing the adapter must not require graphify installed
    import sys
    import importlib
    importlib.import_module("fleetpy_copilot.knowledge.graph")
    # the module imports only stdlib + core.schema at load; graphify is never imported here
    assert "graphify" not in [m for m in sys.modules if m == "graphify"]


def test_unknown_class_returns_none(monkeypatch, tmp_path):
    monkeypatch.setenv("COPILOT_GRAPH_DIR", str(tmp_path / "nope"))
    kg.clear_cache()
    assert kg.explain("TotallyNotAClass") is None
    kg.clear_cache()


# --- graph-present (uses the real built graph; skip if absent) ------------------

def _has_graph():
    kg.clear_cache()
    return kg.graph_available()


requires_graph = pytest.mark.skipif(not _has_graph(), reason="FleetPy code graph not built")


@requires_graph
def test_explain_grounds_in_real_source():
    kg.clear_cache()
    out = kg.explain("RidePoolingBatchAssignmentFleetcontrol")
    assert out and "src/fleetctrl/" in out  # cites the real source file
    assert "extends" in out or "key methods" in out  # grounded structure


@requires_graph
def test_compare_lists_multiple_options():
    kg.clear_cache()
    out = kg.compare(["PoolingIRSOnly", "RidePoolingBatchAssignmentFleetcontrol"])
    assert out and out.count("\n") >= 1  # one grounded line per resolved option
    assert "src/" in out


@requires_graph
def test_query_with_candidates_grounds():
    kg.clear_cache()
    from fleetpy_copilot.core import schema
    out = kg.query("how do the fleet control modules differ?",
                   candidates=schema.valid_values_for("op_module"))
    assert out and "src/fleetctrl/" in out
