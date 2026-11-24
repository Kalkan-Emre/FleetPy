"""gaps.py — knowledge-gap tracking, distinct from schema-mandatory slots.

A **knowledge gap** is an LLM-surfaced under-specified *design choice* — something
the user probably wants to decide for a sound experiment but which is NOT a
schema-mandatory parameter. It is advisory and non-blocking, in contrast to a
``Slot`` from ``NeedsInput`` (schema-mandatory, blocking). This module keeps the
two separate:

  - mandatory missing params stay ``Slot``s (blocking) — never recorded here;
  - knowledge gaps are tracked in ``state.knowledge_gaps`` (open/resolved);
  - a param is never surfaced through both channels in the same turn
    (:func:`filter_gaps_against_slots` enforces the de-dup).

The detection of *which* design choices are under-specified is the LLM's job
(surfaced by the provider / controller); this module is the bookkeeping: add,
resolve, and keep gaps disjoint from mandatory slots.
"""
from __future__ import annotations

from typing import Iterable, List, Set

from .state import SessionState, KnowledgeGap, GAP_OPEN, GAP_RESOLVED


def add_gap(state: SessionState, topic: str, question: str) -> KnowledgeGap:
    """Record a new open knowledge gap, unless an open gap for the same topic
    already exists (don't re-ask). Returns the gap (new or existing)."""
    for g in state.knowledge_gaps:
        if g.topic == topic and g.status == GAP_OPEN:
            return g
    gap = KnowledgeGap(topic=topic, question=question, turn=state.turn, status=GAP_OPEN)
    state.knowledge_gaps.append(gap)
    return gap


def open_gaps(state: SessionState) -> List[KnowledgeGap]:
    return [g for g in state.knowledge_gaps if g.status == GAP_OPEN]


def resolve_gap(state: SessionState, topic: str) -> bool:
    """Mark the open gap for ``topic`` resolved. Returns True if one was resolved."""
    resolved = False
    for g in state.knowledge_gaps:
        if g.topic == topic and g.status == GAP_OPEN:
            g.status = GAP_RESOLVED
            resolved = True
    return resolved


def resolve_satisfied_gaps(state: SessionState) -> List[str]:
    """Auto-resolve any open gap whose topic is now present in ``confirmed``
    (the user addressed the design choice). Returns the resolved topics."""
    done: List[str] = []
    for g in state.knowledge_gaps:
        if g.status == GAP_OPEN and g.topic in state.confirmed:
            g.status = GAP_RESOLVED
            done.append(g.topic)
    return done


def filter_gaps_against_slots(
    state: SessionState, slot_names: Iterable[str]
) -> List[KnowledgeGap]:
    """Return the open gaps to surface THIS turn, excluding any whose topic is a
    mandatory slot — a param is asked only once, as a (blocking) slot, never also
    as a (non-blocking) gap in the same turn."""
    blocking: Set[str] = set(slot_names)
    return [g for g in open_gaps(state) if g.topic not in blocking]
