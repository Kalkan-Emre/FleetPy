# session-persistence

Each session (one experiment design) SHALL survive server restarts and populate a chat-history
sidebar. Persistence uses the **standard-library `sqlite3`** — no new dependency, consistent with the
env-agnostic invariant — in a single database file. Four tables carry the whole session: `sessions`
(the sidebar row), `messages` (the append-only chat transcript, for audit only — never sent to the
LLM), `session_state` (the serialized `SessionState` JSON blob), and `mutations` (the provenance
ledger). The transcript is kept distinct from the fine-tuning JSONL corpus and from the per-request
trace files; it is session memory, not training data.

## ADDED Requirements

### Requirement: SQLite persistence with four tables

The package SHALL persist sessions in a single SQLite database (stdlib `sqlite3`, no new dependency)
with four tables: `sessions` (id, title, status, created/updated timestamps, summary), `messages`
(append-only transcript rows linked to a session), `session_state` (the serialized `SessionState`
JSON per session), and `mutations` (the provenance ledger: param, old value, new value, source, turn,
timestamp). The schema SHALL be created idempotently on first use.

#### Scenario: Store initializes idempotently
- **WHEN** the store opens a database file that does not yet have the schema, and again when it already does
- **THEN** both SHALL succeed, leaving the four tables present and usable, without error on the second open

#### Scenario: A turn writes message, state, and mutation rows
- **WHEN** a conversational turn completes
- **THEN** the store SHALL have appended the user/assistant message rows, upserted the serialized `session_state`, and appended the turn's mutation rows to the ledger

### Requirement: Sessions survive restart and drive the sidebar

A session persisted before shutdown SHALL be fully reloadable after restart — its `confirmed` dict,
per-param history, `change_requests`, `knowledge_gaps`, transcript, and status restored from storage.
Listing sessions SHALL return the sidebar rows (id, title, status, updated, summary) ordered for
display, independent of how many sessions exist.

#### Scenario: Reload after restart
- **WHEN** a session is created and advanced, the process is restarted, and the session is reloaded by id
- **THEN** the reloaded `SessionState` SHALL equal the pre-restart state (confirmed, history, change_requests, knowledge_gaps) and the transcript SHALL be intact

#### Scenario: Sidebar listing
- **WHEN** the sidebar list is requested
- **THEN** the store SHALL return one row per session with its title, status, last-updated time, and summary, suitable for rendering the history bar

### Requirement: The transcript is memory, not training data or trace

The `messages` transcript SHALL be session memory for display/audit only. It SHALL NOT be sent to the
LLM as chat history (the provider stays stateless), and it SHALL remain distinct from the
fine-tuning (NL → validated config) JSONL corpus and from the per-request observability trace files.

#### Scenario: Transcript is not fed to the model
- **WHEN** any turn runs
- **THEN** the stored transcript SHALL NOT be included in the provider prompt

#### Scenario: Transcript is separate from the corpus
- **WHEN** a session produces a validated, dry-run-passing config
- **THEN** the (NL → config) training pair SHALL continue to be logged to the existing append-only JSONL independently of the session transcript, so clearing a session's chat does not corrupt the corpus
