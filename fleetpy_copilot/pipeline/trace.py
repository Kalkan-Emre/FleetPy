"""trace.py — the copilot's cross-cutting observability seam.

Loop code emits named step events through a one-method ``Tracer``; how those events
are rendered (indented console text, a JSON file, an API-response array) is decoupled
from where they are emitted. This mirrors the ``Provider`` seam in ``provider.py``: a
tiny protocol with a no-op default, so instrumentation is additive and the same event
stream feeds every renderer.

The key design property is **structural nesting**: an emit site names only its own
step; the tracer stamps the current ``span`` stack onto the event. Wrapping a loop in
one more ``span(...)`` adds one path element (and one console indent) with no change to
the inner emit sites — which is how the M2.3 outer conversation loop will plug in
without changing the inner loop or the user-facing trace style.

Nothing here imports the rest of the package; the provider must never import this
module (full prompt/reply reach the trace via data the loop already holds — see
``generate.py`` and ``GenerationCall`` in ``provider.py``).
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import IO, Dict, Iterator, List, Mapping, Optional, Protocol, runtime_checkable


@dataclass(frozen=True)
class Event:
    """One unit crossing the seam.

    ``payload`` is a JSON-serializable mapping (the structured step data) and is the
    single source for both the human line and the JSON object — there is no second
    model. ``span`` is the ordered nesting path at emit time; ``seq`` is assigned by
    the tracer and strictly increases within a request so order can be reconstructed
    independent of transport.
    """

    step: str
    span: tuple = ()
    seq: int = 0
    attempt: Optional[int] = None
    payload: Mapping[str, object] = field(default_factory=dict)
    message: str = ""

    def to_json(self) -> Dict[str, object]:
        """Render as a JSON-able dict (``default=str`` safety net applied at dump time)."""
        return {
            "seq": self.seq,
            "step": self.step,
            "span": list(self.span),
            "attempt": self.attempt,
            "message": self.message,
            "payload": dict(self.payload),
        }


@runtime_checkable
class Tracer(Protocol):
    """The observability seam. One method; emit sites name only their own step.

    The tracer assigns ``seq`` and stamps the current span path — callers pass only
    ``step``/``attempt``/``message``/``payload``. ``span`` is a context manager that
    pushes/pops a nesting name.
    """

    def emit(
        self,
        step: str,
        *,
        attempt: Optional[int] = None,
        message: str = "",
        **payload: object,
    ) -> None:
        ...

    def span(self, name: str): ...


class _BaseTracer:
    """Shared span-stack + seq bookkeeping; subclasses implement ``_handle(event)``."""

    def __init__(self) -> None:
        self._span: List[str] = []
        self._seq: int = 0

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        self._span.append(name)
        try:
            yield
        finally:
            # pop on normal exit AND on exception unwind, so the stack stays balanced
            self._span.pop()

    def emit(
        self,
        step: str,
        *,
        attempt: Optional[int] = None,
        message: str = "",
        **payload: object,
    ) -> None:
        event = Event(
            step=step,
            span=tuple(self._span),
            seq=self._seq,
            attempt=attempt,
            payload=payload,
            message=message,
        )
        self._seq += 1
        self._handle(event)

    def _handle(self, event: Event) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class _NullTracer(_BaseTracer):
    """No-op tracer: the default for ``generate_config`` so existing behavior is
    byte-for-byte unchanged. Emitting does nothing and costs nothing observable."""

    def emit(self, step, *, attempt=None, message="", **payload) -> None:
        return None

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        yield


#: Module singleton no-op tracer. Use this as the default everywhere.
NULL_TRACER: Tracer = _NullTracer()


class CollectingTracer(_BaseTracer):
    """Retains every ``Event`` in ``self.events`` — the substrate for test assertions
    and for serializing a request's trace into an API response body."""

    def __init__(self) -> None:
        super().__init__()
        self.events: List[Event] = []

    def _handle(self, event: Event) -> None:
        self.events.append(event)


class ConsoleTracer(_BaseTracer):
    """A colorful, tidy, one-line-per-event console renderer (indent = span depth),
    written to a stream (stderr by default, so stdout stays clean if piped).

    Layout per line:  ``<indent><guide> <glyph> STEP   message   dim key=val …``
    Full multi-line payload fields (prompts, replies, corrections) are printed as
    labeled, indented blocks under the step line.

    Color is ANSI, auto-disabled when the stream is not a TTY or when ``NO_COLOR`` /
    ``COPILOT_NO_COLOR`` is set, so piped output and the JSON sink stay clean."""

    #: payload keys rendered as full indented blocks rather than inline key=value
    _BLOCK_KEYS = ("system_prompt", "user_prompt", "raw_reply", "correction")

    #: per-step glyph + color. ``validate``/``dry_run``/``outcome`` are colored by
    #: their ok/type payload at render time, so only a default sits here.
    _STEP_STYLE = {
        "attempt": ("●", "bold"),
        "provider_request": ("→", "cyan"),
        "llm_call": ("←", "cyan"),
        "merge": ("⋈", "dim"),
        "validate": ("✓", "green"),
        "repair": ("↻", "yellow"),
        "needs_input": ("?", "yellow"),
        "dry_run": ("▶", "green"),
        "provider_error": ("✗", "red"),
        "outcome": ("■", "bold"),
        # two-agent session loop (M2.4)
        "reason": ("🧠", "magenta"),
        "defaults": ("⚙", "cyan"),
        "answer": ("💬", "green"),
        "classify": ("▸", "dim"),
    }

    _OUTCOME_COLOR = {
        "GeneratedConfig": "green",
        "NeedsInput": "yellow",
        "GenerationFailed": "red",
        "DryRunFailed": "red",
        "ProviderError": "red",
    }

    #: payload keys never shown inline (either rendered as blocks, used for coloring,
    #: or already summarized in the human message — avoids a redundant second dump)
    _SKIP_INLINE = (
        "system_prompt", "user_prompt", "raw_reply", "correction",  # block-rendered
        "type", "ok",                                               # drive color only
        "unknown_params", "invalid_module_values", "missing_mandatory",
        "type_errors", "value_errors",                              # in validate message
        "slots", "other_errors",                                   # in needs_input message
        "provider", "model", "endpoint",                           # in provider_request message
        "error",                                                   # in provider_error message
    )

    def __init__(self, stream: Optional[IO[str]] = None, *, color: Optional[bool] = None) -> None:
        super().__init__()
        self._stream = stream if stream is not None else sys.stderr
        self._color = _color_enabled(self._stream) if color is None else color

    def _c(self, text: str, *styles: str) -> str:
        return _paint(text, styles, self._color)

    def _handle(self, event: Event) -> None:
        depth = len(event.span)
        indent = "  " * max(depth - 1, 0)
        guide = self._c("│ ", "dim") if depth > 1 else ""
        prefix = indent + guide

        glyph, base_style = self._STEP_STYLE.get(event.step, ("·", ""))
        style = self._resolve_style(event, base_style)
        glyph = self._resolve_glyph(event, glyph)

        glyph_s = self._c(glyph, style)
        label = self._c(f"{event.step:<16}", style)
        head = f"{prefix}{glyph_s} {label} "

        if event.attempt is not None:
            head += self._c(f"a{event.attempt} ", "dim")
        if event.message:
            head += self._c(event.message, style if event.step == "outcome" else "")

        inline = {
            k: v for k, v in event.payload.items()
            if k not in self._SKIP_INLINE and v not in (None, [], {}, "")
        }
        if inline:
            kv = "  ".join(f"{k}={_short(v)}" for k, v in inline.items())
            head += "   " + self._c(kv, "dim")

        print(head, file=self._stream)

        block_indent = indent + (self._c("│ ", "dim") if depth > 1 else "  ")
        for key in self._BLOCK_KEYS:
            val = event.payload.get(key)
            if val:
                print(block_indent + self._c(f"  {key}", "dim", "underline") + self._c(":", "dim"),
                      file=self._stream)
                for line in str(val).splitlines():
                    print(block_indent + "    " + self._c(line, "dim"), file=self._stream)
        self._stream.flush()

    def _resolve_style(self, event: Event, base_style: str) -> str:
        """Color validate/dry_run/outcome by their result, not a fixed step color."""
        p = event.payload
        if event.step in ("validate", "dry_run"):
            return "green" if p.get("ok") else "red"
        if event.step == "outcome":
            return self._OUTCOME_COLOR.get(str(p.get("type")), "bold")
        return base_style

    def _resolve_glyph(self, event: Event, glyph: str) -> str:
        """Flip the glyph to ✗ when a result-bearing step failed."""
        if event.step in ("validate", "dry_run") and not event.payload.get("ok"):
            return "✗"
        return glyph


class JsonFileTracer(CollectingTracer):
    """Collects events and writes the request's full event array to one self-contained
    JSON file, ``<dir>/req-<request_id>.json``, when the request's outermost span exits.

    One file per request keeps each trace isolated and easy to inspect. This is a
    DIFFERENT artifact from the planned day-one data-collection JSONL (which logs
    NL→config *pairs*, not step traces)."""

    def __init__(self, directory: str, *, request_id: Optional[str] = None) -> None:
        super().__init__()
        self._dir = directory
        self._request_id = request_id or "trace"
        self._written = False

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        with super().span(name):
            yield
        # when the outermost span unwinds, the stack is empty -> flush the file once
        if not self._span and not self._written:
            self._flush()

    def _flush(self) -> None:
        self._written = True
        os.makedirs(self._dir, exist_ok=True)
        path = os.path.join(self._dir, f"req-{self._request_id}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump([e.to_json() for e in self.events], fh, default=str, indent=2)
        self.path = path


class CompositeTracer(_BaseTracer):
    """Fans one emit out to several tracers in a single pass. Owns the authoritative
    span stack + seq; children receive fully-formed events via ``_emit_event`` so every
    renderer sees the same span path and ordering. Span enter/exit is ALSO propagated to
    children so span-driven children (e.g. ``JsonFileTracer`` flushing on outermost exit)
    behave as if they tracked the stack themselves."""

    def __init__(self, tracers: List[Tracer]) -> None:
        super().__init__()
        self._tracers = list(tracers)

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        self._span.append(name)
        ctxs = [t.span(name) for t in self._tracers]
        for c in ctxs:
            c.__enter__()
        try:
            yield
        finally:
            self._span.pop()
            for c in reversed(ctxs):
                c.__exit__(None, None, None)

    def _handle(self, event: Event) -> None:
        for t in self._tracers:
            # children are _BaseTracer instances in practice; hand them the event directly
            handler = getattr(t, "_emit_event", None)
            if handler is not None:
                handler(event)
            else:  # pragma: no cover - defensive for exotic tracers
                t.emit(
                    event.step,
                    attempt=event.attempt,
                    message=event.message,
                    **dict(event.payload),
                )


def _emit_event(self: _BaseTracer, event: Event) -> None:
    """Accept a pre-formed event from a CompositeTracer (preserves span/seq)."""
    self._handle(event)


# give the collecting/console tracers a way to accept composite-formed events
_BaseTracer._emit_event = _emit_event  # type: ignore[attr-defined]


def _short(value: object, limit: int = 80) -> str:
    """Compact one-line rendering of an inline payload value for the console."""
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, default=str)
    else:
        text = str(value)
    text = text.replace("\n", " ")
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


# --- ANSI color (auto-disabled off-TTY / NO_COLOR) ----------------------------

_ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "underline": "\033[4m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "magenta": "\033[35m",
    "blue": "\033[34m",
}


def _color_enabled(stream: IO[str]) -> bool:
    """True when ANSI color should be emitted: the stream is a TTY and neither
    ``NO_COLOR`` nor ``COPILOT_NO_COLOR`` is set. ``COPILOT_FORCE_COLOR`` overrides."""
    if os.environ.get("COPILOT_FORCE_COLOR"):
        return True
    if os.environ.get("NO_COLOR") is not None or os.environ.get("COPILOT_NO_COLOR"):
        return False
    try:
        return bool(stream.isatty())
    except Exception:  # pragma: no cover - exotic streams
        return False


def _paint(text: str, styles, enabled: bool) -> str:
    if not enabled or not styles:
        return text
    codes = "".join(_ANSI[s] for s in styles if s in _ANSI)
    if not codes:
        return text
    return f"{codes}{text}{_ANSI['reset']}"
