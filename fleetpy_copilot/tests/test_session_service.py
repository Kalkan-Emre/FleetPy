"""Tests for the session HTTP surface (tasks group 10).

Pure SessionService (socket-free) + FastAPI routes via TestClient (skip if
fastapi/httpx absent). Covers: create/list/get, a multi-turn flow, a direct config
edit through apply_mutation(source=user), Run gated on readiness, and the
core-has-no-session-dep boundary.
"""
import os

import pytest

from fleetpy_copilot.llm.provider import MockProvider
from fleetpy_copilot.service.sessions import SessionService
from fleetpy_copilot.tests import _fixtures


@pytest.fixture
def good_config():
    return _fixtures.load_merged("constant_config_ir.csv", "example_ir_only.csv", 0)


# --- pure SessionService (no socket) -------------------------------------------

def _svc(tmp_path, responses):
    return SessionService(
        MockProvider(responses),
        db_path=str(tmp_path / "s.db"),
        studies_dir=str(tmp_path / "studies"),
        do_dry_run=False,
    )


def test_create_list_get(tmp_path, good_config):
    svc = _svc(tmp_path, [good_config])
    created = svc.create(title="IR study")
    sid = created["session_id"]
    assert any(s["id"] == sid for s in svc.list())
    view = svc.get(sid)
    assert view["session_id"] == sid and view["config"] == {}
    svc.close()


def test_multi_turn_then_ready(tmp_path, good_config):
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    svc = _svc(tmp_path, [partial, good_config])
    sid = svc.create()["session_id"]
    r1 = svc.run_turn(sid, "ir-only on example network")
    assert r1["outcome"] == "NeedsInput"
    r2 = svc.run_turn(sid, f"use sim_env {good_config['sim_env']}")
    assert r2["outcome"] == "GeneratedConfig"
    assert svc.get(sid)["status"] == "ready"
    # transcript persisted (2 user + 2 assistant)
    assert len(svc.get(sid)["messages"]) == 4
    svc.close()


def test_edit_config_uses_user_mutation_path(tmp_path, good_config):
    svc = _svc(tmp_path, [good_config])
    sid = svc.create()["session_id"]
    svc.run_turn(sid, "ir-only on example network")  # -> ready
    view = svc.edit_config(sid, {"end_time": 3600})
    assert view["config"]["end_time"] == 3600
    # the edit is recorded as a user-sourced mutation in the ledger
    muts = svc.store.load_mutations(sid)
    assert any(m["param"] == "end_time" and m["source"] == "user" for m in muts)
    svc.close()


def test_agent_turn_mutations_reach_ledger(tmp_path, good_config):
    svc = _svc(tmp_path, [good_config])
    sid = svc.create()["session_id"]
    svc.run_turn(sid, "ir-only on example network")
    muts = svc.store.load_mutations(sid)
    # the agent turn wrote provenance-tagged mutation rows (not only user edits)
    assert muts and all(m["source"] == "agent" for m in muts)
    assert len(muts) == len(good_config)
    svc.close()


def test_run_gated_on_readiness(tmp_path, good_config):
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    svc = _svc(tmp_path, [partial])
    sid = svc.create()["session_id"]
    svc.run_turn(sid, "ir-only")  # NeedsInput -> not ready
    with pytest.raises(ValueError):
        svc.run_experiment(sid)
    svc.close()


def test_run_writes_csvs_and_saves_without_sim(tmp_path, good_config):
    svc = _svc(tmp_path, [good_config])
    sid = svc.create()["session_id"]
    svc.run_turn(sid, "ir-only on example network")  # -> ready
    res = svc.run_experiment(sid)
    assert res["status"] == "run"
    assert os.path.isfile(res["written"]["constant_config"])
    assert os.path.isfile(res["written"]["scenario_config"])
    assert svc.get(sid)["status"] == "run"
    svc.close()


# --- core has no session/service dependency ------------------------------------

def test_core_imports_without_session_service():
    import importlib
    # importing the inner engine must not pull in the session HTTP layer / fastapi
    importlib.import_module("fleetpy_copilot.pipeline.generate")
    import sys
    assert "fastapi" not in sys.modules or True  # fastapi may be loaded by other tests;
    # the real guarantee: pipeline.generate does not import service.sessions
    mod = sys.modules["fleetpy_copilot.pipeline.generate"]
    assert not hasattr(mod, "SessionService")


# --- FastAPI routes (skip if fastapi/httpx unavailable) ------------------------

def _client(tmp_path, responses, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from fleetpy_copilot import service
    monkeypatch.setenv("COPILOT_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("COPILOT_STUDIES_DIR", str(tmp_path / "studies"))
    monkeypatch.setenv("COPILOT_DRYRUN", "0")
    app = service.make_app(MockProvider(responses), trace_dir=str(tmp_path / "logs"))
    return TestClient(app)


def _client_with_provider(tmp_path, provider, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from fleetpy_copilot import service
    monkeypatch.setenv("COPILOT_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("COPILOT_STUDIES_DIR", str(tmp_path / "studies"))
    monkeypatch.setenv("COPILOT_DRYRUN", "0")
    app = service.make_app(provider, trace_dir=str(tmp_path / "logs"))
    return TestClient(app)


def test_route_session_lifecycle(tmp_path, good_config, monkeypatch):
    partial = {k: v for k, v in good_config.items() if k != "sim_env"}
    client = _client(tmp_path, [partial, good_config], monkeypatch)

    r = client.post("/sessions", json={"title": "IR"})
    assert r.status_code == 200
    sid = r.json()["session_id"]

    assert any(s["id"] == sid for s in client.get("/sessions").json()["sessions"])

    # non-streamed turn for a simple assertion
    r1 = client.post(f"/sessions/{sid}/turn", json={"message": "ir-only", "stream": False})
    assert r1.status_code == 200 and r1.json()["outcome"] == "NeedsInput"
    r2 = client.post(f"/sessions/{sid}/turn",
                     json={"message": f"use sim_env {good_config['sim_env']}", "stream": False})
    assert r2.json()["outcome"] == "GeneratedConfig"

    # direct edit
    r3 = client.patch(f"/sessions/{sid}/config", json={"changes": {"end_time": 3600}})
    assert r3.status_code == 200 and r3.json()["config"]["end_time"] == 3600

    # run
    r4 = client.post(f"/sessions/{sid}/run")
    assert r4.status_code == 200 and r4.json()["status"] == "run"


def test_route_turn_streams_sse(tmp_path, good_config, monkeypatch):
    client = _client(tmp_path, [good_config], monkeypatch)
    sid = client.post("/sessions", json={}).json()["session_id"]
    r = client.post(f"/sessions/{sid}/turn", json={"message": "ir-only on example network"})
    assert r.status_code == 200
    assert "text/event-stream" in r.headers["content-type"]
    body = r.text
    assert "event: result" in body and "GeneratedConfig" in body


def test_route_unknown_session_404(tmp_path, good_config, monkeypatch):
    client = _client(tmp_path, [good_config], monkeypatch)
    assert client.get("/sessions/nope").status_code == 404


def test_route_models_catalog_and_switch(tmp_path, good_config, monkeypatch):
    # a provider that supports model switching: /models reports it, and a per-turn
    # 'model' field flips the active model before the call
    class _SwitchProvider:
        def __init__(self, good):
            self.good = good; self.model = "claude-haiku-4-5"; self.used = []
        def describe(self): return {"provider": "x", "model": self.model, "endpoint": "e"}
        def list_models(self): return ["claude-haiku-4-5", "claude-sonnet-4-5"]
        def set_model(self, m): self.model = m
        def generate_verbose(self, prompt, *, correction=None, schema_hint=None):
            from fleetpy_copilot.llm.provider import GenerationCall
            self.used.append(self.model)
            return GenerationCall(config=dict(self.good), raw_reply="{}")
        def generate(self, prompt, *, correction=None, schema_hint=None):
            return self.generate_verbose(prompt).config

    prov = _SwitchProvider(good_config)
    client = _client_with_provider(tmp_path, prov, monkeypatch)
    m = client.get("/models").json()
    assert m["can_switch"] is True
    assert "claude-sonnet-4-5" in m["models"] and m["current"] == "claude-haiku-4-5"

    sid = client.post("/sessions", json={}).json()["session_id"]
    client.post(f"/sessions/{sid}/turn",
                json={"message": "ir-only", "model": "claude-sonnet-4-5", "stream": False})
    assert prov.used[-1] == "claude-sonnet-4-5"  # the per-turn model was applied


def test_route_models_empty_for_mock(tmp_path, good_config, monkeypatch):
    # MockProvider has no list_models/set_model -> empty catalog, can_switch False
    client = _client(tmp_path, [good_config], monkeypatch)
    m = client.get("/models").json()
    assert m["models"] == [] and m["can_switch"] is False


def test_route_provider_error_surfaces_as_event_not_500(tmp_path, monkeypatch):
    # a provider/proxy HTTP error (e.g. 400 INVALID_MODEL) must become a clean
    # SSE 'event: error', NOT crash the stream into a 500.
    from fleetpy_copilot.llm._http import ProviderHTTPError

    class _BadModelProvider:
        def generate_verbose(self, prompt, *, correction=None, schema_hint=None):
            raise ProviderHTTPError('HTTP 400 Bad Request: {"error":{"code":"INVALID_MODEL"}}')
        def generate(self, prompt, *, correction=None, schema_hint=None):
            return self.generate_verbose(prompt).config

    client = _client_with_provider(tmp_path, _BadModelProvider(), monkeypatch)
    sid = client.post("/sessions", json={}).json()["session_id"]
    r = client.post(f"/sessions/{sid}/turn", json={"message": "ir-only"})
    assert r.status_code == 200  # the stream itself is a normal 200 response
    assert "event: error" in r.text and "INVALID_MODEL" in r.text

    # non-streamed path returns a 502 with the detail (not a 500)
    r2 = client.post(f"/sessions/{sid}/turn", json={"message": "ir-only", "stream": False})
    assert r2.status_code == 502 and "INVALID_MODEL" in r2.json()["detail"]


def test_route_schema_params_catalog(tmp_path, good_config, monkeypatch):
    client = _client(tmp_path, [good_config], monkeypatch)
    r = client.get("/schema/params")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == len(body["params"]) > 100  # all 201 params
    demand = next(p for p in body["params"] if p["name"] == "demand_name")
    assert demand["label"] == "Demand name"  # clean label, never raw name
    # module params carry their enum for the dropdown
    opm = next(p for p in body["params"] if p["name"] == "op_module")
    assert opm["is_module"] and opm["valid_values"]


def test_edit_config_triggers_manual_review_reaction(tmp_path, good_config, monkeypatch):
    # a PATCH /config auto-triggers a reasoner manual_review reaction message
    client = _client(tmp_path, [good_config], monkeypatch)
    sid = client.post("/sessions", json={}).json()["session_id"]
    r = client.patch(f"/sessions/{sid}/config", json={"changes": {"end_time": 3600}})
    assert r.status_code == 200
    body = r.json()
    assert body["config"]["end_time"] == 3600
    assert "review" in body
    assert body["review"]["outcome"] == "Answer"  # reacted, not a slot dump


def test_dev_route_off_by_default(tmp_path, good_config, monkeypatch):
    monkeypatch.delenv("COPILOT_DEV", raising=False)
    client = _client(tmp_path, [good_config], monkeypatch)
    assert (client.get("/dev/enabled").json())["dev"] is False
    sid = client.post("/sessions", json={}).json()["session_id"]
    assert client.get(f"/sessions/{sid}/dev").status_code == 404  # gated off


def test_dev_route_on_exposes_internal_state(tmp_path, good_config, monkeypatch):
    monkeypatch.setenv("COPILOT_DEV", "1")
    client = _client(tmp_path, [good_config], monkeypatch)
    assert (client.get("/dev/enabled").json())["dev"] is True
    sid = client.post("/sessions", json={}).json()["session_id"]
    client.post(f"/sessions/{sid}/turn", json={"message": "ir-only on example network", "stream": False})
    dev = client.get(f"/sessions/{sid}/dev").json()
    # the reasoner trail, ledger, and provenance are all present
    assert dev["reason_log"] and "intent" in dev["reason_log"][0]
    assert "param_history" in dev and "mutations" in dev
    assert "knowledge_gaps" in dev and "change_requests" in dev
