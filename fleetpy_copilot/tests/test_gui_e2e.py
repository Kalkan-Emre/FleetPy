"""End-to-end GUI test (task 12.3) — the load-bearing honesty check.

Drives the real chat UI in a headless browser and asserts the dry-run/validation
badge the UI shows reflects the ACTUAL pipeline result (status flips to ready only
when the config truly validates). SKIPPED unless playwright + its chromium browser
are installed and the app can be served — mirrors the live-provider skip pattern so
the core suite stays deterministic and env-agnostic.

Run in a richer env with:
    pip install pytest-playwright && playwright install chromium
"""
import socket
import threading
import time

import pytest

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

from fleetpy_copilot.llm.provider import MockProvider  # noqa: E402
from fleetpy_copilot.service import service  # noqa: E402
from fleetpy_copilot.tests import _fixtures  # noqa: E402


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def live_server(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.setenv("COPILOT_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("COPILOT_STUDIES_DIR", str(tmp_path / "studies"))
    monkeypatch.setenv("COPILOT_DRYRUN", "0")
    good = _fixtures.load_merged("constant_config_ir.csv", "example_ir_only.csv", 0)
    partial = {k: v for k, v in good.items() if k != "sim_env"}
    app = service.make_app(MockProvider([partial, good]), trace_dir=str(tmp_path / "logs"))

    port = _free_port()
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", good
    server.should_exit = True
    t.join(timeout=5)


def test_e2e_dry_run_badge_reflects_pipeline(live_server):
    base, good = live_server
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
    except Exception as exc:  # browser not installed
        pytest.skip(f"playwright chromium unavailable: {exc}")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base)
        page.click("text=+ New study")
        page.fill("textarea", "immediate-response, 5 vehicles, 2h on the example network")
        page.click("text=Send")
        page.wait_for_selector("text=sim_env", timeout=5000)  # NeedsInput question
        page.fill("textarea", "use sim_env ImmediateDecisionsSimulation")
        page.click("text=Send")
        # status flips to Ready only because the real pipeline validated + dry-ran
        page.wait_for_selector("text=Ready", timeout=5000)
        page.click("text=Rules")
        assert page.is_visible("text=LOADS IN FLEETPY")
        # Run is enabled and completes
        page.click("text=Run experiment")
        page.wait_for_selector("text=Saved", timeout=5000)
        browser.close()
