"""judge.py — LLM-as-judge for conversation quality (M3.1, dev tool).

Plays a gold conversation through the real :class:`Controller` with a live provider,
then asks the SAME model (temperature 0) to score the resulting transcript against
the gold's rubric. Returns a numeric score + brief rationale. Used by the
auto-improve loop (``eval/improve.py``) to decide if a prompt change helped.

This is a DEV/OPERATOR tool, never part of pytest: it makes live LLM calls. It
scores CONVERSATION quality (did it answer the question, stay natural, track intent)
— complementary to ``eval/harness.py`` which scores single-shot extractor P/R +
dry-run. The judge call is a raw chat completion issued directly against the
provider's endpoint (it is not the reasoner or extractor role), so it is confined
here and does not touch the ``Provider`` protocol.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Mapping, Optional

from fleetpy_copilot.llm import _http, _prompting
from fleetpy_copilot.session.state import SessionState
from fleetpy_copilot.session.controller import Controller
from .golds import Gold


@dataclass
class TurnTrace:
    user: str
    outcome: str
    assistant: str


@dataclass
class JudgedGold:
    gold_id: str
    score: float           # 0..10
    rationale: str
    transcript: List[TurnTrace] = field(default_factory=list)


_JUDGE_SYSTEM = (
    "You are a strict evaluator of a FleetPy configuration copilot's conversation "
    "quality. You are given a transcript and a rubric. Score how well the assistant "
    "met the rubric on a 0 to 10 scale, where 10 is an expert, natural, accurate "
    "copilot and 0 is unhelpful, robotic, wrong, or evasive. Penalize: dumping raw "
    "parameter names instead of answering, inventing facts, ignoring the user's "
    "question, repetition, and refusing reasonable requests. Reward: plain natural "
    "language, accurate grounded answers, tracking intent across turns. Reply with "
    'ONLY a JSON object: {"score": <number 0-10>, "rationale": "<one or two sentences>"}.'
)


def play_gold(gold: Gold, provider, *, do_dry_run: bool = False) -> List[TurnTrace]:
    """Run the gold's user turns through a fresh Controller + session, returning the
    per-turn transcript (what the copilot actually said). No judging here."""
    ctrl = Controller(provider, do_dry_run=do_dry_run)
    state = SessionState(session_id=f"gold-{gold.id}")
    recent: List[dict] = []
    out: List[TurnTrace] = []
    for user in gold.turns:
        r = ctrl.run_turn(state, user, recent_messages=recent)
        out.append(TurnTrace(user=user, outcome=r.outcome, assistant=r.assistant_message))
        recent = recent + [{"role": "user", "content": user},
                           {"role": "assistant", "content": r.assistant_message}]
    return out


def _judge_prompt(gold: Gold, transcript: List[TurnTrace]) -> str:
    lines = [f"RUBRIC:\n{gold.rubric}\n", "TRANSCRIPT:"]
    for t in transcript:
        lines.append(f"  user: {t.user}")
        lines.append(f"  assistant ({t.outcome}): {t.assistant}")
    return "\n".join(lines)


def _raw_complete(provider, system: str, user: str, *, max_tokens: int = 400) -> str:
    """A direct chat completion against the provider's endpoint (OpenAI-compatible
    shape), temperature 0, for the judge only. Reuses the provider's base_url/token/
    model so no new config is needed. Raises ProviderHTTPError on failure."""
    base = getattr(provider, "base_url", None)
    chat_path = getattr(provider, "chat_path", "/v1/chat/completions")
    model = getattr(provider, "model", None)
    token = getattr(provider, "token", "") or getattr(provider, "api_key", "")
    if not base or not model:
        raise RuntimeError("judge needs a real OpenAI-compatible provider (base_url + model)")
    body = {"model": model, "max_tokens": max_tokens, "temperature": 0,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}]}
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = _http.post_json(f"{base}{chat_path}", body, headers=headers)
    return data["choices"][0]["message"]["content"]


def _parse_score(text: str) -> tuple:
    """Extract (score, rationale) from the judge reply; tolerant of fences/prose.

    Reuses the production ``parse_reply`` ({...} extractor) for the JSON object, then
    falls back to a bare number 0-10 if no object is recoverable."""
    try:
        obj = _prompting.parse_reply(text)
        return float(obj.get("score", 0)), str(obj.get("rationale", ""))
    except (_prompting.ReplyParseError, ValueError, TypeError):
        pass
    n = re.search(r"\b(\d+(?:\.\d+)?)\b", text or "")
    return (float(n.group(1)) if n else 0.0), (text or "")[:200]


def judge_gold(gold: Gold, provider, *, do_dry_run: bool = False) -> JudgedGold:
    """Play + judge one gold. Returns a :class:`JudgedGold` with a 0..10 score."""
    transcript = play_gold(gold, provider, do_dry_run=do_dry_run)
    reply = _raw_complete(provider, _JUDGE_SYSTEM, _judge_prompt(gold, transcript))
    score, rationale = _parse_score(reply)
    return JudgedGold(gold_id=gold.id, score=max(0.0, min(10.0, score)),
                      rationale=rationale, transcript=transcript)


def judge_all(golds: List[Gold], provider, *, do_dry_run: bool = False) -> List[JudgedGold]:
    return [judge_gold(g, provider, do_dry_run=do_dry_run) for g in golds]


def mean_score(judged: List[JudgedGold]) -> float:
    return sum(j.score for j in judged) / len(judged) if judged else 0.0
