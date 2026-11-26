"""Tests for the gold conversation fixtures + loader (M3.1 group 1)."""
from fleetpy_copilot.eval.golds import load_golds, Gold


def test_golds_load_and_validate():
    golds = load_golds()
    assert len(golds) >= 6  # the curated set
    assert all(isinstance(g, Gold) and g.turns and g.rubric for g in golds)


def test_golds_cover_the_question_surface():
    ids = {g.id for g in load_golds()}
    # the full surface the user asked for must be represented
    for required in ("explain-and-example-values", "param-impact",
                     "network-demand-differences", "module-comparison",
                     "assume-and-explain", "bad-input-recovery"):
        assert required in ids, f"missing gold: {required}"


def test_malformed_gold_rejected(tmp_path):
    import json
    p = tmp_path / "bad.json"
    p.write_text(json.dumps([{"id": "x", "turns": [], "rubric": "r"}]))  # empty turns
    import pytest
    with pytest.raises(ValueError):
        load_golds(str(p))
