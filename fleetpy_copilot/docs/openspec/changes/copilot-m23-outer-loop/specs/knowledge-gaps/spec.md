# knowledge-gaps

A **knowledge gap** is an under-specified *design choice* the copilot proactively surfaces — something
the user probably wants to decide for a sound experiment, but which is not a schema-mandatory
parameter. This is **distinct** from the existing `NeedsInput`/`Slot` mechanism: mandatory slots come
deterministically from FleetPy's module→required-param graph and block a runnable config; knowledge
gaps are LLM-surfaced, advisory, and tracked as first-class session state so they can be asked once,
answered, and marked resolved. The two SHALL coexist without merging: a param is never both a
mandatory slot and a knowledge gap in the same turn, and the user is never double-asked.

## ADDED Requirements

### Requirement: Knowledge gaps are first-class, tracked session state

The session SHALL track `knowledge_gaps` — each a surfaced design question with the topic/param it
concerns, the turn it was raised, and a status (`open | resolved`). The controller SHALL be able to
add a gap, present it to the user, and mark it `resolved` once the user addresses it.

#### Scenario: A surfaced gap is recorded open
- **WHEN** the copilot surfaces that the demand scaling factor is unspecified for the described study
- **THEN** a `knowledge_gaps` entry SHALL be recorded with status `open` and the turn it was raised

#### Scenario: Answering a gap resolves it
- **WHEN** the user responds to an open gap with a decision that the controller applies
- **THEN** that gap SHALL be marked `resolved` and SHALL NOT be re-asked in later turns

### Requirement: Knowledge gaps are distinct from schema-mandatory slots

Knowledge gaps SHALL remain separate from the `NeedsInput`/`Slot` missing-mandatory mechanism. A
schema-mandatory missing param SHALL surface as a `Slot` (blocking), never as a knowledge gap; a
knowledge gap SHALL be advisory and SHALL NOT, by itself, block a `GeneratedConfig`. The two lists
SHALL NOT be merged, and the user SHALL NOT be asked about the same param through both channels in one
turn.

#### Scenario: Mandatory stays a slot, advisory stays a gap
- **WHEN** a turn has both a missing mandatory param and an under-specified advisory design choice
- **THEN** the mandatory param SHALL appear in `open_slots` (blocking) and the advisory choice in `knowledge_gaps` (non-blocking), with no overlap

#### Scenario: A gap does not block a runnable config
- **WHEN** all mandatory slots are filled and the config passes validation and dry-run, while an advisory knowledge gap remains open
- **THEN** the turn SHALL still be able to return `GeneratedConfig` (the open gap is advisory, surfaced but non-blocking)

#### Scenario: No double-asking
- **WHEN** a param would qualify as both a mandatory slot and a knowledge gap
- **THEN** it SHALL be asked only once, as a mandatory slot, and SHALL NOT also appear as a knowledge gap that turn
