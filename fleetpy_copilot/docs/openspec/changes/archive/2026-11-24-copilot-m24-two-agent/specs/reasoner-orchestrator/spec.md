# reasoner-orchestrator

Agent 1 of the two-agent conversation. Before the extractor touches config, the reasoner reads the
whole picture — recent messages, current config, per-param history (manual vs agent), change
requests, knowledge gaps, the still-missing mandatory slots, and a schema-catalog slice — and emits a
small JSON plan that drives the turn. The reasoner **plans; it never writes config** (the extractor
remains the single writer). A malformed or absent plan degrades to a plain build turn, so the model
can never wedge the loop. The provider stays stateless: the reasoner receives a curated state summary,
never a replayed chat transcript.

## ADDED Requirements

### Requirement: The reasoner emits a validated turn plan

The system SHALL provide a reasoner role on the `Provider` (an optional `reason(context)` method) and
a tolerant parser that turns its reply into a plan with: `intent` (`build` | `question` |
`manual_review` | `smalltalk`), `answer` (prose), `ask` (param names), `defaults` (param names),
`run_extractor` (bool), `notes`. Parsing SHALL be total — an unknown intent becomes `build`, invalid
param names are dropped, a non-object reply or a failed/absent `reason()` yields a safe `build` plan
(extractor-only). The reasoner plan SHALL NOT carry raw config values.

#### Scenario: A well-formed plan is parsed
- **WHEN** the reasoner returns `{"intent":"question","answer":"…","run_extractor":false}`
- **THEN** the controller SHALL treat the turn as a question and SHALL NOT invoke the extractor

#### Scenario: A garbage plan degrades safely
- **WHEN** `reason()` returns a non-object, an unknown intent, or raises
- **THEN** the parser SHALL yield a `build` plan with `run_extractor=true`, preserving the pre-M2.4
  extractor-only behavior

#### Scenario: Provider without a reasoner still works
- **WHEN** the provider has no `reason()` method
- **THEN** the turn SHALL proceed as a build (extractor-only), so the copilot runs without a reasoner

### Requirement: A question is answered, not funneled into extraction

The turn SHALL return a prose answer (and SHALL NOT call the extractor or surface a missing-slot
list) when the reasoner classifies a message as a question or smalltalk with `run_extractor=false`.

#### Scenario: "explain these parameters" is answered
- **WHEN** after an under-specified build turn the user sends "explain these parameters" and the
  reasoner returns intent=question with an answer
- **THEN** the turn outcome SHALL be an answer carrying the prose, with no slot dump, and the
  extractor SHALL NOT be called again that turn

### Requirement: The reasoner plans; the extractor writes

Config SHALL be mutated only through the single `apply_mutation` path. The reasoner's influence on
config is limited to naming params to auto-fill (`defaults`, applied with `source="agent_default"`)
and params to ask about (`ask`); it SHALL NOT write arbitrary config values. The extractor's merge
uses `source="agent"`; a GUI edit uses `source="user"`.

#### Scenario: Reasoner defaults flow through the one write path
- **WHEN** the reasoner proposes `defaults:["random_seed"]`
- **THEN** `random_seed` SHALL be set via `apply_mutation(source="agent_default")`, recorded in
  per-param history and the mutation ledger, and be user-overridable

#### Scenario: Manual-edit review does not invoke the extractor
- **WHEN** a manual GUI edit triggers a `manual_review` turn
- **THEN** the reasoner SHALL react with a short message and the extractor SHALL NOT be called
