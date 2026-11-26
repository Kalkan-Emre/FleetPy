# live-intent-states

The reasoner (Agent 1) becomes the writer for the two session memory tiers that track user intent
beyond the config itself: knowledge gaps (under-specified design choices worth flagging) and change
requests (the user asking to change an already-set value). Both were built but dead; this capability
populates, tracks, resolves, and surfaces them. The reasoner still only plans: it names what to flag,
and the controller records it through the existing deterministic helpers. Config is never written by
the reasoner.

## ADDED Requirements

### Requirement: The reasoner records knowledge gaps and change requests

The reasoner plan SHALL carry `knowledge_gaps` (`[{topic, question}]`) and `change_requests`
(`[{params, text}]`), and the controller SHALL record each into session state via the existing
helpers (`gaps.add_gap` and a `ChangeRequest` appended to `state.change_requests`). Parsing SHALL be
tolerant: malformed entries and unknown parameter names are dropped, and a missing field yields an
empty list, never an error.

#### Scenario: A flagged design choice is stored
- **WHEN** the reasoner returns `knowledge_gaps: [{topic: "op_fleet_composition", question: "How many vehicles?"}]`
- **THEN** an open knowledge gap for `op_fleet_composition` SHALL be present in session state and SHALL NOT block a `GeneratedConfig`

#### Scenario: A change request is stored
- **WHEN** the reasoner returns `change_requests: [{params: {end_time: 3600}, text: "make it 1h"}]`
- **THEN** a `ChangeRequest` for `end_time=3600` SHALL be appended to session state

#### Scenario: Malformed entries are dropped
- **WHEN** a plan contains a gap with no topic, or a change request naming an unknown parameter
- **THEN** those entries SHALL be discarded and the turn SHALL still succeed

### Requirement: Recorded intent is tracked and resolved across turns

A recorded change request SHALL be marked `applied` once the config reflects every requested
`(param, value)` pair, via the existing `mark_satisfied_requests`. A knowledge gap SHALL
auto-resolve once its topic enters `confirmed` (via `resolve_satisfied_gaps`) and SHALL NOT be
surfaced again once resolved.

#### Scenario: A change request is marked applied
- **WHEN** a change request for `end_time=3600` is recorded and a later extractor merge sets `confirmed["end_time"] = 3600`
- **THEN** that change request's `applied` flag SHALL become true

#### Scenario: A gap resolves when its topic is set
- **WHEN** an open gap for `end_time` exists and `end_time` subsequently enters `confirmed`
- **THEN** the gap SHALL be marked resolved and SHALL NOT be re-surfaced

### Requirement: Gaps surface conversationally, not mechanically

An open knowledge gap SHALL be surfaced woven into the reasoner's authored reply, not as a templated
list, and SHALL remain advisory (never blocking a runnable config). The structured gap and change
request lists SHALL be available in the Dev view.

#### Scenario: Gap mentioned in the reply
- **WHEN** the reasoner flags a gap and authors a message
- **THEN** the user-facing message MAY mention the gap in natural language, while the config can still reach `ready` with the gap left open

### Requirement: The reasoner receives an intent signal it can use

The reasoner context SHALL include the change requests with their `applied` and `text` fields and a
`churn` hint derived deterministically from per-parameter history (reusing the change-awareness
detector), so the reasoner can reason about repeated changes and unfulfilled requests.

#### Scenario: Churn is visible to the reasoner
- **WHEN** a parameter has been changed two or more times
- **THEN** the reasoner context SHALL list that parameter under `churn` with its ordered values
