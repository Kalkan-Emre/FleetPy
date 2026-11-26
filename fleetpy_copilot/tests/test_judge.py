"""Tests for eval/judge.py — the deterministic parts (M3.1 group 2).

The live LLM-judge call is a dev/operator path (not pytest). Here we test what is
deterministic: playing a gold through the Controller with the role-aware MockProvider
produces a transcript, and the score parser is tolerant of messy judge replies.
"""
from fleetpy_copilot.eval.judge import play_gold, _parse_score, mean_score, JudgedGold
from fleetpy_copilot.eval.golds import Gold
from fleetpy_copilot.llm.provider import MockProvider


def test_play_gold_produces_a_transcript():
    gold = Gold(id="t", turns=["hello", "what is random seed?"], rubric="answer it")
    prov = MockProvider(
        responses=[{}],
        plans=[{"intent": "build", "run_extractor": True, "message": "Hi, let's build one."},
               {"intent": "question", "run_extractor": False, "message": "It seeds the RNG."}],
    )
    tr = play_gold(gold, prov, do_dry_run=False)
    assert len(tr) == 2
    assert tr[0].user == "hello" and tr[1].user == "what is random seed?"
    assert tr[1].assistant == "It seeds the RNG." and tr[1].outcome == "Answer"


def test_parse_score_json():
    s, r = _parse_score('{"score": 8.5, "rationale": "clear and grounded"}')
    assert s == 8.5 and "grounded" in r


def test_parse_score_fenced_and_prose():
    s, _ = _parse_score('Here is my verdict:\n```json\n{"score": 7, "rationale": "ok"}\n```')
    assert s == 7.0
    s2, _ = _parse_score("I would rate this a 6 out of 10.")  # bare number fallback
    assert s2 == 6.0


def test_mean_score():
    assert mean_score([JudgedGold("a", 8, ""), JudgedGold("b", 6, "")]) == 7.0
    assert mean_score([]) == 0.0
