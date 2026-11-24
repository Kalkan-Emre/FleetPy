"""Tests for session/store.py — SQLite persistence (tasks group 4).

  - idempotent schema init (open twice, 4 tables present)
  - a turn writes message/state/mutation rows
  - restart survival: reload-by-id equals pre-restart state; transcript intact
  - sidebar listing: one row per session, title/status/updated/summary
"""
import os

from fleetpy_copilot.session.state import SessionState, apply_mutation, STATUS_READY
from fleetpy_copilot.session.store import SessionStore


def _tables(store):
    cur = store._conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    return {r["name"] for r in cur.fetchall()}


def test_schema_init_idempotent(tmp_path):
    db = str(tmp_path / "s.db")
    s1 = SessionStore(db)
    assert {"sessions", "messages", "session_state", "mutations"} <= _tables(s1)
    s1.close()
    # reopening an existing DB must not error and tables remain
    s2 = SessionStore(db)
    assert {"sessions", "messages", "session_state", "mutations"} <= _tables(s2)
    s2.close()


def test_turn_writes_message_state_mutation_rows(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    store.create_session("sess-1", title="My study")
    state = store.load_state("sess-1")
    assert state is not None and state.confirmed == {}

    state.turn = 1
    store.append_message("sess-1", 1, "user", "5 vehicles, 2h")
    recs = apply_mutation(state, {"fleet_size": 5, "end_time": 7200}, source="agent")
    store.append_mutations("sess-1", recs)
    store.save_state(state)

    assert len(store.load_messages("sess-1")) == 1
    muts = store.load_mutations("sess-1")
    assert {m["param"] for m in muts} == {"fleet_size", "end_time"}
    assert store.load_state("sess-1").confirmed == {"fleet_size": 5, "end_time": 7200}
    store.close()


def test_restart_survival(tmp_path):
    db = str(tmp_path / "s.db")
    store = SessionStore(db)
    store.create_session("sess-1", title="My study")
    state = store.load_state("sess-1")
    state.turn = 1
    store.append_message("sess-1", 1, "user", "5 vehicles")
    store.append_message("sess-1", 1, "assistant", "set fleet_size=5")
    store.append_mutations("sess-1", apply_mutation(state, {"fleet_size": 5}, source="agent"))
    store.append_mutations("sess-1", apply_mutation(state, {"demand_scale": 1.0}, source="agent"))
    state.turn = 2
    store.append_mutations("sess-1", apply_mutation(state, {"fleet_size": 10}, source="user"))
    state.summary = "fleet 10"
    state.status = STATUS_READY
    store.save_state(state)
    before = state.to_json()
    store.close()  # simulate shutdown

    # reopen on the same file — a fresh process would do exactly this
    store2 = SessionStore(db)
    reloaded = store2.load_state("sess-1")
    assert reloaded.to_json() == before
    assert [e.value for e in reloaded.param_history["fleet_size"]] == [5, 10]
    assert reloaded.status == STATUS_READY
    msgs = store2.load_messages("sess-1")
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert len(store2.load_mutations("sess-1")) == 3
    store2.close()


def test_sidebar_listing(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    store.create_session("a", title="Study A")
    store.create_session("b", title="Study B")
    st_b = store.load_state("b")
    st_b.summary = "pooling, fleet 10"
    st_b.status = STATUS_READY
    store.save_state(st_b)

    rows = store.list_sessions()
    assert {r.id for r in rows} == {"a", "b"}
    by_id = {r.id: r for r in rows}
    assert by_id["b"].title == "Study B" and by_id["b"].status == STATUS_READY
    assert by_id["b"].summary == "pooling, fleet 10"
    # most-recently-updated first: b was saved after a
    assert rows[0].id == "b"
    store.close()


def test_create_session_makes_parent_dir(tmp_path):
    nested = str(tmp_path / "logs" / "sub" / "s.db")
    store = SessionStore(nested)  # should create logs/sub/
    assert os.path.isfile(nested)
    store.create_session("x", title="X")
    assert store.load_state("x") is not None
    store.close()
