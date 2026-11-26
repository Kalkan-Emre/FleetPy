"""Tests for the service adapter (service.py).

The service is a thin FastAPI shell over the session loop. These tests guard the
env-agnostic-core invariant (importing the core must never pull in FastAPI) and smoke
the app shell via TestClient — SKIPPED if fastapi/httpx are not installed, so the core
suite still runs under a bare env (mirrors the live-provider skip pattern).

The per-session routes (/sessions*) are covered in test_session_service.py.
"""
import pytest

from fleetpy_copilot.service import service
from fleetpy_copilot.llm.provider import MockProvider
from fleetpy_copilot.tests import _fixtures


@pytest.fixture
def good_config():
    return _fixtures.load_merged("constant_config_ir.csv", "example_ir_only.csv", 0)


# --- core stays importable without the web framework ---------------------------

def test_core_modules_do_not_import_service():
    import fleetpy_copilot.pipeline.generate as gen
    import fleetpy_copilot.pipeline.trace as tr
    import fleetpy_copilot.llm.provider as prov
    for mod in (gen, tr, prov):
        src = open(mod.__file__).read()
        assert "import fastapi" not in src
        assert "fleetpy_copilot.service" not in src
        assert "from .service" not in src


def test_importing_core_does_not_load_fastapi():
    # stronger than source grep: importing the core in a fresh subprocess must not
    # pull fastapi/uvicorn into sys.modules (the env-agnostic-core invariant).
    import subprocess
    import sys

    code = (
        "import sys;"
        "import fleetpy_copilot.pipeline.generate, fleetpy_copilot.pipeline.trace,"
        " fleetpy_copilot.llm.provider, fleetpy_copilot.llm.providers;"
        "assert 'fastapi' not in sys.modules;"
        "assert 'uvicorn' not in sys.modules;"
        "print('ok')"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "ok" in r.stdout


# --- FastAPI app shell (skip if fastapi/httpx unavailable) ---------------------

def _test_client(good_config):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    app = service.make_app(MockProvider([good_config]))
    return TestClient(app)


def test_route_health(good_config):
    client = _test_client(good_config)
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True
