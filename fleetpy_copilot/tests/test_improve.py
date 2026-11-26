"""Tests for the auto-improve loop plumbing (M3.1 group 3).

The live loop (propose + judge via LLM) is a dev/operator path. Here we test the
deterministic contract: the in-process reasoner-prompt override works and is always
cleared, and the keep/revert margin logic behaves.
"""
from fleetpy_copilot.llm import _prompting
from fleetpy_copilot.eval.improve import Round, ImproveResult, run_improve


def test_reasoner_override_applies_and_clears():
    base = _prompting.build_reasoner_system()
    _prompting.set_reasoner_system_override("CANDIDATE PROMPT")
    try:
        assert _prompting.build_reasoner_system() == "CANDIDATE PROMPT"
    finally:
        _prompting.set_reasoner_system_override(None)
    assert _prompting.build_reasoner_system() == base  # restored


def test_override_none_uses_baked_in():
    _prompting.set_reasoner_system_override(None)
    assert _prompting.build_reasoner_system() == _prompting._REASONER_SYSTEM


def test_run_improve_clears_override_even_on_no_candidate(monkeypatch):
    # stub judging + proposing so no live calls happen; proposer returns nothing ->
    # loop stops after baseline, and the override must be cleared at the end.
    import fleetpy_copilot.eval.improve as imp
    monkeypatch.setattr(imp, "judge_all", lambda golds, prov, **k: [])
    monkeypatch.setattr(imp, "mean_score", lambda j: 5.0)
    monkeypatch.setattr(imp, "_propose", lambda prov, cur, weak: (None, "idea: add a planner agent"))
    res = run_improve(provider=object(), rounds=2)
    assert _prompting.build_reasoner_system() == _prompting._REASONER_SYSTEM  # cleared
    assert "planner agent" in res.structural_suggestions  # structural captured


def test_keep_requires_margin(monkeypatch):
    # candidate must beat baseline by >= margin to be kept
    import fleetpy_copilot.eval.improve as imp
    scores = iter([5.0, 5.2, 5.0])  # baseline 5.0, candidate 5.2 (margin 0.3 -> revert)
    monkeypatch.setattr(imp, "judge_all", lambda g, p, **k: ["x"])  # non-empty
    monkeypatch.setattr(imp, "mean_score", lambda j: next(scores))
    monkeypatch.setattr(imp, "_weakest", lambda judged, k=3: [])  # skip the .score sort
    monkeypatch.setattr(imp, "_propose", lambda p, c, w: ("X" * 200, ""))
    res = run_improve(provider=object(), rounds=1, margin=0.3)
    assert res.rounds[0].kept is False  # 5.2 < 5.0 + 0.3
    _prompting.set_reasoner_system_override(None)
