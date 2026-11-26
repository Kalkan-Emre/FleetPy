"""_prompting.py — shared prompt construction + reply parsing for real providers.

A real LLM must (1) be told it may use only FleetPy's closed vocabulary and
return JSON, (2) receive any validation ``correction`` from a prior attempt, and
(3) have its free-text reply parsed back into a ``{param: value}`` dict. Both the
OpenAI-compatible and Anthropic providers share this, so prompt wording and JSON
extraction live in one place (and can be unit-tested without a network).

The deterministic validator remains the authority — this module only *shapes* the
request and *extracts* the dict; it never judges correctness.
"""
from __future__ import annotations

import json
import re
from typing import Dict, Mapping, Optional

from fleetpy_copilot.core import schema


class ReplyParseError(ValueError):
    """The model's reply did not contain a usable ``{param: value}`` JSON object.

    Distinct from a transport error: the call succeeded but the model broke the
    output contract (e.g. replied in prose). Subclasses ``ValueError`` so existing
    ``except ValueError`` callers keep working; ``generate_config`` catches it
    specifically and routes it into the repair loop as a correction rather than
    crashing the request.
    """


#: Version of the prompt surface (system + user builders below). Bump whenever the
#: wording or grounding changes, and add a PROMPT_CHANGELOG.md entry, so a scoreboard
#: can be attributed to the exact prompt that produced it (M2.5).
PROMPT_VERSION = "v5"

_SYSTEM = (
    "You translate a natural-language Mobility-on-Demand simulation request into a "
    "FleetPy scenario configuration. Return ONLY a single JSON object mapping "
    "parameter names to values — no prose, no explanation, no markdown fences. "
    "Use ONLY parameter names and module values from the provided schema; never "
    "invent a name or a module value. For a module-selecting parameter you MUST "
    "choose one of its listed valid values verbatim. If you are unsure of a "
    "parameter, OMIT it rather than guessing — a missing value will be asked for, "
    "but a wrong value is a mistake."
)


def build_system_prompt(schema_hint: Optional[Mapping[str, object]] = None) -> str:
    """Compose the system prompt, grounding the model in the closed vocabulary.

    ``schema_hint`` may override the default (e.g. a trimmed, task-relevant slice);
    when absent we attach the module-selecting params and their enums, which is the
    part a model most needs and most often gets wrong.
    """
    if schema_hint and "text" in schema_hint:
        return str(schema_hint["text"])
    enums = schema.module_enums()
    enum_lines = "\n".join(f"  {p}: {vals}" for p, vals in sorted(enums.items()))
    # v2: list ALL valid parameter names, not just the count. Finding A from the
    # first live baseline: the model invented plausible-but-invalid names
    # (number_of_vehicles, simulation_time_steps) which validation then dropped.
    # Giving it the real closed name-set lets it pick correct names (e.g.
    # op_fleet_composition, start_time/end_time) instead of inventing them.
    all_names = ", ".join(sorted(schema.VALID_PARAM_NAMES))
    # ground the file-backed fields in the REAL on-disk values so the model picks an
    # existing network/demand/… instead of inventing one (e.g. network_name="example"
    # or ="NetworkBasic"). Function-local import avoids an llm->session cycle.
    data_lines = ""
    try:
        from fleetpy_copilot.session import datacatalog
        cat = datacatalog.catalog()
        parts = []
        if cat.get("network_name"):
            parts.append(f"  network_name (pick one, a directory): {cat['network_name']}")
        if cat.get("demand_name"):
            parts.append(f"  demand_name (pick one, a directory): {cat['demand_name']}")
        if cat.get("vehicle_types"):
            parts.append(f"  vehicle types for op_fleet_composition: {cat['vehicle_types']}")
        if parts:
            data_lines = ("\n\nFile-backed fields — use ONLY these real values found on disk "
                          "(never invent a name; rq_file depends on the chosen demand+network "
                          "so omit it unless you know it exists):\n" + "\n".join(parts))
    except Exception:
        data_lines = ""
    return (
        f"{_SYSTEM}\n\n"
        f"Module-selecting parameters and their ONLY valid values:\n{enum_lines}\n\n"
        f"The ONLY valid parameter names ({len(schema.VALID_PARAM_NAMES)} total) are:\n"
        f"{all_names}\n\n"
        f"Use a name from this list verbatim or omit it; any other name is invalid "
        f"and will be discarded."
        f"{data_lines}"
    )


def build_user_prompt(prompt: str, correction: Optional[str] = None) -> str:
    """The user turn: the request, plus any correction from a prior failed attempt."""
    if correction:
        return (
            f"{prompt}\n\n"
            f"Your previous attempt was invalid. Fix exactly these problems and "
            f"return corrected JSON:\n{correction}"
        )
    return prompt


# --- reasoner role (Agent 1) ---------------------------------------------------

_REASONER_SYSTEM = (
    "You are a friendly, concise assistant helping a user configure a FleetPy "
    "mobility-on-demand simulation by chatting. You do NOT write config values "
    "yourself; a separate extractor does that. Your job each turn is to understand "
    "what the user said, decide the plan, and WRITE THE REPLY the user will read.\n\n"
    "Reply with ONLY a single JSON object (no prose outside it, no code fences):\n"
    '  "intent": "build" | "question" | "manual_review" | "smalltalk"\n'
    '  "message": the actual reply shown to the user this turn (REQUIRED, always). '
    "Write it as a real person would: acknowledge what they just gave you, say what "
    "you have so far and what is assumed, and if anything is still needed, ask for it "
    "in one or two natural sentences. Do NOT list raw parameter names in prose (the UI "
    "shows those separately as clickable options).\n"
    '  "answer": for a question/manual_review, the explanation (may equal message); else ""\n'
    '  "ask": parameter names (from the catalog) still genuinely needed from the user; '
    "put low-stakes ones in defaults instead\n"
    '  "defaults": low-stakes parameter names safe to auto-fill so you do not bother '
    "the user (e.g. random_seed, nr_mod_operators, user_max_decision_time)\n"
    '  "run_extractor": true to (re)build the config from the request this turn; false '
    "for a pure question/smalltalk/manual-review with nothing new to parse\n"
    '  "knowledge_gaps": list of {"topic": <param name or short key>, "question": <one '
    "sentence>} for under-specified DESIGN CHOICES worth flagging, e.g. the user has not "
    "decided fleet size yet and it drives the whole study. Advisory and non-blocking; "
    "do NOT put schema-mandatory missing params here (those go in ask). Only flag what "
    "genuinely matters; an empty list is fine.\n"
    '  "change_requests": list of {"params": {name: value}, "text": <what the user said>} '
    "when the user asks to CHANGE a value they already set this session. Use the real "
    "catalog param names. Empty list if nothing changed.\n"
    '  "notes": one short internal rationale line (not shown to the user)\n\n'
    "STYLE for message/answer — this matters:\n"
    "  * Sound human and specific to THIS message. Never reuse a fixed template.\n"
    "  * Do NOT use the em dash or hyphens as sentence punctuation; write plain "
    "sentences with commas and periods. (Hyphens inside a real parameter value are "
    "fine.)\n"
    "  * Be brief and warm. No boilerplate like 'To make this runnable I still need'.\n"
    "  * If you flag a knowledge_gap, mention it NATURALLY in the message as a gentle "
    "suggestion, do not nag or list it mechanically.\n"
    "  * If the user asked you to assume or pick values, propose sensible ones "
    "(name them in ask/defaults as appropriate, set run_extractor=true) and say which "
    "you chose and why, in plain language.\n"
    "Rules: use ONLY parameter names present in the provided catalog; never invent "
    "names. For 'explain these parameters' set intent=question, run_extractor=false.\n"
    "If the context has a non-empty 'data_facts' object, the user is asking ABOUT a "
    "dataset (a network, demand set, vehicle type, zone or infra). Set intent=question, "
    "run_extractor=false, and write 'message' from those facts: cite the real numbers "
    "(node/edge counts, CRS, request-file counts, vehicle spec, zone/depot counts). For "
    "a comparison, contrast the two entries plainly. Never state a value that is not in "
    "data_facts; if a fact is missing there, say you do not have it.\n"
    "If the context has a non-empty 'knowledge' string (facts from the FleetPy source "
    "graph about a module or class, e.g. its base classes and methods), BASE any "
    "explanation of that module/class on it and do not invent behavior beyond it."
)


def build_reasoner_prompt(context: Mapping[str, object]) -> str:
    """The reasoner's user turn: a compact JSON-ish dump of the curated context
    (current config, history, open slots, catalog slice, the user's message).
    The system prompt tells it to reply with the plan JSON."""
    return (
        "Here is the current session context. Decide the plan for this turn.\n\n"
        + json.dumps(context, default=str, indent=2)
    )


#: in-process override for the reasoner system prompt, set only by the auto-improve
#: loop (eval/improve.py) while trialling a candidate prompt. None = use the baked-in
#: _REASONER_SYSTEM. Never persisted; a kept candidate is written to the file + version
#: bumped by a human. Keeps the loop from editing source mid-run.
_REASONER_SYSTEM_OVERRIDE = None


def set_reasoner_system_override(text) -> None:
    """Set (or clear with None) the in-process reasoner-prompt override. Dev/eval use
    only — the live server never calls this."""
    global _REASONER_SYSTEM_OVERRIDE
    _REASONER_SYSTEM_OVERRIDE = text


def build_reasoner_system() -> str:
    """The reasoner role's system prompt (Agent 1). Honors an in-process override set
    by the auto-improve loop; otherwise the baked-in prompt."""
    return _REASONER_SYSTEM_OVERRIDE if _REASONER_SYSTEM_OVERRIDE else _REASONER_SYSTEM



_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def parse_reply(text: str) -> Dict[str, object]:
    """Extract the ``{param: value}`` dict from a model's text reply.

    Tolerates markdown code fences and leading/trailing prose by falling back to
    the first balanced ``{...}`` span. Raises ``ValueError`` if no JSON object can
    be recovered — the caller (a provider) turns that into a correction/retry.
    """
    if text is None:
        raise ReplyParseError("empty reply")
    candidate = text.strip()

    fenced = _FENCE_RE.search(candidate)
    if fenced:
        candidate = fenced.group(1).strip()

    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ReplyParseError(f"no JSON object found in reply: {text[:200]!r}")
        try:
            obj = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            raise ReplyParseError(f"no valid JSON object in reply: {text[:200]!r}")

    if not isinstance(obj, dict):
        raise ReplyParseError(f"reply JSON is not an object: {type(obj).__name__}")
    return obj
