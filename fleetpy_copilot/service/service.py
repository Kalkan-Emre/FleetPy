"""service.py — the copilot as a runnable HTTP service.

The operator runs it (``python -m fleetpy_copilot``) and talks to the conversational
session loop (``/sessions*``) via the bundled GUI, watching a clean step trace on the
console while each turn's trace is persisted per session. The service is a **thin
adapter**: it holds no generation logic — it parses requests, builds a provider, and
delegates every turn to :class:`~fleetpy_copilot.service.sessions.SessionService`.

Dependency boundary: the FastAPI/uvicorn import is confined to this module. Importing
the copilot core (generate/trace/provider(s)/validate/dryrun) never imports FastAPI, so
the core stays env-agnostic; only running the service needs the dependency.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Optional

from fleetpy_copilot.llm.provider import Provider
from fleetpy_copilot.llm.providers import make_provider, make_server_provider
from fleetpy_copilot.llm._env import load_dotenv
from fleetpy_copilot.llm._http import ProviderHTTPError
from fleetpy_copilot.pipeline.trace import _color_enabled, _paint

DEFAULT_HOST = os.environ.get("COPILOT_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("COPILOT_PORT", "8750"))

_COLOR = _color_enabled(sys.stderr)


def _c(text: str, *styles: str) -> str:
    return _paint(text, styles, _COLOR)


# --- the FastAPI shell (dependency confined here) -----------------------------

def make_app(provider: Optional[Provider] = None, *, trace_dir: Optional[str] = None):
    """Build the FastAPI app. Imports FastAPI lazily so the core stays importable
    without it.

    ``provider`` is normally passed in by :func:`main` (which enforces a real
    provider). When omitted it falls back to ``make_provider()`` — used by tests,
    which pass an explicit (often mock) provider. The *running server* never calls
    this without a real provider.
    """
    from fastapi import Body, FastAPI, HTTPException
    from fastapi.responses import StreamingResponse
    from fastapi.staticfiles import StaticFiles

    prov = provider if provider is not None else make_provider()
    tdir = trace_dir if trace_dir is not None else os.environ.get("COPILOT_TRACE_DIR", "./logs")

    app = FastAPI(title="FleetPy Config Copilot", version="0.1.0")

    # Dev mode: COPILOT_DEV=1 exposes the Dev panel (internal agent state). Off by
    # default so a normal deployment never shows reasoner internals to end users.
    dev_enabled = os.environ.get("COPILOT_DEV", "0") not in ("", "0", "false", "False")

    @app.get("/health")
    def health() -> Dict[str, object]:
        return {"ok": True, "provider": type(prov).__name__, "dev": dev_enabled}

    @app.get("/dev/enabled")
    def dev_enabled_route() -> Dict[str, object]:
        return {"dev": dev_enabled}

    @app.get("/models")
    def models() -> Dict[str, object]:
        """The provider's model catalog (best-effort) + the currently active model,
        for the GUI's model picker. Empty ``models`` list -> the GUI shows a
        free-text model field instead. Never errors on an unreachable catalog."""
        desc = getattr(prov, "describe", lambda: {})()
        lister = getattr(prov, "list_models", None)
        catalog = []
        if callable(lister):
            try:
                catalog = lister()
            except Exception:
                catalog = []
        return {"current": desc.get("model", getattr(prov, "model", "?")),
                "models": catalog,
                "can_switch": callable(getattr(prov, "set_model", None))}

    @app.get("/schema/params")
    def schema_params() -> Dict[str, object]:
        """The full browsable catalog of all known FleetPy parameters (clean
        labels + explanations + defaults + valid values), for the GUI's
        'See configs' panel. Static and provider-independent."""
        from fleetpy_copilot.core import schema as _schema
        cat = _schema.param_catalog()
        return {"params": json.loads(json.dumps(cat, default=str)), "count": len(cat)}

    @app.get("/data-catalog")
    def data_catalog() -> Dict[str, object]:
        """File-backed field options discovered from FleetPy's data/ tree
        (networks, demands, vehicle types, zones, infra, and the conditional
        rq_file-by-(demand,network) map). Static, scanned once; for the GUI
        selectors and as ground truth for the reasoner."""
        from fleetpy_copilot.session import datacatalog
        return json.loads(json.dumps(datacatalog.catalog(), default=str))

    # --- session routes (the conversational outer loop) -----------------------
    from .sessions import SessionService

    db_path = os.environ.get("COPILOT_DB", os.path.join(tdir, "sessions.db"))
    studies_dir = os.environ.get("COPILOT_STUDIES_DIR",
                                 os.path.join(os.path.dirname(tdir.rstrip("/")) or ".", "studies"))
    svc = SessionService(prov, db_path=db_path, studies_dir=studies_dir,
                         do_dry_run=os.environ.get("COPILOT_DRYRUN", "1") != "0",
                         trace_dir=tdir)
    app.state.session_service = svc

    @app.post("/sessions")
    def create_session(body: Dict[str, object] = Body(default={})) -> Dict[str, object]:
        title = str(body.get("title") or "Untitled study")
        return svc.create(title=title)

    @app.get("/sessions")
    def list_sessions() -> Dict[str, object]:
        return {"sessions": svc.list()}

    @app.get("/sessions/{session_id}")
    def get_session(session_id: str) -> Dict[str, object]:
        view = svc.get(session_id)
        if view is None:
            raise HTTPException(status_code=404, detail="session not found")
        return view

    @app.get("/sessions/{session_id}/dev")
    def session_dev(session_id: str) -> Dict[str, object]:
        if not dev_enabled:
            raise HTTPException(status_code=404, detail="dev mode is off (set COPILOT_DEV=1)")
        view = svc.dev(session_id)
        if view is None:
            raise HTTPException(status_code=404, detail="session not found")
        return view

    @app.post("/sessions/{session_id}/turn")
    def session_turn(session_id: str, body: Dict[str, object] = Body(...)):
        text = body.get("message")
        if not isinstance(text, str) or not text.strip():
            raise HTTPException(status_code=422, detail="'message' is required")
        # optional per-turn model switch from the GUI picker
        model = body.get("model")
        if isinstance(model, str) and model.strip():
            setter = getattr(prov, "set_model", None)
            if callable(setter):
                setter(model.strip())
        stream = bool(body.get("stream", True))
        try:
            if not stream:
                try:
                    return svc.run_turn(session_id, text)
                except ProviderHTTPError as exc:
                    # the LLM proxy/endpoint rejected the call (bad model, auth, etc.)
                    raise HTTPException(status_code=502, detail=f"LLM provider error: {exc}")
            # SSE via Starlette's built-in StreamingResponse (no extra dependency):
            # a short "thinking" event, then the final result as event: result.
            def _events():
                yield "event: thinking\ndata: {}\n\n"
                try:
                    result = svc.run_turn(session_id, text)
                except KeyError:
                    yield 'event: error\ndata: {"detail": "session not found"}\n\n'
                    return
                except ProviderHTTPError as exc:
                    # a provider/transport failure (e.g. HTTP 400 INVALID_MODEL, 401)
                    # must surface as a clean error event the GUI renders, NOT crash
                    # the stream into an ASGI 500.
                    detail = json.dumps({"detail": f"LLM provider error: {exc}"})
                    yield "event: error\ndata: " + detail + "\n\n"
                    return
                yield "event: result\ndata: " + json.dumps(result) + "\n\n"
            return StreamingResponse(
                _events(), media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.patch("/sessions/{session_id}/config")
    def edit_config(session_id: str, body: Dict[str, object] = Body(...)) -> Dict[str, object]:
        changes = body.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise HTTPException(status_code=422, detail="'changes' object is required")
        # a manual edit can trigger a reasoner reaction unless the client opts out
        react = bool(body.get("react", True))
        try:
            view = svc.edit_config(session_id, changes)
            if react:
                try:
                    view["review"] = svc.review_manual_edit(session_id, changes)
                except ProviderHTTPError as exc:
                    view["review"] = {"outcome": "Answer",
                                      "assistant_message": f"(LLM provider error: {exc})"}
            return view
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/sessions/{session_id}/lock")
    def set_lock(session_id: str, body: Dict[str, object] = Body(...)) -> Dict[str, object]:
        param = body.get("param")
        if not isinstance(param, str):
            raise HTTPException(status_code=422, detail="'param' is required")
        try:
            return svc.set_lock(session_id, param, bool(body.get("locked", True)))
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/sessions/{session_id}/run")
    def run_experiment(session_id: str) -> Dict[str, object]:
        try:
            return svc.run_experiment(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    # --- static GUI (served last so API routes take precedence) ---------------
    static_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    if os.path.isdir(static_dir):
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app


def create_app():
    """App factory for uvicorn ``--reload`` (import string + ``factory=True``).

    Reload spawns a fresh worker process that imports this by string and calls it, so
    it must rebuild everything from the environment (no closed-over state): load
    ``.env`` and build the real provider exactly as :func:`main` does. In-memory state
    resets on each reload, but sessions live in SQLite so they survive. On a provider
    config error it raises (the reload worker logs it) rather than SystemExit."""
    env_path = os.environ.get("COPILOT_ENV_FILE", ".env")
    load_dotenv(env_path)
    provider = make_server_provider()
    return make_app(provider)


def main() -> None:
    """Entry point: ``python -m fleetpy_copilot`` / ``-m fleetpy_copilot.service``.

    Loads a ``.env`` file (if present) so the proxy/API key persists across runs,
    then builds a REAL provider via ``make_server_provider`` — the server refuses to
    start on the offline ``mock`` or without a key, failing with a clear message
    instead of launching a fake copilot.

    ``COPILOT_RELOAD=1`` runs uvicorn with auto-reload (watches the package and
    restarts on code edits). Reload requires an import-string app, so this path uses
    the :func:`create_app` factory; the plain path passes a prebuilt app instance.
    """
    import uvicorn

    env_path = os.environ.get("COPILOT_ENV_FILE", ".env")
    applied = load_dotenv(env_path)
    if applied:
        print(_c(f"● loaded {len(applied)} var(s) from {env_path}", "dim"), file=sys.stderr)

    try:
        provider = make_server_provider()
    except ValueError as exc:
        print(_c("✗ cannot start: ", "bold", "red") + _c(str(exc), "red"), file=sys.stderr)
        raise SystemExit(2)

    desc = getattr(provider, "describe", lambda: {})()
    label = f"{desc.get('provider', type(provider).__name__)}/{desc.get('model', '?')}"
    reload_on = os.environ.get("COPILOT_RELOAD", "0") not in ("", "0", "false", "False")
    print(
        _c("● copilot", "bold", "green")
        + _c(f" listening on http://{DEFAULT_HOST}:{DEFAULT_PORT}", "cyan")
        + _c(f"  provider={label}  endpoint={desc.get('endpoint', '?')}", "dim")
        + (_c("  [reload]", "yellow") if reload_on else ""),
        file=sys.stderr,
    )
    if reload_on:
        # watch the package dir so edits to any module (incl. the GUI html) restart
        pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        uvicorn.run(
            "fleetpy_copilot.service.service:create_app",
            factory=True, reload=True, reload_dirs=[pkg_dir],
            host=DEFAULT_HOST, port=DEFAULT_PORT, log_level="warning",
        )
    else:
        uvicorn.run(make_app(provider), host=DEFAULT_HOST, port=DEFAULT_PORT, log_level="warning")


if __name__ == "__main__":  # pragma: no cover
    main()
