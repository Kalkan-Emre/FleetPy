"""golds.py — curated gold conversations for the auto-improve loop (M3.1).

Each gold is a scripted sequence of user turns plus a plain-language rubric for the
LLM judge. Sourced from real `logs/sessions.db` sessions + handwritten cases that
cover the full question surface the copilot must handle: clarifications,
explanations, example values for an input, how changing a parameter affects the
simulation, differences between networks/demands, module comparisons, assume-values,
bad-input recovery, and open-ended setup help.

The golds are DATA only — scoring lives in ``eval/judge.py`` and the loop in
``eval/improve.py``. No LLM here; this just loads + validates the fixtures.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import List

_GOLDS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "golds", "conversations.json")


@dataclass
class Gold:
    """One gold conversation: an id, the scripted user turns, and a judge rubric."""
    id: str
    turns: List[str]
    rubric: str
    source: str = ""
    note: str = ""


def load_golds(path: str = _GOLDS_PATH) -> List[Gold]:
    """Load + validate the gold fixtures. Raises if a gold is missing turns/rubric
    (a malformed gold would silently weaken the eval)."""
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    golds: List[Gold] = []
    for g in raw:
        turns = g.get("turns")
        rubric = g.get("rubric")
        gid = g.get("id")
        if not gid or not isinstance(turns, list) or not turns or not rubric:
            raise ValueError(f"malformed gold (needs id, non-empty turns, rubric): {g!r}")
        golds.append(Gold(id=gid, turns=[str(t) for t in turns], rubric=str(rubric),
                          source=str(g.get("source", "")), note=str(g.get("note", ""))))
    return golds
