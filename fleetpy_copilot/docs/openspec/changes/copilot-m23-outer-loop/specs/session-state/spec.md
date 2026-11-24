# session-state

A **session** is one experiment design. The copilot layer owns the session's memory as a typed
state object; the LLM provider stays stateless and never sees prior turns. State is **three tiers** —
the current param dict (continuity, carried into `generate_config(constant=…)`), a turn/phase context
with a one-line summary (the "same copilot" feel, a prompting concern), and a per-param value history
(every value each param took, with provenance). On top of these the session also tracks two
first-class lists: `change_requests` (user-asked changes with an `applied` flag) and `knowledge_gaps`
(see the `knowledge-gaps` capability). Every mutation — whether the agent's merged proposal or a
direct GUI edit — flows through **one** `apply_mutation` path that records provenance; no second write
path exists. Validation, dry-run result, completeness, and `turn_context` are **derived, never stored
as truth**.

## ADDED Requirements

### Requirement: Three-tier session state object

The package SHALL define a serializable `SessionState` holding (1) a current param dict `confirmed`
(`{param: value}`), (2) a turn/phase context (`empty | partial | complete`) plus a one-line `summary`
string, and (3) a per-param value history mapping each param to an ordered list of value events, each
event carrying the value, the turn index, the source (`agent | user`), and a timestamp. The state
SHALL round-trip losslessly through JSON (for SQLite storage). Derived facts — the validation result,
the dry-run result, completeness, and the current `turn_context` — SHALL NOT be persisted as
authoritative state; they SHALL be recomputed from `confirmed` and the pipeline.

#### Scenario: State round-trips through JSON
- **WHEN** a `SessionState` with a non-empty `confirmed` dict and per-param history is serialized to JSON and reloaded
- **THEN** the reloaded state SHALL equal the original in `confirmed`, history (values, turn, source, timestamp), `change_requests`, and `knowledge_gaps`

#### Scenario: Current param dict is the continuity carrier
- **WHEN** the controller runs a turn
- **THEN** it SHALL pass the session's `confirmed` dict into `generate_config(constant=confirmed)`, so earlier answers are carried forward and merged under each new candidate (scenario overrides constant)

#### Scenario: Derived facts are not stored as truth
- **WHEN** the session is reloaded from storage
- **THEN** validation and dry-run status SHALL be recomputed from `confirmed`, never read back as stored authority

### Requirement: Single provenance-tagged mutation path

The package SHALL expose a single `apply_mutation(state, changes, source)` function that is the ONLY
way `confirmed` is modified. It SHALL (1) append one value event per changed param to the per-param
history with the given `source` (`agent | user`), (2) update `confirmed`, and (3) emit a mutation
record for the ledger. Both the controller's merge of an LLM candidate and a direct GUI edit SHALL go
through this one function; there SHALL be no alternative write path that bypasses history/provenance.

#### Scenario: Agent merge records provenance
- **WHEN** the controller merges an LLM-proposed candidate via `apply_mutation(..., source="agent")`
- **THEN** each changed param SHALL gain a history event tagged `agent`, and `confirmed` SHALL reflect the merged value (scenario overrides constant)

#### Scenario: GUI edit uses the same path
- **WHEN** a user directly edits a param in the config panel
- **THEN** the edit SHALL be applied via `apply_mutation(..., source="user")`, producing a `user`-tagged history event — identical mechanism to the agent merge

#### Scenario: History never loses a repeated change
- **WHEN** the same param is set to value A, then B, then A again across turns
- **THEN** the per-param history SHALL retain all three events in order (a plain dict would overwrite), preserving the full trail for change-awareness and revert

### Requirement: Change-request tracking as first-class state

The session SHALL track `change_requests` — user-requested changes, each with the target param(s),
the requested value or intent, the turn it was asked, and an `applied` boolean. When a mutation
satisfies a pending request, the controller SHALL mark that request `applied = true`, so it (and the
LLM via the summary) can tell whether a requested change actually landed.

#### Scenario: A satisfied request is marked applied
- **WHEN** the user asks to change `end_time` to 7200 and a subsequent mutation sets `confirmed["end_time"] = 7200`
- **THEN** the corresponding `change_requests` entry SHALL be marked `applied = true`

#### Scenario: An unsatisfied request stays open
- **WHEN** the user asks for a change that the resulting config does not reflect (e.g. the LLM ignored it)
- **THEN** the request SHALL remain `applied = false`, available for the controller to re-surface

### Requirement: Session state preserves the stateless-provider invariant

The session memory SHALL live entirely in the copilot layer. The provider SHALL continue to receive
only a freshly built system+user prompt per call; the chat transcript and the raw `SessionState`
SHALL NOT be sent to the LLM. Continuity SHALL be re-injected as the `confirmed` dict (`constant=`)
plus the one-line `summary`, never as a replayed conversation.

#### Scenario: No transcript reaches the model
- **WHEN** the controller runs any turn, first or later
- **THEN** the provider call SHALL contain only the current prompt and the injected summary/continuity, and SHALL NOT include prior turns' messages as chat history
