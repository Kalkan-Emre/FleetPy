# change-awareness

When a user keeps changing the same parameter, taking the latest value silently is often wrong — they
may be describing a comparison sweep, or second-guessing a confirmed choice. Change-awareness is
**deterministic detection over the per-param value history** (no LLM in the detection): if a param
changed often enough, or changed after being confirmed, or reverted to an earlier value, the
controller raises a flag that drives a clarifying follow-up. The *detection* is pure logic and fully
testable; the *asking* is prompting (a normal follow-up turn). Detection SHALL never silently mutate
the config or pick a value on the user's behalf.

## ADDED Requirements

### Requirement: Deterministic churn detection over per-param history

The package SHALL provide a pure function that, given a param's value history, reports whether the
param is "churning" — changed at least twice, or changed after having been confirmed. The function
SHALL be deterministic (same history → same verdict), SHALL involve no LLM call, and SHALL identify
which param(s) triggered and why (count, or change-after-confirm).

#### Scenario: Two or more changes flag churn
- **WHEN** `fleet_size` is set to 5, then 10, then 8 across turns
- **THEN** the detector SHALL flag `fleet_size` as churning and report the ordered values 5, 10, 8

#### Scenario: A single setting does not flag
- **WHEN** a param is set exactly once and never changed
- **THEN** the detector SHALL NOT flag it

#### Scenario: Change after confirmation flags
- **WHEN** a param was confirmed and is then changed to a new value
- **THEN** the detector SHALL flag it as changed-after-confirm, independent of the raw change count

### Requirement: Revert detection surfaces possible sweep intent

The detector SHALL recognise a revert — a param set back to a value it previously held — and surface
it as possible comparison-sweep intent rather than treating it as a fresh single value.

#### Scenario: Reverting to an earlier value is flagged as sweep-candidate
- **WHEN** a param goes A → B → A
- **THEN** the detector SHALL flag a revert and mark the param as a comparison-sweep candidate

### Requirement: A flag drives a clarifying follow-up, never a silent choice

When a param is flagged, the controller SHALL raise a clarification (e.g. "fleet set to 5, 10, now 8 —
final value, or a comparison sweep?") instead of silently taking the latest value. The clarification
SHALL be surfaced to the user as a follow-up; the config SHALL NOT be mutated by the detection itself.

#### Scenario: Clarification instead of silent overwrite
- **WHEN** change-awareness flags `fleet_size`
- **THEN** the turn result SHALL include a clarifying question about `fleet_size`, and `confirmed["fleet_size"]` SHALL retain its current value until the user resolves it

#### Scenario: Detection has no side effects on the config
- **WHEN** the detector runs over the history
- **THEN** it SHALL NOT modify `confirmed`, the history, or any pipeline state — it only reports flags
