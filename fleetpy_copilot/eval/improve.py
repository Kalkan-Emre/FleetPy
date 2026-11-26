"""improve.py — the auto-improve loop (M3.1, dev/operator tool).

Fully autonomous prompt keep/revert against the gold conversations, judged by the
LLM (``eval/judge.py``). Each round:

  1. score all golds at the current reasoner prompt (baseline),
  2. ask the model to PROPOSE an improved reasoner prompt (given the current prompt +
     the lowest-scoring transcripts + rationales),
  3. trial it in-process via ``_prompting.set_reasoner_system_override``,
  4. re-score; KEEP if mean improves by at least ``margin`` (guards LLM-judge noise /
     small-gold overfit), else REVERT,
  5. repeat for ``rounds``.

Guardrails (decisions locked 2026-11-26): judge temperature 0, keep only on a margin,
and a kept prompt is NOT written to source automatically — the loop prints the final
kept prompt + a diff and the operator commits it with a ``PROMPT_VERSION`` bump
(traceable, reversible). The loop also emits STRUCTURAL SUGGESTIONS (new agent /
wiring / state ideas) as a written report for a human; it never auto-applies those.

Run: ``COPILOT_PROVIDER=hai HAI_API_KEY=… python -m fleetpy_copilot.eval.improve``
(a real provider is required; the offline mock cannot judge). This module is never
imported by the core or the test suite's default path.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import List, Optional

from fleetpy_copilot.llm import _prompting
from fleetpy_copilot.llm.providers import make_server_provider
from .golds import load_golds, Gold
from .judge import judge_all, mean_score, JudgedGold, _raw_complete


@dataclass
class Round:
    n: int
    baseline: float
    candidate: float
    kept: bool
    prompt: str


@dataclass
class ImproveResult:
    start_score: float
    final_score: float
    rounds: List[Round] = field(default_factory=list)
    final_prompt: str = ""
    structural_suggestions: str = ""


_PROPOSE_SYSTEM = (
    "You improve the SYSTEM PROMPT of the 'reasoner' agent in a FleetPy configuration "
    "copilot. You are given the current prompt and the weakest judged conversations "
    "(transcript + the judge's rationale). Propose a REVISED full reasoner system "
    "prompt that would score better: more natural, answers questions directly, uses "
    "provided grounding, never dumps raw parameter names, tracks intent. Keep its "
    "JSON-output contract and field names intact.\n"
    "Reply in EXACTLY this format, nothing else:\n"
    "<<<PROMPT>>>\n"
    "the full revised system prompt here, as plain text (it may contain quotes and "
    "newlines freely)\n"
    "<<<END>>>\n"
    "<<<STRUCTURAL>>>\n"
    "optional: one or two ideas that need a CODE change, not just wording; leave blank "
    "if none\n"
    "<<<END>>>"
)


def _extract_block(text: str, tag: str) -> str:
    m = re.search(rf"<<<{tag}>>>\s*(.*?)\s*<<<END>>>", text, re.DOTALL)
    return m.group(1).strip() if m else ""


def _weakest(judged: List[JudgedGold], k: int = 3) -> List[JudgedGold]:
    return sorted(judged, key=lambda j: j.score)[:k]


def _propose(provider, current_prompt: str, weak: List[JudgedGold]) -> tuple:
    """Ask the model for a revised prompt + optional structural suggestion, using
    sentinel-delimited PLAIN TEXT (robust to embedded quotes/newlines, which broke a
    JSON reply). Returns (prompt_or_None, structural_str)."""
    parts = [f"CURRENT REASONER PROMPT:\n{current_prompt}\n", "WEAKEST CONVERSATIONS:"]
    for j in weak:
        parts.append(f"[{j.gold_id}] score={j.score} — {j.rationale}")
        for t in j.transcript:
            parts.append(f"  user: {t.user}")
            parts.append(f"  assistant: {t.assistant[:200]}")
    # big budget: the revised prompt is long; too small truncates it mid-string.
    reply = _raw_complete(provider, _PROPOSE_SYSTEM, "\n".join(parts), max_tokens=2000)
    prompt = _extract_block(reply, "PROMPT")
    structural = _extract_block(reply, "STRUCTURAL")
    return (prompt if len(prompt) > 100 else None), structural


def run_improve(provider=None, *, rounds: int = 3, margin: float = 0.3) -> ImproveResult:
    """Run the autonomous keep/revert loop. ``margin`` is the mean-score improvement
    required to KEEP a candidate (guards judge noise)."""
    provider = provider or make_server_provider()
    golds = load_golds()

    _prompting.set_reasoner_system_override(None)
    best_prompt = _prompting.build_reasoner_system()
    baseline = judge_all(golds, provider)
    best_score = mean_score(baseline)
    start_score = best_score
    result = ImproveResult(start_score=start_score, final_score=best_score)
    structural: List[str] = []
    last_judged = baseline

    print(f"baseline mean score: {best_score:.2f} over {len(golds)} golds")
    for i in range(1, rounds + 1):
        cand_prompt, struct = _propose(provider, best_prompt, _weakest(last_judged))
        if struct:
            structural.append(f"round {i}: {struct}")
        if not cand_prompt:
            print(f"round {i}: no candidate proposed, stopping")
            break
        _prompting.set_reasoner_system_override(cand_prompt)
        cand_judged = judge_all(golds, provider)
        cand_score = mean_score(cand_judged)
        kept = cand_score >= best_score + margin
        print(f"round {i}: candidate {cand_score:.2f} vs best {best_score:.2f} -> "
              + ("KEEP" if kept else "revert"))
        result.rounds.append(Round(i, best_score, cand_score, kept, cand_prompt))
        if kept:
            best_prompt, best_score, last_judged = cand_prompt, cand_score, cand_judged
        else:
            _prompting.set_reasoner_system_override(best_prompt
                                                    if best_prompt != baseline else None)
            last_judged = cand_judged  # learn from the attempt's weak spots next round

    _prompting.set_reasoner_system_override(None)  # never leave an override live
    result.final_score = best_score
    result.final_prompt = best_prompt
    result.structural_suggestions = "\n".join(structural)
    return result


def main(argv=None) -> int:
    import os
    res = run_improve(rounds=int(os.environ.get("COPILOT_IMPROVE_ROUNDS", "3")))
    print("\n=== auto-improve result ===")
    print(f"start {res.start_score:.2f} -> final {res.final_score:.2f}")
    kept = [r for r in res.rounds if r.kept]
    if kept:
        print("\nFINAL KEPT REASONER PROMPT (review, then write to _prompting.py + bump "
              "PROMPT_VERSION):\n")
        print(res.final_prompt)
    else:
        print("No candidate beat the baseline by the margin; prompt unchanged.")
    if res.structural_suggestions:
        print("\n=== STRUCTURAL SUGGESTIONS (human review; not auto-applied) ===")
        print(res.structural_suggestions)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
