"""reasoner.py — Agent 1: the session reasoner / orchestrator.

The reasoner is the part of the copilot that *thinks about the conversation* before
the extractor touches config. Each turn it reads the whole picture — recent
messages, the current config, per-param history (manual vs agent), change requests,
knowledge gaps, the still-missing mandatory slots, and a slice of the schema
catalog — and emits a small JSON **plan**:

    {
      "intent":        "build" | "question" | "manual_review" | "smalltalk",
      "answer":        "<prose, when the user asked something or after a manual edit>",
      "ask":           ["param", …],      # missing params worth asking the user
      "defaults":      ["param", …],      # low-stakes params to auto-fill (names only)
      "run_extractor": true | false,      # (re)build config from the request this turn?
      "notes":         "<one-line rationale>"
    }

The reasoner **plans; it never writes config**. It names params to default/ask; the
controller applies defaults via the single ``apply_mutation`` path and calls the
extractor when asked. A malformed or missing plan degrades safely to a plain
``build`` turn, so the model can never wedge the loop.

Stateless-provider invariant holds: the context is a *curated state summary*, not a
replayed chat transcript.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional

from fleetpy_copilot.core import schema
from .state import SessionState
from . import datacatalog
from . import dataprofile

# valid intents; anything else is coerced to "build"
INTENT_BUILD = "build"
INTENT_QUESTION = "question"
INTENT_MANUAL_REVIEW = "manual_review"
INTENT_SMALLTALK = "smalltalk"
_VALID_INTENTS = {INTENT_BUILD, INTENT_QUESTION, INTENT_MANUAL_REVIEW, INTENT_SMALLTALK}


@dataclass
class TurnPlan:
    """The reasoner's plan for one turn (parsed + validated from its JSON reply)."""
    intent: str = INTENT_BUILD
    message: str = ""   # the natural, user-facing reply the reasoner authored
    answer: str = ""
    ask: List[str] = field(default_factory=list)
    defaults: List[str] = field(default_factory=list)
    run_extractor: bool = True
    notes: str = ""
    #: under-specified design choices the reasoner wants to flag (advisory,
    #: non-blocking). Each: {"topic": <param-or-key>, "question": <what to ask>}.
    knowledge_gaps: List[Dict[str, str]] = field(default_factory=list)
    #: changes to already-confirmed values the reasoner detected this turn.
    #: Each: {"params": {name: value, …}, "text": <user's phrasing>}.
    change_requests: List[Dict[str, object]] = field(default_factory=list)

    @classmethod
    def safe_build(cls, notes: str = "fallback: treated as a build request") -> "TurnPlan":
        """The safe default when there is no usable plan — behave like today's
        extractor-only turn so a bad reasoner reply never wedges the loop."""
        return cls(intent=INTENT_BUILD, run_extractor=True, notes=notes)


def parse_plan(raw: Mapping[str, object]) -> TurnPlan:
    """Validate a reasoner reply dict into a :class:`TurnPlan`.

    Tolerant by design: unknown intent -> ``build``; missing keys -> safe defaults;
    non-list ask/defaults -> ``[]``; param names filtered to real ones. Never raises
    — a garbage plan becomes a ``build`` plan.
    """
    if not isinstance(raw, Mapping):
        return TurnPlan.safe_build("fallback: reasoner reply was not an object")

    intent = str(raw.get("intent", INTENT_BUILD)).strip().lower()
    if intent not in _VALID_INTENTS:
        intent = INTENT_BUILD

    def _name_list(key: str) -> List[str]:
        v = raw.get(key)
        if not isinstance(v, list):
            return []
        out, seen = [], set()
        for x in v:
            if isinstance(x, str) and schema.is_known_param(x) and x not in seen:
                seen.add(x)
                out.append(x)
        return out

    answer = str(raw.get("answer", "") or "")
    message = str(raw.get("message", "") or "")
    ask = _name_list("ask")
    defaults = _name_list("defaults")
    run_extractor = raw.get("run_extractor")
    # default: build/manual turns run the extractor unless told not to; a pure
    # question/smalltalk defaults to NOT running it.
    if not isinstance(run_extractor, bool):
        run_extractor = intent in (INTENT_BUILD, INTENT_MANUAL_REVIEW)
    notes = str(raw.get("notes", "") or "")

    # knowledge gaps: list of {topic, question}; drop malformed/empty entries.
    gaps: List[Dict[str, str]] = []
    gv = raw.get("knowledge_gaps")
    if isinstance(gv, list):
        for g in gv:
            if isinstance(g, Mapping):
                topic = str(g.get("topic", "") or "").strip()
                question = str(g.get("question", "") or "").strip()
                if topic and question:
                    gaps.append({"topic": topic, "question": question})

    # change requests: list of {params: {name: value}, text}; keep only known params.
    changes: List[Dict[str, object]] = []
    cv = raw.get("change_requests")
    if isinstance(cv, list):
        for c in cv:
            if not isinstance(c, Mapping):
                continue
            params = c.get("params")
            if not isinstance(params, Mapping):
                continue
            kept = {k: v for k, v in params.items()
                    if isinstance(k, str) and schema.is_known_param(k)}
            if kept:
                changes.append({"params": dict(kept), "text": str(c.get("text", "") or "")})

    return TurnPlan(intent=intent, message=message, answer=answer, ask=ask, defaults=defaults,
                    run_extractor=run_extractor, notes=notes,
                    knowledge_gaps=gaps, change_requests=changes)


def build_context(
    state: SessionState,
    user_text: str,
    *,
    recent_messages: Optional[List[Mapping[str, str]]] = None,
    open_slots: Optional[List[str]] = None,
    manual_review: bool = False,
    catalog_limit: int = 40,
    knowledge: Optional[str] = None,
) -> Dict[str, object]:
    """Assemble the curated reasoner context from session state + the schema catalog.

    This is a *summary*, not a transcript: the current config, a compact per-param
    history (name -> [values] with source), open change requests + knowledge gaps,
    the still-missing mandatory slots, the latest user message, and a trimmed
    catalog slice (relevant/undecided params) so the reasoner can explain or ask
    without the full ~200-param dump.
    """
    history_summary = {
        p: [{"value": e.value, "source": e.source} for e in events]
        for p, events in state.param_history.items()
    }
    manual_edits = [
        p for p, events in state.param_history.items()
        if events and events[-1].source == "user"
    ]
    # catalog slice: the open slots + any param already touched, with docs
    relevant = set(open_slots or []) | set(state.confirmed.keys())
    catalog = [
        {"name": e["name"], "label": e["label"], "doc": e["doc"],
         "valid_values": e["valid_values"]}
        for e in schema.param_catalog() if e["name"] in relevant
    ][:catalog_limit]

    # on-disk options for file-backed fields among the open slots, so the reasoner
    # offers only files that exist (rq_file is conditional on demand+network).
    data_options = {}
    for p in set(open_slots or []):
        opts = datacatalog.options_for(p, dict(state.confirmed))
        if opts:
            data_options[p] = opts

    # cheap metadata for any KNOWN data entity the user named (or that is already in
    # the config), so the reasoner can answer "what is X?" / "how do X and Y differ?"
    # with real numbers instead of guessing. Keyed "<kind>:<name>"; {} if none named.
    data_facts = dataprofile.facts_for_mentions(
        user_text, dict(state.confirmed), recent_messages or []
    )

    # churn hint: params the user has changed repeatedly (reuse the deterministic
    # detector), so the reasoner can ask 'final value or a sweep?' rather than guess.
    try:
        from . import changeawareness as _ca
        churn = [{"param": f.param, "values": f.values, "reasons": f.reasons}
                 for f in _ca.detect(state)]
    except Exception:
        churn = []

    return {
        "user_message": user_text,
        "recent_messages": recent_messages or [],
        "current_config": dict(state.confirmed),
        "param_history": history_summary,
        "manual_edits": manual_edits,
        "change_requests": [c.to_json() for c in state.change_requests],  # incl. applied + text
        "knowledge_gaps": [g.to_json() for g in state.knowledge_gaps],
        "churn": churn,
        "open_slots": list(open_slots or []),
        "data_options": data_options,
        "data_facts": data_facts,
        "manual_review": manual_review,
        "catalog": catalog,
        "knowledge": knowledge or "",  # grounded facts from the FleetPy code graph (if any)
    }


#: notes marker set when the reasoner call failed after retry (controller shows a
#: human message rather than a silent robotic build dump).
FAILED_NOTE = "__reasoner_failed__"


def run_reasoner(provider, context: Mapping[str, object], *, retries: int = 1) -> TurnPlan:
    """Call the provider's reasoner role and return a validated :class:`TurnPlan`.

    If the provider has no ``reason`` method (e.g. a bare mock), degrade silently to
    a safe ``build`` plan (extractor-only) — the copilot still works without a
    reasoner. If a real ``reason`` call ERRORS, retry once; if it still fails, return
    a build plan tagged with :data:`FAILED_NOTE` so the controller can tell the user
    it had trouble instead of dumping the template silently.
    """
    reason = getattr(provider, "reason", None)
    if not callable(reason):
        return TurnPlan.safe_build("no reasoner role on provider")
    last_exc = None
    for _ in range(retries + 1):
        try:
            return parse_plan(reason(context))
        except Exception as exc:  # transport/parse failure — retry, then surface
            last_exc = exc
    return TurnPlan.safe_build(f"{FAILED_NOTE}: {type(last_exc).__name__}: {last_exc}")
