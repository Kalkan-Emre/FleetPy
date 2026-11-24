"""changeawareness.py — deterministic churn/revert detection over param history.

When a user keeps changing the same parameter, silently taking the latest value is
often wrong — they may be describing a comparison sweep, or second-guessing a
confirmed choice. This module is **pure detection over** ``param_history``: no LLM,
no side effects. It reports *which* params are churning and *why* so the controller
can raise a clarifying follow-up ("fleet set to 5, 10, now 8 — final, or a sweep?")
instead of a silent overwrite. The asking is prompting; the detection is this code.

A param is flagged when any of:
  - it changed at least twice (``>= 2`` distinct consecutive values), or
  - it changed after having been **confirmed**, or
  - it **reverted** to a value it previously held (a comparison-sweep candidate).

The functions NEVER mutate state — they only read history and return verdicts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .state import SessionState, ValueEvent

# why a param was flagged
REASON_MULTI_CHANGE = "multi_change"       # >= 2 changes
REASON_CHANGE_AFTER_CONFIRM = "change_after_confirm"
REASON_REVERT = "revert"                   # returned to an earlier value (sweep candidate)


@dataclass
class ChurnFlag:
    """A flagged param: the ordered values it took and why it was flagged."""
    param: str
    values: List[object]
    reasons: List[str] = field(default_factory=list)
    sweep_candidate: bool = False  # a revert suggests a possible comparison sweep

    @property
    def changes(self) -> int:
        return max(0, len(self.values) - 1)


def _distinct_consecutive(events: List[ValueEvent]) -> List[object]:
    """The sequence of values with consecutive duplicates collapsed — the real
    changes (apply_mutation already drops no-ops, but be robust to seeded history)."""
    out: List[object] = []
    for e in events:
        if not out or out[-1] != e.value:
            out.append(e.value)
    return out


def detect_param(events: List[ValueEvent]) -> Optional[ChurnFlag]:
    """Return a :class:`ChurnFlag` for one param's history, or ``None`` if not
    churning. Deterministic and side-effect-free."""
    values = _distinct_consecutive(events)
    reasons: List[str] = []
    sweep = False

    if len(values) >= 2:
        reasons.append(REASON_MULTI_CHANGE)

    # change after a confirmed value: any confirmed event followed by a later
    # event with a different value
    for i, e in enumerate(events):
        if e.confirmed and any(later.value != e.value for later in events[i + 1:]):
            reasons.append(REASON_CHANGE_AFTER_CONFIRM)
            break

    # revert: a value equal to one it held strictly earlier (not the immediately
    # preceding one — that would be a no-op already collapsed)
    seen: set = set()
    for v in values:
        key = _hashable(v)
        if key in seen:
            reasons.append(REASON_REVERT)
            sweep = True
            break
        seen.add(key)

    if not reasons:
        return None
    # de-dup reasons, preserve order; param is filled in by detect()
    ordered = list(dict.fromkeys(reasons))
    return ChurnFlag(param="", values=values, reasons=ordered, sweep_candidate=sweep)


def _hashable(v: object):
    """A stable key for revert comparison, tolerant of unhashable config values
    (dicts/lists arrive for some FleetPy params)."""
    try:
        hash(v)
        return v
    except TypeError:
        import json
        return json.dumps(v, sort_keys=True, default=str)


def detect(state: SessionState) -> List[ChurnFlag]:
    """Scan every param's history and return the churn flags, most-changed first.

    Pure: does not touch ``state``.
    """
    flags: List[ChurnFlag] = []
    for param, events in state.param_history.items():
        flag = detect_param(events)
        if flag is not None:
            flag.param = param
            flags.append(flag)
    flags.sort(key=lambda f: f.changes, reverse=True)
    return flags


def clarification_text(flag: ChurnFlag) -> str:
    """A human follow-up question for a flagged param (the asking is prompting)."""
    vals = ", ".join(str(v) for v in flag.values)
    if flag.sweep_candidate:
        return (f"{flag.param} has cycled through {vals} — is this a single final "
                f"value, or a comparison sweep over those?")
    return (f"{flag.param} was set to {vals} — should I take the latest ({flag.values[-1]}) "
            f"as final, or are you comparing values?")
