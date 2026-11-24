"""service.py — the copilot as a runnable HTTP service.

The operator builds it, runs it (``python -m fleetpy_copilot``), sends a request, and
watches a clean step trace on the console while the same trace is returned in the
response and written to a per-request JSON file. The service is a **thin adapter**: it
holds no generation logic — it parses a request, builds a tracer + provider, calls the
unchanged ``generate_config``, and serializes the typed outcome.

Dependency boundary: the FastAPI/uvicorn import is confined to this module. Importing
the copilot core (generate/trace/provider(s)/validate/dryrun) never imports FastAPI, so
the core stays env-agnostic; only running the service needs the dependency.

``handle_generate`` and ``serialize_outcome`` are PURE STDLIB (dict in, dict out) so the
adapter is fully testable without a socket and without the web framework.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import time
import uuid
from typing import Dict, Mapping, Optional

from fleetpy_copilot.llm import _prompting
from fleetpy_copilot.pipeline.generate import (
    DryRunFailed,
    GeneratedConfig,
    GenerationFailed,
    NeedsInput,
    generate_config,
)
from fleetpy_copilot.llm.provider import Provider
from fleetpy_copilot.llm.providers import make_provider, make_server_provider
from fleetpy_copilot.llm._env import load_dotenv
from fleetpy_copilot.llm._http import ProviderHTTPError
from fleetpy_copilot.pipeline.trace import (
    CollectingTracer,
    CompositeTracer,
    ConsoleTracer,
    JsonFileTracer,
    _color_enabled,
    _paint,
)

DEFAULT_HOST = os.environ.get("COPILOT_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("COPILOT_PORT", "8750"))

_COLOR = _color_enabled(sys.stderr)


def _c(text: str, *styles: str) -> str:
    return _paint(text, styles, _COLOR)


# The request model is defined at module level (not inside make_app) so FastAPI
# resolves it as a body model reliably. Guarded so that importing this module's pure
# helpers (handle_generate / serialize_outcome) does not hard-require pydantic.
try:
    from pydantic import BaseModel, Field
    from typing import Any as _Any

    class GenerateRequest(BaseModel):
        prompt: str = Field(..., min_length=1)
        constant: Optional[Dict[str, _Any]] = None
        max_repairs: int = 0   # inner repair loop OFF by default; set >0 to re-enable
        do_dry_run: bool = True
except ImportError:  # pragma: no cover - pydantic ships with fastapi
    GenerateRequest = None  # type: ignore[assignment]


# --- serialization (pure stdlib) ----------------------------------------------

def serialize_outcome(outcome) -> Dict[str, object]:
    """Serialize a terminal outcome to a JSON-able dict.

    The four outcomes are dataclasses, so ``dataclasses.asdict`` recurses into the
    nested ``ValidationResult`` / ``DryRunResult`` / ``Slot`` automatically. We then
    inject a ``type`` discriminator (the class name) and the live ``validation.ok`` /
    ``validation.summary()`` (a property + method, which ``asdict`` omits).
    """
    d = dataclasses.asdict(outcome)
    d["type"] = type(outcome).__name__
    d["attempts"] = getattr(outcome, "attempts", None)
    validation = getattr(outcome, "validation", None)
    if validation is not None and isinstance(d.get("validation"), dict):
        d["validation"]["ok"] = validation.ok
        d["validation"]["summary"] = validation.summary()
    # json round-trip with a safety net for any non-standard config value
    return json.loads(json.dumps(d, default=str))


def _trace_to_json(tracer: CollectingTracer):
    return [e.to_json() for e in tracer.events]


# --- the thin adapter (pure stdlib, socket-free, framework-free) --------------

def handle_generate(
    request: Mapping[str, object],
    provider: Provider,
    *,
    trace_dir: Optional[str] = None,
) -> Dict[str, object]:
    """Run one generation request. ``request`` is a plain dict; returns a plain dict.

    This is the testable core of the service — no socket, no FastAPI. The FastAPI route
    is a shell that validates the body and calls this.
    """
    prompt = request.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("'prompt' is required and must be a non-empty string")
    constant = request.get("constant") or None
    max_repairs = int(request.get("max_repairs", 0))  # inner repair loop OFF by default
    do_dry_run = bool(request.get("do_dry_run", True))

    request_id = uuid.uuid4().hex[:8]
    collector = CollectingTracer()
    tracers = [ConsoleTracer(stream=sys.stderr), collector]
    if trace_dir is not None:
        tracers.append(JsonFileTracer(trace_dir, request_id=request_id))
    tracer = CompositeTracer(tracers)

    print("", file=sys.stderr)  # blank line separates requests
    print(
        _c(f"┌─ req {request_id}", "bold", "cyan") + _c(f"  · {prompt!r}", "dim"),
        file=sys.stderr,
    )
    started = time.monotonic()
    with tracer.span("request"):
        outcome = generate_config(
            prompt,
            provider,
            constant=constant,
            max_repairs=max_repairs,
            do_dry_run=do_dry_run,
            tracer=tracer,
        )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    _print_summary(request_id, outcome, provider, elapsed_ms)

    return {
        "request_id": request_id,
        "outcome": serialize_outcome(outcome),
        "trace": _trace_to_json(collector),
        "prompt_version": _prompting.PROMPT_VERSION,
    }


_OUTCOME_COLOR = {
    "GeneratedConfig": "green",
    "NeedsInput": "yellow",
    "GenerationFailed": "red",
    "DryRunFailed": "red",
    "ProviderError": "red",
}


def _print_summary(request_id: str, outcome, provider, elapsed_ms: int) -> None:
    """One compact per-request footer to the console: outcome, attempts, latency,
    provider/model, and (for NeedsInput) the slots still needed."""
    kind = type(outcome).__name__
    attempts = getattr(outcome, "attempts", "?")
    desc = getattr(provider, "describe", lambda: {})()
    prov = f"{desc.get('provider', type(provider).__name__)}/{desc.get('model', '?')}"
    ocolor = _OUTCOME_COLOR.get(kind, "bold")
    foot = (
        _c("└─ ", "dim")
        + _c(kind, "bold", ocolor)
        + _c(f"  · {attempts} attempt(s) · {elapsed_ms}ms · {prov}", "dim")
    )
    print(foot, file=sys.stderr)
    if kind == "NeedsInput":
        names = [s.name for s in getattr(outcome, "slots", [])]
        print(_c("     need: ", "dim") + _c(", ".join(names), "yellow"), file=sys.stderr)
    elif kind == "GenerationFailed":
        val = getattr(outcome, "validation", None)
        if val is not None:
            print(_c("     last error: ", "dim") + _c(val.summary(), "red"), file=sys.stderr)
    elif kind == "DryRunFailed":
        dr = getattr(outcome, "dry_run", None)
        if dr is not None:
            print(_c("     dry-run error: ", "dim") + _c(dr.error, "red"), file=sys.stderr)
    sys.stderr.flush()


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

    @app.post("/generate")
    def generate(req: GenerateRequest = Body(...)) -> Dict[str, object]:
        try:
            return handle_generate(req.model_dump(), prov, trace_dir=tdir)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    # --- session routes (the conversational outer loop) -----------------------
    # Lazy import so the core / plain /generate path never needs the session layer.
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
