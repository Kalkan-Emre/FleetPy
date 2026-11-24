# chat-gui

A thin chat web UI, served by the existing FastAPI service, that makes the copilot usable by a
newcomer: a conversation thread drives a live config artifact under the visible rule layer. The UI is
a **read-only front-end over the existing pipeline** — it adds **no new correctness oracle**; the
deterministic validator and the dry-run gate remain the source of truth, and the UI only displays
their results faithfully. The stack is deliberately minimal: a static `index.html` with htmx + Alpine
served via `StaticFiles` (no Node/build step), streaming via Server-Sent Events. The dry-run status
and the annotated config are the hero render, not a map.

## ADDED Requirements

### Requirement: Three-pane chat UI served by the existing service

The service SHALL serve a static chat UI (htmx + Alpine via `StaticFiles`; no separate build step)
laid out in three panes: a left **session sidebar** (past sessions + a "new study" scope picker), a
center **chat thread** (scrollable message history + a composer), and a right **config/artifact
panel**. The web-UI assets and any UI-only dependency SHALL be confined to the service layer and
SHALL NOT be importable by or required for the copilot core.

#### Scenario: UI loads over the running service
- **WHEN** the operator opens the service root in a browser
- **THEN** the three-pane UI SHALL render, listing existing sessions in the sidebar and offering a new-study scope picker

#### Scenario: Core has no UI dependency
- **WHEN** the copilot core modules are imported without the UI/streaming dependency installed
- **THEN** the import SHALL succeed; only serving the UI SHALL require it

### Requirement: Streamed turns update chat and artifact

A user message SHALL post a free-text turn and the response SHALL stream to the browser via SSE —
incremental assistant output followed by a final event that refreshes the config panel and the
validation/dry-run status. Clarification questions (missing mandatory slots, knowledge gaps, or
change-awareness prompts) SHALL render as the copilot's turns in the thread.

#### Scenario: Live streamed reply
- **WHEN** the user sends a message
- **THEN** the assistant reply SHALL stream into the thread, and on completion the config panel and the dry-run/validation status SHALL update to reflect the new turn's result

#### Scenario: Questions render in the thread
- **WHEN** a turn returns missing-mandatory slots, an open knowledge gap, or a change-awareness clarification
- **THEN** those SHALL appear as the copilot's message(s) in the thread for the user to answer in free text

#### Scenario: Scrollable history
- **WHEN** a session has many prior turns
- **THEN** the thread SHALL be scrollable through the full past message history for that session

### Requirement: Direct inline config editing through the one mutation path

The config panel SHALL show each param grouped by module and annotated valid / defaulted-assumed /
invalid / missing-mandatory, and SHALL allow the user to edit a param inline. An inline edit SHALL be
applied server-side through the same `apply_mutation(..., source="user")` path as any other mutation
(appending to history and re-validating) — it SHALL NOT be a client-only change.

#### Scenario: Inline edit updates server state
- **WHEN** the user edits a param value in the config panel
- **THEN** the server SHALL apply it via `apply_mutation` with `source="user"`, re-validate, and return the refreshed annotated config and status

#### Scenario: Edit is just another turn in the history
- **WHEN** a user inline edit changes a param that the agent later sets differently
- **THEN** both SHALL appear as ordered, provenance-tagged events in that param's history (the UI and the conversation loop share one state model)

### Requirement: Visible rule layer and honest dry-run badge

The config panel SHALL expose the rule layer as a first-class, inspectable view: the active validator
checks and the dry-run result. The dry-run badge SHALL reflect the **actual `dryrun.py` result** for
the current config — never a mocked or optimistic status.

#### Scenario: Badge equals the real pipeline verdict
- **WHEN** the current config is dry-run by the pipeline
- **THEN** the UI dry-run badge SHALL show exactly that result (pass/fail and the real error on failure), matching what `dryrun.py` returned

### Requirement: One-click Run writes the config and saves the session (v1)

The UI SHALL present a **Run experiment** action, enabled once the session is `ready` (config valid
and dry-run passing). In v1, Run SHALL serialize the two FleetPy config CSVs via the existing
`write_config_pair` into a `studies/` folder and persist the session with status `run`. v1 Run SHALL
NOT launch a simulation. (The full-loop future — launching `run_scenarios.py` and streaming progress —
is documented as a future requirement, not built here.)

#### Scenario: Run is gated on readiness
- **WHEN** the session config is not yet valid or has not passed dry-run
- **THEN** the Run action SHALL be disabled

#### Scenario: Run writes CSVs and saves, without simulating
- **WHEN** the user clicks Run on a `ready` session
- **THEN** the service SHALL write the constant + scenario CSVs via `write_config_pair`, set the session status to `run`, persist it, and SHALL NOT start a FleetPy simulation
