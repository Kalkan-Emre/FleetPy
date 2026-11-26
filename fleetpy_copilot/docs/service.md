# Running the Copilot as a Service

The copilot runs as an HTTP service: build it, run it, send a request, and watch a clean
step-by-step trace. The service has two surfaces:

- **`POST /generate`** — the original **stateless** adapter over one `generate_config` inner-loop
  call (one request = one shot). Documented first, below.
- **`/sessions*`** — the **stateful** two-agent conversation surface (M2.3 outer loop + M2.6
  reasoner), backing the chat GUI. One session = one experiment design, persisted in SQLite. See
  [Session surface](#session-surface-two-agent-conversation).

Both add no generation logic of their own — they are observability + an HTTP surface over the same
pipeline. The same trace you watch on the console is returned in the response and written to a
per-request/per-turn JSON file.

This experience is designed to stay identical as the copilot grows. The M2.3 outer conversation loop
added an outer `turn` span (one more indent level); the M2.6 two-agent loop added a `reason` span
before it — the build command, the run command, and the trace style are otherwise unchanged.

## Build

The copilot core is stdlib + FleetPy `src` only. The service tier needs FastAPI + uvicorn,
declared in the copilot's single requirements file:

```bash
pip install -r fleetpy_copilot/requirements.txt
```

(`fleetpy_copilot/requirements.txt` is the copilot's one dependency source of truth: pytest,
hypothesis, fastapi, uvicorn, httpx. The repo-root `requirements.txt` / `environment.yml` are not
touched — the core stays importable without any of these.)

## Run

```bash
python -m fleetpy_copilot                       # default: offline MockProvider
COPILOT_PROVIDER=hai python -m fleetpy_copilot  # live local hai proxy
```

On start it prints a readiness line to stderr:

```
[copilot] listening on 127.0.0.1:8750 (provider=MockProvider)
```

## Send a request

`POST /generate` with a JSON body. Only `prompt` is required.

```bash
curl -s localhost:8750/generate -H 'content-type: application/json' \
  -d '{"prompt":"ride-pooling on example_network for 2 hours"}'
```

Request fields (defaults mirror `generate_config`):

| field         | type   | default | meaning                                              |
|---------------|--------|---------|------------------------------------------------------|
| `prompt`      | string | —       | required natural-language request                    |
| `constant`    | object | `{}`    | confirmed `{param: value}` carried across turns       |
| `max_repairs` | int    | `0`     | inner repair budget; **0 = off** (one attempt). The two-agent outer loop owns iteration; set >0 to re-enable the bounded inner repair |
| `do_dry_run`  | bool   | `true`  | run the FleetPy dry-run gold gate on a clean config   |

`GET /health` returns `{"ok": true, "provider": "<ProviderName>"}`.

## Response

```json
{
  "request_id": "3324fc86",
  "outcome": {
    "type": "GeneratedConfig",        // or NeedsInput / GenerationFailed / DryRunFailed
    "attempts": 1,
    "config": { "...": "..." },
    "validation": { "ok": true, "summary": "valid", "missing_mandatory": [] },
    "dry_run": { "ok": true, "error": "" }
  },
  "trace": [ { "seq": 0, "step": "attempt", "span": ["request","generate"], "...": "..." } ],
  "prompt_version": "v2"
}
```

The `outcome.type` discriminator tells the client which branch it got:

- `GeneratedConfig` — a validated, dry-run-verified config (done).
- `NeedsInput` — under-specified; `slots` lists what to ask the user for ("ask, don't infer").
  A conversational client merges the user's answers into `constant` and re-submits the same shape.
- `GenerationFailed` — the model could not produce valid output within the repair budget.
- `DryRunFailed` — validated clean but FleetPy could not load it.

## Watching the trace

Every request streams a colorful, tidy, indented step trace to the service console (stderr),
nested `request > generate`, framed by a `┌─ req` header and a `└─` summary footer. Steps are
color-coded (cyan for provider I/O, green/red for validate & dry-run by result, yellow for
needs-input, bold for outcome) each with a glyph:

```
● copilot listening on http://127.0.0.1:8750  provider=MockProvider

┌─ req 160cf078  · 'ride-pooling on example_network for 2 hours'
  │ ● attempt           a1 attempt 1 of 2
  │ → provider_request  a1 calling mock · model=mock
  │ ← llm_call          a1 0 param(s) in 0ms   elapsed_ms=0
  │   user_prompt:
  │     ride-pooling on example_network for 2 hours
  │   raw_reply:
  │     {}
  │ ⋈ merge             a1 0 param(s) after merge (0 constant + 0 from model)
  │ ✗ validate          a1 FAIL — missing mandatory: ['demand_name', 'end_time', ...]
  │ ? needs_input       a1 13 slot(s) to ask for: demand_name, end_time, network_name…
  │ ■ outcome           a1 NeedsInput after 1 attempt(s) — 13 slot(s) needed (ask, don't infer)
└─ NeedsInput  · 1 attempt(s) · 1ms · mock/mock
     need: demand_name, end_time, network_name, ...
```

Color is ANSI and auto-disables when the output is not a TTY (e.g. piped to a file) or when
`NO_COLOR` / `COPILOT_NO_COLOR` is set; `COPILOT_FORCE_COLOR=1` forces it on. The JSON trace
file is never colored.

Step vocabulary (one indent level under `generate`):

| glyph | step | when | shows |
|-------|------|------|-------|
| ● | `attempt` | start of each attempt | attempt N of max, whether it's a repair |
| → | `provider_request` | **before** the LLM/HTTP call | provider, model, endpoint — makes the wait visible |
| ← | `llm_call` | after the call returns | round-trip `elapsed_ms`, full system/user prompt, raw reply |
| ⋈ | `merge` | after merging constant + model output | param counts |
| ✓/✗ | `validate` | after the 5-check validator | `OK` (green) or `FAIL — <summary>` (red) |
| ↻ | `repair` | present-but-invalid output | the correction sent back (then a new `attempt`) |
| ? | `needs_input` | missing mandatory | the slots to ask the user for |
| ▶/✗ | `dry_run` | clean config, gate run | `OK` (FleetPy loaded it) or `FAIL — <error>` |
| ✗ | `provider_error` | the call raised (timeout/401/unreachable) | the error + `elapsed_ms`; then re-raised |
| ■ | `outcome` | every return path | the terminal type (colored) + attempts |

The full rendered system/user prompt and the raw model reply are shown under `llm_call` on
every attempt. A repair shows as `validate` (FAIL) → `repair` → a second `attempt`. For a live
provider, `provider_request` prints *before* the HTTP wait so you are never staring at silence.

## Per-request JSON trace file

Each request's full event array is also written to a self-contained file:

```
logs/req-<request_id>.json
```

The directory is `COPILOT_TRACE_DIR` (default `./logs`, relative to where the service runs). The
file's events match the `trace` array in the response exactly. This is a per-request **step
trace** — distinct from the planned day-one data-collection JSONL, which logs NL→config *pairs*.

## Session surface (two-agent conversation)

The `/sessions*` routes back the chat GUI and the multi-turn **two-agent** conversation (reasoner +
extractor). State lives in a SQLite store; one session = one experiment design, survives restart.
Each turn runs `Controller.run_turn` → the **reasoner** (Agent 1) plans, smart defaults are applied
via the single `apply_mutation` path, and the unchanged **extractor** (`generate_config`) runs only
if the plan says so. See `copilot/02-architecture-and-design.md` §Two-agent conversation for the
design.

| method & route | purpose |
|----------------|---------|
| `POST /sessions` | create a session (`{title}`) → `{session_id, title}` |
| `GET /sessions` | list sessions for the chat-history sidebar (id, title, status, summary, updated_at) |
| `GET /sessions/{id}` | the full session view: config, `sources` (per-param provenance), locked, change-requests, knowledge-gaps, live validation summary, message transcript |
| `POST /sessions/{id}/turn` | run one conversational turn; **streams the live step trace as SSE** and returns the `TurnResult` (outcome, `assistant_message`, config, humanized `ask_items`, `intent`, `defaults_applied`, …) |
| `PATCH /sessions/{id}/config` | a direct GUI edit (`source="user"`); auto-triggers a reasoner-only `manual_review` turn whose reaction is a new assistant message (no extractor call) |
| `POST /sessions/{id}/lock` | pin/unpin a param so the agent won't overwrite it |
| `POST /sessions/{id}/run` | **v1 one-click run** — gated on readiness, serializes the two config CSVs into `studies/copilot_{id}/` and marks the session `run`. Does **not** launch a simulation (a documented future requirement). |
| `GET /sessions/{id}/dev` | **Dev panel** (only if `COPILOT_DEV=1`, else 404): the internal agent state — reasoner trail (`reason_log`: intent/notes/plan per turn), full per-param provenance history, the mutation ledger, change-requests + knowledge-gaps, derived turn-context |
| `GET /models`, `POST /models` | list / switch the active model (GUI model picker) |
| `GET /schema/params` | the parameter catalog (labels/docs/valid-values) for the GUI |

**Reasoner context is a summary, not a transcript.** The turn passes the last few messages
(`_recent_messages`) plus a curated state summary to the reasoner — the provider stays **stateless**;
no chat history is sent to the extractor or the model as a conversation. Per-turn tracing mirrors
`/generate`: a colorful stderr step trace + a collector + an optional per-turn JSON file under
`COPILOT_TRACE_DIR`, nested `session_turn > reason > turn`.

## Environment variables

| var                | default            | effect                                             |
|--------------------|--------------------|----------------------------------------------------|
| `COPILOT_PROVIDER` | `mock`             | backend: `mock` / `hai` / `openai` / `anthropic`   |
| `COPILOT_HOST`     | `127.0.0.1`        | bind host                                          |
| `COPILOT_PORT`     | `8750`             | bind port                                          |
| `COPILOT_TRACE_DIR`| `./logs`           | directory for per-request JSON trace files         |
| `COPILOT_HTTP_TIMEOUT` | `20`           | seconds before a live provider call fails with a `provider_error` |
| `COPILOT_DEV`      | `0`                | `1` exposes the Dev panel route `GET /sessions/{id}/dev` (internal agent state); off → 404 |
| `COPILOT_RELOAD`   | `0`                | `1` runs uvicorn with auto-reload (watches the package) for GUI/service development |

Provider-specific vars (`HAI_*`, `OPENAI_*`, `ANTHROPIC_*`) are read by `make_provider()` exactly
as for the CLI entry points. `openai` and `anthropic` require their API key
(`OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) in the environment of the terminal running the service,
or startup fails fast with a clear error; `hai` (the local proxy) usually needs no key.
