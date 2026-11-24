# conversation-ergonomics

The smoothness fixes: the copilot asks for fewer things, in human terms, and reacts to manual edits.
These make the ~200-param barrier feel approachable for a newcomer without weakening the deterministic
validator or the dry-run gate.

## ADDED Requirements

### Requirement: Missing params are asked in human terms

When the turn needs more input, the ask SHALL be rendered from the schema catalog — a friendly label,
a one-line explanation, and an example or the valid values — not a raw list of internal parameter
names. A param already present in `confirmed` SHALL NOT be re-asked.

#### Scenario: Humanized, de-duplicated ask
- **WHEN** only `sim_env` is still missing
- **THEN** the ask SHALL present `sim_env` by its label + doc + valid values, and SHALL NOT include
  any param already in `confirmed`

#### Scenario: No opaque raw-name dump
- **WHEN** an ask is rendered
- **THEN** it SHALL read as a friendly prompt (labels/examples), not `", ".join(raw_names)`

### Requirement: Smart defaults reduce the ask

The system SHALL maintain a curated map of newcomer-safe defaults for low-stakes mandatory params
(e.g. `random_seed`, `user_max_decision_time`, `nr_mod_operators`). The reasoner proposes which to
apply; the controller applies them via `apply_mutation(source="agent_default")`. Study-shaping params
(fleet composition, network, demand, operator module, sim env, start/end time, scenario name) SHALL
NEVER be auto-defaulted. Auto-filled params SHALL be visible and user-overridable.

#### Scenario: Low-stakes default applied, study-shaping param still asked
- **WHEN** both `random_seed` and `sim_env` are missing and the reasoner proposes defaulting
  `random_seed`
- **THEN** `random_seed` SHALL be auto-filled (marked `agent_default`) and `sim_env` SHALL still be
  asked

#### Scenario: A user override of a default wins
- **WHEN** the user edits an auto-filled param
- **THEN** the edit (source `user`) SHALL replace the default and SHALL NOT be re-defaulted

### Requirement: A manual config edit triggers a copilot reaction

A direct GUI config edit SHALL record the change (source `user`) and auto-trigger a reasoner-only
`manual_review` turn whose reaction is shown as a new assistant message. The reaction SHALL NOT invoke
the extractor. A provider failure during the reaction SHALL degrade to a note, never a crash.

#### Scenario: Edit produces a reaction message
- **WHEN** the user changes a param in the config panel
- **THEN** the response SHALL include the applied edit plus a reasoner reaction message, and the
  extractor SHALL NOT be called
