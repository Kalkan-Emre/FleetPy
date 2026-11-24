"""store.py — SQLite persistence for sessions (stdlib ``sqlite3``, no new dep).

One database file holds every session via four tables:

  - ``sessions``       — one sidebar row per experiment design (id, title,
                         status, created/updated, summary).
  - ``messages``       — append-only chat transcript (audit/display only; NEVER
                         sent to the LLM, distinct from the fine-tuning JSONL).
  - ``session_state``  — the serialized :class:`SessionState` JSON blob per session.
  - ``mutations``      — the provenance ledger (param, old, new, source, turn, ts).

The schema is created idempotently. Sessions survive restart: reopening the store
on the same file and loading by id restores the full state + transcript. The store
holds no generation logic — it is pure persistence.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional

from .state import SessionState, MutationRecord, STATUS_DESIGNING

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    status      TEXT NOT NULL,
    summary     TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    turn        INTEGER NOT NULL,
    role        TEXT NOT NULL,          -- 'user' | 'assistant'
    content     TEXT NOT NULL,
    ts          REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS session_state (
    session_id  TEXT PRIMARY KEY REFERENCES sessions(id),
    state_json  TEXT NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mutations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    param       TEXT NOT NULL,
    old_json    TEXT,
    new_json    TEXT,
    source      TEXT NOT NULL,          -- 'agent' | 'user'
    turn        INTEGER NOT NULL,
    ts          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_mutations_session ON mutations(session_id, id);
"""


@dataclass
class SessionRow:
    """A sidebar row — enough to render the chat-history bar without loading state."""
    id: str
    title: str
    status: str
    summary: str
    created_at: float
    updated_at: float


@dataclass
class Message:
    session_id: str
    turn: int
    role: str
    content: str
    ts: float


class SessionStore:
    """Persistence for sessions. Open on a path (or ``:memory:`` for tests), then
    create / load / list / save. Idempotent schema; safe to re-open an existing DB.
    """

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        # check_same_thread=False so the single-user service can touch it from the
        # request thread; writes are short and serialized by SQLite's own lock.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    # ---- sessions --------------------------------------------------------------

    def create_session(self, session_id: str, title: str,
                        status: str = STATUS_DESIGNING, summary: str = "") -> SessionRow:
        now = time.time()
        with self._conn:
            self._conn.execute(
                "INSERT INTO sessions (id, title, status, summary, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (session_id, title, status, summary, now, now),
            )
            # start with an empty state blob so load-by-id always works
            empty = SessionState(session_id=session_id, status=status)
            self._conn.execute(
                "INSERT INTO session_state (session_id, state_json, updated_at) VALUES (?,?,?)",
                (session_id, json.dumps(empty.to_json()), now),
            )
        return SessionRow(session_id, title, status, summary, now, now)

    def list_sessions(self) -> List[SessionRow]:
        """Sidebar rows, most-recently-updated first."""
        cur = self._conn.execute(
            "SELECT id, title, status, summary, created_at, updated_at "
            "FROM sessions ORDER BY updated_at DESC"
        )
        return [SessionRow(r["id"], r["title"], r["status"], r["summary"],
                           r["created_at"], r["updated_at"]) for r in cur.fetchall()]

    def load_state(self, session_id: str) -> Optional[SessionState]:
        cur = self._conn.execute(
            "SELECT state_json FROM session_state WHERE session_id = ?", (session_id,)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return SessionState.from_json(json.loads(row["state_json"]))

    def save_state(self, state: SessionState, *, title: Optional[str] = None) -> None:
        """Upsert the serialized state and refresh the session's sidebar fields."""
        now = time.time()
        blob = json.dumps(state.to_json())
        with self._conn:
            self._conn.execute(
                "INSERT INTO session_state (session_id, state_json, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET state_json=excluded.state_json, "
                "updated_at=excluded.updated_at",
                (state.session_id, blob, now),
            )
            if title is not None:
                self._conn.execute(
                    "UPDATE sessions SET status=?, summary=?, updated_at=?, title=? WHERE id=?",
                    (state.status, state.summary, now, title, state.session_id),
                )
            else:
                self._conn.execute(
                    "UPDATE sessions SET status=?, summary=?, updated_at=? WHERE id=?",
                    (state.status, state.summary, now, state.session_id),
                )

    # ---- messages --------------------------------------------------------------

    def append_message(self, session_id: str, turn: int, role: str, content: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO messages (session_id, turn, role, content, ts) VALUES (?,?,?,?,?)",
                (session_id, turn, role, content, time.time()),
            )

    def load_messages(self, session_id: str) -> List[Message]:
        cur = self._conn.execute(
            "SELECT session_id, turn, role, content, ts FROM messages "
            "WHERE session_id = ? ORDER BY id",
            (session_id,),
        )
        return [Message(r["session_id"], r["turn"], r["role"], r["content"], r["ts"])
                for r in cur.fetchall()]

    # ---- mutations ledger ------------------------------------------------------

    def append_mutations(self, session_id: str, records: List[MutationRecord]) -> None:
        if not records:
            return
        with self._conn:
            self._conn.executemany(
                "INSERT INTO mutations (session_id, param, old_json, new_json, source, turn, ts) "
                "VALUES (?,?,?,?,?,?,?)",
                [(session_id, r.param, json.dumps(r.old), json.dumps(r.new),
                  r.source, r.turn, r.ts) for r in records],
            )

    def load_mutations(self, session_id: str) -> List[Dict[str, object]]:
        cur = self._conn.execute(
            "SELECT param, old_json, new_json, source, turn, ts FROM mutations "
            "WHERE session_id = ? ORDER BY id",
            (session_id,),
        )
        return [{"param": r["param"], "old": json.loads(r["old_json"]),
                 "new": json.loads(r["new_json"]), "source": r["source"],
                 "turn": r["turn"], "ts": r["ts"]} for r in cur.fetchall()]
