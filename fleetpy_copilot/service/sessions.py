"""sessions.py — the session HTTP surface's pure core (socket-free, framework-free).

Mirrors ``service.py``'s design: all the logic lives in plain dict-in/dict-out
functions so it is testable without a socket or FastAPI; the routes in
``make_app`` are thin shells over these.

A :class:`SessionService` bundles a :class:`SessionStore` and a :class:`Controller`
and exposes the operations the routes need: create, list, get, run a turn, apply a
direct config edit, and the one-click run (v1: write CSVs + save, no sim launch).

The SSE streaming for ``/sessions/{id}/turn`` is done in ``service.py`` with
Starlette's built-in ``StreamingResponse`` (no extra dependency); this module
produces the turn result it streams.
"""
from __future__ import annotations

import os
import sys
import uuid
from typing import Dict, List, Mapping, Optional

from fleetpy_copilot.core.serialize import write_config_pair
from fleetpy_copilot.core.validate import validate
from fleetpy_copilot.llm.provider import Provider
from fleetpy_copilot.session.state import (
    SessionState, apply_mutation, mark_satisfied_requests,
    STATUS_READY, STATUS_RUN,
)
from fleetpy_copilot.session.store import SessionStore
from fleetpy_copilot.session.controller import Controller, TurnResult
from fleetpy_copilot.pipeline.trace import (
    CollectingTracer, CompositeTracer, ConsoleTracer, JsonFileTracer,
)


def _slot_json(slot) -> Dict[str, object]:
    return {"name": slot.name, "doc": slot.doc, "valid_values": list(slot.valid_values)}


def turn_result_json(r: TurnResult) -> Dict[str, object]:
    return {
        "outcome": r.outcome,
        "assistant_message": r.assistant_message,
        "config": r.config,
        "slots": [_slot_json(s) for s in r.slots],
        "other_errors": dict(r.other_errors),
        "error": r.error,
        "mutated": list(r.mutated),
        "clarifications": list(r.clarifications),
        "knowledge_gaps": list(r.knowledge_gaps),
        "ask_items": list(r.ask_items),
        "intent": r.intent,
        "defaults_applied": list(r.defaults_applied),
        "attempts": r.attempts,
        "status": r.status,
    }


def state_json(state: SessionState) -> Dict[str, object]:
    """The full session view for the GUI (config panel + lists), with a live
    validation summary (derived, not stored)."""
    v = validate(dict(state.confirmed))
    sources = {p: (events[-1].source if events else "")
               for p, events in state.param_history.items()}
    return {
        "session_id": state.session_id,
        "status": state.status,
        "summary": state.summary,
        "turn": state.turn,
        "config": dict(state.confirmed),
        "sources": sources,          # per-param last provenance (agent/user/agent_default)
        "locked": list(state.locked),
        "change_requests": [c.to_json() for c in state.change_requests],
        "knowledge_gaps": [g.to_json() for g in state.knowledge_gaps],
        "validation": {"ok": v.ok, "summary": v.summary()},
    }


class SessionService:
    """Stateful layer above the stateless inner engine. One per running service."""

    def __init__(self, provider: Provider, *, db_path: str, studies_dir: str,
                 do_dry_run: bool = True, trace_dir: Optional[str] = None):
        self.store = SessionStore(db_path)
        self.controller = Controller(provider, do_dry_run=do_dry_run)
        self.studies_dir = studies_dir
        self.trace_dir = trace_dir

    def _tracer(self, session_id: str, label: str):
        """A live per-turn tracer: colorful step trace to stderr (so the operator
        watches the two-agent flow in the terminal) + a collector + an optional
        per-turn JSON file. Mirrors ``handle_generate``'s tracer for ``/generate``."""
        tracers = [ConsoleTracer(stream=sys.stderr), CollectingTracer()]
        if self.trace_dir is not None:
            rid = f"{session_id[:8]}-{label}-{uuid.uuid4().hex[:4]}"
            tracers.append(JsonFileTracer(self.trace_dir, request_id=rid))
        return CompositeTracer(tracers)

    # ---- CRUD ------------------------------------------------------------------

    def create(self, title: str = "Untitled study") -> Dict[str, object]:
        sid = uuid.uuid4().hex[:12]
        self.store.create_session(sid, title=title)
        return {"session_id": sid, "title": title}

    def list(self) -> List[Dict[str, object]]:
        return [
            {"id": r.id, "title": r.title, "status": r.status,
             "summary": r.summary, "updated_at": r.updated_at}
            for r in self.store.list_sessions()
        ]

    def get(self, session_id: str) -> Optional[Dict[str, object]]:
        state = self.store.load_state(session_id)
        if state is None:
            return None
        view = state_json(state)
        view["messages"] = [
            {"turn": m.turn, "role": m.role, "content": m.content}
            for m in self.store.load_messages(session_id)
        ]
        return view

    def dev(self, session_id: str) -> Optional[Dict[str, object]]:
        """The internal agent state for the Dev panel: the reasoner trail (intent/
        notes/plan per turn), the full per-param provenance history, the mutation
        ledger, change requests + knowledge gaps with status, and derived
        turn-context/summary. Everything the two agents 'think', not just the config.
        """
        state = self.store.load_state(session_id)
        if state is None:
            return None
        history = {
            p: [{"value": e.value, "turn": e.turn, "source": e.source,
                 "confirmed": e.confirmed} for e in events]
            for p, events in state.param_history.items()
        }
        return {
            "session_id": state.session_id,
            "status": state.status,
            "turn": state.turn,
            "turn_context": state.turn_context,
            "summary": state.summary,
            "reason_log": list(state.reason_log),          # reasoner plan per turn
            "param_history": history,                       # full provenance trail
            "mutations": self.store.load_mutations(session_id),  # the ledger
            "change_requests": [c.to_json() for c in state.change_requests],
            "knowledge_gaps": [g.to_json() for g in state.knowledge_gaps],
            "locked": list(state.locked),
            "confirmed": dict(state.confirmed),
        }

    # ---- a conversational turn -------------------------------------------------

    def _recent_messages(self, session_id: str, limit: int = 8) -> List[Dict[str, str]]:
        """The last few transcript messages (role+content) for the reasoner context.
        A summary for the reasoner — NOT sent to the extractor / the model as chat."""
        msgs = self.store.load_messages(session_id)[-limit:]
        return [{"role": m.role, "content": m.content} for m in msgs]

    def run_turn(self, session_id: str, user_text: str) -> Dict[str, object]:
        state = self.store.load_state(session_id)
        if state is None:
            raise KeyError(session_id)
        self.store.append_message(session_id, state.turn + 1, "user", user_text)
        recent = self._recent_messages(session_id)
        tracer = self._tracer(session_id, "turn")
        print("", file=sys.stderr)
        print(f"── session {session_id[:8]} · turn {state.turn + 1} · {user_text!r}",
              file=sys.stderr, flush=True)
        with tracer.span("session_turn"):
            result = self.controller.run_turn(
                state, user_text, recent_messages=recent, tracer=tracer)
        # persist everything this turn produced
        self.store.append_message(session_id, state.turn, "assistant", result.assistant_message)
        # the turn's agent mutations go to the provenance ledger; the authoritative
        # full state blob is saved too (history lives there).
        self.store.append_mutations(session_id, self.controller.last_records)
        self.store.save_state(state)
        return turn_result_json(result)

    # ---- direct GUI edit (same mutation path) ----------------------------------

    def edit_config(self, session_id: str, changes: Mapping[str, object]) -> Dict[str, object]:
        state = self.store.load_state(session_id)
        if state is None:
            raise KeyError(session_id)
        records = apply_mutation(state, dict(changes), source="user")
        mark_satisfied_requests(state)
        self.store.append_mutations(session_id, records)
        # a user edit can invalidate a previously-ready design; re-derive status
        v = validate(dict(state.confirmed))
        if not v.ok and state.status == STATUS_READY:
            state.status = "designing"
        self.store.save_state(state)
        view = state_json(state)
        view["edited"] = [r.param for r in records]
        return view

    def review_manual_edit(self, session_id: str, changes: Mapping[str, object]) -> Dict[str, object]:
        """A manual GUI edit auto-triggers a reasoner-only ``manual_review`` turn so
        the copilot reacts ('you set X; now only Y is missing' / a conflict note) as a
        new assistant message. No extractor call. Returns the turn result; the caller
        has already applied+persisted the edit via :meth:`edit_config`."""
        state = self.store.load_state(session_id)
        if state is None:
            raise KeyError(session_id)
        changed = ", ".join(f"{k}={v}" for k, v in changes.items())
        synthetic = f"(manual edit: {changed})"
        recent = self._recent_messages(session_id)
        tracer = self._tracer(session_id, "review")
        print("", file=sys.stderr)
        print(f"── session {session_id[:8]} · manual edit · {changed}",
              file=sys.stderr, flush=True)
        with tracer.span("manual_review"):
            result = self.controller.run_turn(
                state, synthetic, recent_messages=recent, manual_review=True, tracer=tracer)
        self.store.append_message(session_id, state.turn, "assistant", result.assistant_message)
        self.store.append_mutations(session_id, self.controller.last_records)
        self.store.save_state(state)
        return turn_result_json(result)

    def set_lock(self, session_id: str, param: str, locked: bool) -> Dict[str, object]:
        state = self.store.load_state(session_id)
        if state is None:
            raise KeyError(session_id)
        if locked and param not in state.locked:
            state.locked.append(param)
        elif not locked and param in state.locked:
            state.locked.remove(param)
        self.store.save_state(state)
        return state_json(state)

    # ---- one-click run (v1: write CSVs + save; NO sim launch) -------------------

    def run_experiment(self, session_id: str) -> Dict[str, object]:
        """v1 Run: serialize the two config CSVs into ``studies/`` and mark the
        session ``run``. Gated on readiness. Does NOT launch a simulation — the
        full loop (launch run_scenarios + stream progress) is a documented future
        requirement.
        """
        state = self.store.load_state(session_id)
        if state is None:
            raise KeyError(session_id)
        v = validate(dict(state.confirmed))
        if not v.ok or state.status != STATUS_READY:
            raise ValueError(f"session not ready to run: {v.summary()}")
        out_dir = os.path.join(self.studies_dir, f"copilot_{session_id}", "scenarios")
        paths = write_config_pair(
            dict(state.confirmed),
            [dict(state.confirmed)],
            out_dir,
            tag=f"copilot_{session_id}",
        )
        state.status = STATUS_RUN
        self.store.save_state(state)
        return {"session_id": session_id, "status": STATUS_RUN, "written": paths,
                "note": "Config CSVs written and session saved. Simulation launch is a "
                        "future requirement (v1 writes configs only)."}

    def close(self) -> None:
        self.store.close()
