# outer-loop-controller

The server-side controller that turns the single-shot inner engine into a multi-turn conversation.
It owns the session's state and drives successive `generate_config` calls, closing the loop
`NeedsInput → ask → merge → repeat` until a `GeneratedConfig`. It wraps `generate_config`
**unchanged** — plugging in via the `constant=` continuity argument and a `span("turn")` on the
existing tracer seam — and never re-implements a pipeline step. Follow-ups use **Option A**: the user
always types free text (never a dict); each turn the controller appends the new intent, the LLM
re-parses the whole thing into `{param: value}`, and the deterministic validator backstops every
parse. The controller is pure (no socket) so it is testable with the `MockProvider`.

## ADDED Requirements

### Requirement: The controller drives the outer loop over the unchanged inner engine

The controller SHALL run one conversational turn by calling `generate_config(prompt, provider,
constant=<session confirmed dict>, tracer=<span "turn">)` and SHALL NOT modify `generate_config` or
re-implement validation, repair, or dry-run. On a `GeneratedConfig` it SHALL mark the session
`ready`; on a `NeedsInput` it SHALL keep the loop open and surface the slots to ask the user; on
`GenerationFailed`/`DryRunFailed` it SHALL surface the failure truthfully.

#### Scenario: A multi-turn conversation reaches a config
- **WHEN** an under-specified first turn returns `NeedsInput`, the user answers the slots in free text, and the merged intent is now complete
- **THEN** the next turn SHALL return `GeneratedConfig`, the session status SHALL become `ready`, and the carried `confirmed` dict SHALL contain both the first-turn and follow-up values

#### Scenario: Inner engine is the only pipeline path
- **WHEN** the controller handles any turn
- **THEN** it SHALL delegate to `generate_config` and SHALL NOT duplicate the validate/repair/dry-run logic

#### Scenario: Controller is socket-free testable
- **WHEN** a test drives the controller with a scripted sequence of free-text turns and a `MockProvider`
- **THEN** it SHALL advance session state and return per-turn results without binding a network port

### Requirement: Option A free-text follow-ups

Every user turn SHALL be free text; the controller SHALL NOT require the user to supply a dict. On a
follow-up turn the controller SHALL re-run the pipeline with the follow-up intent combined with the
carried state, letting the LLM re-parse the whole intent into `{param: value}`. A bad parse SHALL be
caught by the validator and become a correction or `NeedsInput`, never a silently accepted bad config.

#### Scenario: Free-text answer is re-parsed, not hand-coded
- **WHEN** the user answers a slot question with "about two hours"
- **THEN** the controller SHALL feed that free text through the pipeline and the LLM SHALL re-parse it into a valid param value, with the validator backstopping the result

#### Scenario: A bad parse cannot become a bad config
- **WHEN** a re-parse yields an invalid param name or out-of-vocabulary value
- **THEN** the validator SHALL reject it and the turn SHALL surface a correction/`NeedsInput`, never a `GeneratedConfig` with the bad value

### Requirement: The controller re-injects continuity without a transcript

Each turn the controller SHALL inject continuity as the carried `confirmed` dict (`constant=`) plus a
one-line state summary, so the copilot feels continuous across turns. It SHALL NOT send the chat
transcript to the provider.

#### Scenario: Continuity is state, not chat history
- **WHEN** the controller runs a later turn
- **THEN** continuity SHALL be supplied as `constant=<confirmed>` and a summary line, and the provider SHALL receive no replayed prior messages
