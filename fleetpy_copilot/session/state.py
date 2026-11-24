"""state.py — the three-tier session state and the single mutation path.

State is three tiers, owned by the copilot layer (the provider stays stateless):

  1. **current param dict** (``confirmed``) — continuity; carried into
     ``generate_config(constant=…)`` so earlier answers are never lost.
  2. **turn/phase context** (``turn_context`` + one-line ``summary``) — the
     "same copilot" feel; a *derived* persona/summary, recomputed, never the
     authority.
  3. **per-param value history** (``param_history``) — every value each param has
     taken, with turn + source. A plain dict silently overwrites repeats; the
     history keeps the full trail (the substrate for change-awareness, revert,
     and lock).

On top of the three tiers the session also tracks two first-class lists:
``change_requests`` (user-asked changes with an ``applied`` flag) and
``knowledge_gaps`` (LLM-surfaced under-specified design choices, distinct from
schema-mandatory slots).

Every change to ``confirmed`` flows through the one :func:`apply_mutation`
function so provenance (agent vs user) and history are recorded on a single path —
there is no other way to write the config. Validation, dry-run, completeness and
``turn_context`` are *derived*, never persisted as truth.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Mapping, Optional, Tuple

Source = str  # "agent" | "user"

# Lifecycle of one experiment design.
STATUS_DESIGNING = "designing"
STATUS_READY = "ready"  # config valid + dry-run passing
STATUS_RUN = "run"      # the user clicked Run (v1: CSVs written + saved)

# Turn/phase context (tier 2) — derived from how full the config is.
TURN_EMPTY = "empty"
TURN_PARTIAL = "partial"
TURN_COMPLETE = "complete"


def _now() -> float:
    return time.time()


@dataclass
class ValueEvent:
    """One value a param took, with provenance. The atom of ``param_history``."""
    value: object
    turn: int
    source: Source  # "agent" | "user"
    ts: float = field(default_factory=_now)
    confirmed: bool = False  # was this value explicitly confirmed by the user?

    def to_json(self) -> Dict[str, object]:
        return {"value": self.value, "turn": self.turn, "source": self.source,
                "ts": self.ts, "confirmed": self.confirmed}

    @classmethod
    def from_json(cls, d: Mapping[str, object]) -> "ValueEvent":
        return cls(value=d["value"], turn=int(d["turn"]), source=str(d["source"]),
                   ts=float(d.get("ts", 0.0)), confirmed=bool(d.get("confirmed", False)))


@dataclass
class ChangeRequest:
    """A user-requested change, first-class so the controller (and the LLM, via the
    summary) can tell whether a requested change actually landed in ``confirmed``.

    ``params`` maps the requested param(s) to the requested value; ``applied`` is
    flipped to True by :func:`mark_satisfied_requests` once ``confirmed`` reflects
    the request.
    """
    params: Dict[str, object]
    turn: int
    text: str = ""              # the user's free-text ask, for display
    applied: bool = False
    ts: float = field(default_factory=_now)

    def to_json(self) -> Dict[str, object]:
        return {"params": dict(self.params), "turn": self.turn, "text": self.text,
                "applied": self.applied, "ts": self.ts}

    @classmethod
    def from_json(cls, d: Mapping[str, object]) -> "ChangeRequest":
        return cls(params=dict(d["params"]), turn=int(d["turn"]), text=str(d.get("text", "")),
                   applied=bool(d.get("applied", False)), ts=float(d.get("ts", 0.0)))


# knowledge-gap status
GAP_OPEN = "open"
GAP_RESOLVED = "resolved"


@dataclass
class KnowledgeGap:
    """An LLM-surfaced under-specified *design choice* — advisory, non-blocking,
    and DISTINCT from a schema-mandatory ``Slot``. Tracked so it is asked once,
    answered, and marked resolved.
    """
    topic: str                  # param name or a short design-choice key
    question: str               # what to ask the user
    turn: int
    status: str = GAP_OPEN      # "open" | "resolved"
    ts: float = field(default_factory=_now)

    def to_json(self) -> Dict[str, object]:
        return {"topic": self.topic, "question": self.question, "turn": self.turn,
                "status": self.status, "ts": self.ts}

    @classmethod
    def from_json(cls, d: Mapping[str, object]) -> "KnowledgeGap":
        return cls(topic=str(d["topic"]), question=str(d["question"]), turn=int(d["turn"]),
                   status=str(d.get("status", GAP_OPEN)), ts=float(d.get("ts", 0.0)))


@dataclass
class SessionState:
    """The full state of one experiment-design session (the copilot's memory).

    Tiers 1–3 are ``confirmed`` / (``turn_context`` + ``summary``) / ``param_history``.
    ``change_requests`` and ``knowledge_gaps`` are the two first-class lists.

    Round-trips losslessly through :meth:`to_json` / :meth:`from_json` for SQLite
    storage. Validation/dry-run/completeness and ``turn_context`` are DERIVED — they
    are convenience fields recomputed from ``confirmed``, never authoritative state.
    """
    session_id: str
    confirmed: Dict[str, object] = field(default_factory=dict)             # tier 1
    turn_context: str = TURN_EMPTY                                         # tier 2 (derived)
    summary: str = ""                                                      # tier 2 (derived)
    param_history: Dict[str, List[ValueEvent]] = field(default_factory=dict)  # tier 3
    change_requests: List[ChangeRequest] = field(default_factory=list)    # first-class
    knowledge_gaps: List[KnowledgeGap] = field(default_factory=list)      # first-class
    locked: List[str] = field(default_factory=list)                       # UI pin/lock
    turn: int = 0                                                          # turns taken
    status: str = STATUS_DESIGNING
    #: hidden dev trail — one entry per turn with the reasoner's plan (intent, notes,
    #: message, ask/defaults, run_extractor). For the Dev panel only; never shown to
    #: the end user. Append-only.
    reason_log: List[Dict[str, object]] = field(default_factory=list)

    # ---- derived helpers (never stored as truth) -------------------------------

    def is_locked(self, param: str) -> bool:
        return param in self.locked

    def latest_source(self, param: str) -> Optional[Source]:
        hist = self.param_history.get(param)
        return hist[-1].source if hist else None

    # ---- JSON (de)serialization -------------------------------------------------

    def to_json(self) -> Dict[str, object]:
        return {
            "session_id": self.session_id,
            "confirmed": dict(self.confirmed),
            "turn_context": self.turn_context,
            "summary": self.summary,
            "param_history": {
                p: [e.to_json() for e in events] for p, events in self.param_history.items()
            },
            "change_requests": [c.to_json() for c in self.change_requests],
            "knowledge_gaps": [g.to_json() for g in self.knowledge_gaps],
            "locked": list(self.locked),
            "turn": self.turn,
            "status": self.status,
            "reason_log": list(self.reason_log),
        }

    @classmethod
    def from_json(cls, d: Mapping[str, object]) -> "SessionState":
        return cls(
            session_id=str(d["session_id"]),
            confirmed=dict(d.get("confirmed", {})),
            turn_context=str(d.get("turn_context", TURN_EMPTY)),
            summary=str(d.get("summary", "")),
            param_history={
                p: [ValueEvent.from_json(e) for e in events]
                for p, events in dict(d.get("param_history", {})).items()
            },
            change_requests=[ChangeRequest.from_json(c) for c in d.get("change_requests", [])],
            knowledge_gaps=[KnowledgeGap.from_json(g) for g in d.get("knowledge_gaps", [])],
            locked=list(d.get("locked", [])),
            turn=int(d.get("turn", 0)),
            status=str(d.get("status", STATUS_DESIGNING)),
            reason_log=list(d.get("reason_log", [])),
        )


@dataclass
class MutationRecord:
    """One entry for the provenance ledger (persisted to the ``mutations`` table).

    Emitted by :func:`apply_mutation` for every param whose value actually changed.
    """
    param: str
    old: object
    new: object
    source: Source
    turn: int
    ts: float = field(default_factory=_now)

    def to_json(self) -> Dict[str, object]:
        return asdict(self)


_UNSET = object()


def apply_mutation(
    state: SessionState,
    changes: Mapping[str, object],
    source: Source,
    *,
    confirmed: bool = False,
    respect_locks: bool = True,
) -> List[MutationRecord]:
    """The ONE path that mutates ``confirmed``. No other code writes the config.

    For each entry in ``changes`` whose value differs from the current value (and
    whose param is not locked, when ``respect_locks``), this:
      1. appends a :class:`ValueEvent` to ``param_history`` tagged with ``source``,
      2. updates ``confirmed``,
      3. produces a :class:`MutationRecord` for the ledger.

    A value equal to the current one is a no-op (no spurious history/ledger entry).
    A locked param is skipped when ``respect_locks`` is True (so a later agent turn
    cannot silently clobber a user-pinned value). Returns the records for the
    params that actually changed, in the iteration order of ``changes``.

    ``source`` is "agent" (an LLM-proposed candidate merge) or "user" (a direct GUI
    edit / confirmed follow-up answer) — identical mechanism either way.
    """
    records: List[MutationRecord] = []
    for param, new_value in changes.items():
        if respect_locks and state.is_locked(param) and source in ("agent", "agent_default"):
            # a pinned param is immune to agent overwrites; a user edit can still change it
            continue
        old_value = state.confirmed.get(param, _UNSET)
        if old_value is not _UNSET and old_value == new_value:
            continue  # no real change — don't pollute history or the ledger
        event = ValueEvent(value=new_value, turn=state.turn, source=source, confirmed=confirmed)
        state.param_history.setdefault(param, []).append(event)
        state.confirmed[param] = new_value
        records.append(MutationRecord(
            param=param,
            old=(None if old_value is _UNSET else old_value),
            new=new_value,
            source=source,
            turn=state.turn,
        ))
    return records


def mark_satisfied_requests(state: SessionState) -> List[ChangeRequest]:
    """Flip ``applied`` on any pending change-request now reflected in ``confirmed``.

    A request is satisfied when every (param, value) pair it asked for is present in
    ``confirmed``. Returns the requests newly marked applied this call.
    """
    newly: List[ChangeRequest] = []
    for req in state.change_requests:
        if req.applied:
            continue
        if all(state.confirmed.get(p, _UNSET) == v for p, v in req.params.items()):
            req.applied = True
            newly.append(req)
    return newly


def derive_turn_context(state: SessionState, *, missing_mandatory: int = 0, ready: bool = False) -> str:
    """Recompute the tier-2 turn/phase context from how full the config is.

    Derived, never stored as truth: empty config -> ``empty``; complete + ready ->
    ``complete``; otherwise ``partial``.
    """
    if not state.confirmed:
        return TURN_EMPTY
    if ready and missing_mandatory == 0:
        return TURN_COMPLETE
    return TURN_PARTIAL
