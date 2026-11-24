"""controller.py — the conversational outer loop.

Turns the single-shot inner engine (:func:`generate_config`) into a multi-turn
conversation over one experiment design. The controller owns the session's
:class:`SessionState` and, each turn:

  1. records the user's free-text message and appends it to the running intent
     (**Option A**: the user always types free text; the LLM re-parses the whole
     intent — the controller never asks the user for a dict);
  2. calls the UNCHANGED ``generate_config(prompt, provider, constant=confirmed,
     tracer=span("turn"))`` — plugging into the inner engine via ``constant=`` and
     one extra trace span, exactly the seam ``pipeline/trace.py`` was built for;
  3. merges the produced config into ``confirmed`` through the single
     :func:`apply_mutation` path (``source="agent"``);
  4. classifies the outcome into a :class:`TurnResult` the service/GUI can render:
     ``GeneratedConfig`` -> status ``ready``; ``NeedsInput`` -> surface slots;
     ``GenerationFailed``/``DryRunFailed`` -> surface the failure truthfully.

The provider stays STATELESS: continuity is re-injected as the ``confirmed`` dict
(``constant=``) plus a one-line summary — the chat transcript is NEVER sent to the
model. The controller re-implements no pipeline step; it is a thin layer above the
inner engine.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional

from fleetpy_copilot.pipeline.generate import (
    generate_config, GeneratedConfig, NeedsInput, GenerationFailed, DryRunFailed, Slot,
)
from fleetpy_copilot.pipeline.trace import NULL_TRACER, Tracer
from fleetpy_copilot.llm.provider import Provider

from .state import (
    SessionState, apply_mutation, mark_satisfied_requests, derive_turn_context,
    STATUS_DESIGNING, STATUS_READY,
)
from . import changeawareness
from . import gaps as gaps_mod


# Outcome kinds surfaced to the caller (service/GUI).
OUTCOME_GENERATED = "GeneratedConfig"
OUTCOME_NEEDS_INPUT = "NeedsInput"
OUTCOME_GENERATION_FAILED = "GenerationFailed"
OUTCOME_DRY_RUN_FAILED = "DryRunFailed"
OUTCOME_CLARIFY = "Clarify"  # change-awareness raised a churn clarification


@dataclass
class TurnResult:
    """What one conversational turn produced, for the service/GUI to render.

    ``outcome`` is the inner-engine outcome kind; ``slots`` carries the
    missing-mandatory questions on ``NeedsInput``; ``assistant_message`` is the
    copilot's turn text; ``mutated`` lists params this turn changed.
    """
    outcome: str
    assistant_message: str
    config: Dict[str, object]
    slots: List[Slot] = field(default_factory=list)
    other_errors: Dict[str, str] = field(default_factory=dict)
    error: str = ""
    mutated: List[str] = field(default_factory=list)
    clarifications: List[str] = field(default_factory=list)  # change-awareness questions
    knowledge_gaps: List[str] = field(default_factory=list)   # advisory design-choice questions
    attempts: int = 1
    status: str = STATUS_DESIGNING


def _accumulate_intent(prior_intent: str, new_text: str) -> str:
    """Option A: append the follow-up to the prior request so the LLM re-parses the
    whole intent. Kept as plain concatenation — naturalness is a prompting concern."""
    new_text = (new_text or "").strip()
    if not prior_intent:
        return new_text
    if not new_text:
        return prior_intent
    return f"{prior_intent}\n{new_text}"


def _summarize(state: SessionState) -> str:
    """A one-line state summary (tier 2) — the 'same copilot' continuity line that
    is re-injected into the next turn. Derived, never the authority."""
    if not state.confirmed:
        return "No parameters set yet."
    items = ", ".join(f"{k}={v}" for k, v in sorted(state.confirmed.items()))
    return f"{len(state.confirmed)} param(s) so far: {items}"


class Controller:
    """Drives the outer loop for one session. Holds the running NL intent across
    turns; owns nothing the inner engine owns.
    """

    def __init__(self, provider: Provider, *, do_dry_run: bool = True, max_repairs: int = 1):
        self.provider = provider
        self.do_dry_run = do_dry_run
        self.max_repairs = max_repairs
        # the accumulated free-text intent per session (Option A re-parse input)
        self._intent: Dict[str, str] = {}
        # MutationRecords produced by the most recent run_turn (for the ledger)
        self.last_records: list = []

    def set_intent(self, session_id: str, intent: str) -> None:
        """Restore the running intent (e.g. after reload from the transcript)."""
        self._intent[session_id] = intent

    def run_turn(
        self,
        state: SessionState,
        user_text: str,
        *,
        tracer: Tracer = NULL_TRACER,
    ) -> TurnResult:
        """Run one conversational turn against ``state`` and return a TurnResult.

        Mutates ``state`` in place (turn counter, confirmed via apply_mutation,
        summary, status). Does NOT persist — the caller/service owns the store.
        """
        state.turn += 1
        sid = state.session_id
        self.last_records = []
        self._intent[sid] = _accumulate_intent(self._intent.get(sid, ""), user_text)
        prompt = self._intent[sid]

        with tracer.span("turn"):
            outcome = generate_config(
                prompt,
                self.provider,
                constant=state.confirmed,
                max_repairs=self.max_repairs,
                do_dry_run=self.do_dry_run,
                tracer=tracer,
            )
        return self._classify(state, outcome)

    # ---- outcome classification ------------------------------------------------

    def _classify(self, state: SessionState, outcome) -> TurnResult:
        if isinstance(outcome, GeneratedConfig):
            mutated = self._merge(state, outcome.config)
            # change-awareness: a churning param should prompt a clarification rather
            # than silently declaring the latest value final. Detection is pure; the
            # asking is prompting. This does NOT mutate confirmed.
            flags = changeawareness.detect(state)
            if flags:
                state.status = STATUS_DESIGNING  # unresolved churn un-readies the design
                state.summary = _summarize(state)
                state.turn_context = derive_turn_context(state, missing_mandatory=0)
                questions = [changeawareness.clarification_text(f) for f in flags]
                return TurnResult(
                    outcome=OUTCOME_CLARIFY,
                    assistant_message=("The config is valid, but before running I want to "
                                       "confirm a couple of choices: " + " ".join(questions)),
                    config=dict(state.confirmed),
                    clarifications=questions,
                    mutated=mutated,
                    attempts=outcome.attempts,
                    status=state.status,  # stays designing until resolved
                )
            # auto-resolve any advisory gaps the config now addresses; surface the rest
            gaps_mod.resolve_satisfied_gaps(state)
            advisory = [g.question for g in gaps_mod.filter_gaps_against_slots(state, [])]
            state.status = STATUS_READY
            state.summary = _summarize(state)
            state.turn_context = derive_turn_context(state, missing_mandatory=0, ready=True)
            return TurnResult(
                outcome=OUTCOME_GENERATED,
                assistant_message="Config is valid and passed dry-run — ready to run.",
                config=dict(state.confirmed),
                knowledge_gaps=advisory,  # advisory, non-blocking — still ready
                mutated=mutated,
                attempts=outcome.attempts,
                status=state.status,
            )

        if isinstance(outcome, NeedsInput):
            # merge whatever the candidate did settle (minus the still-missing slots)
            settled = {k: v for k, v in outcome.candidate.items()
                       if k not in {s.name for s in outcome.slots}}
            mutated = self._merge(state, settled)
            state.summary = _summarize(state)
            state.turn_context = derive_turn_context(
                state, missing_mandatory=len(outcome.slots))
            ask = ", ".join(s.name for s in outcome.slots)
            return TurnResult(
                outcome=OUTCOME_NEEDS_INPUT,
                assistant_message=(f"I need a bit more to make this runnable — "
                                   f"please specify: {ask}." if ask else
                                   "I need a bit more detail."),
                config=dict(state.confirmed),
                slots=list(outcome.slots),
                other_errors=dict(outcome.other_errors),
                mutated=mutated,
                attempts=outcome.attempts,
                status=state.status,
            )

        if isinstance(outcome, DryRunFailed):
            mutated = self._merge(state, outcome.config)
            state.summary = _summarize(state)
            return TurnResult(
                outcome=OUTCOME_DRY_RUN_FAILED,
                assistant_message=f"The config validated but FleetPy could not load it: {outcome.dry_run.error}",
                config=dict(state.confirmed),
                error=outcome.dry_run.error,
                mutated=mutated,
                attempts=outcome.attempts,
                status=state.status,
            )

        if isinstance(outcome, GenerationFailed):
            return TurnResult(
                outcome=OUTCOME_GENERATION_FAILED,
                assistant_message=("I couldn't produce a valid config from that — "
                                   f"{outcome.validation.summary()}"),
                config=dict(state.confirmed),
                error=outcome.validation.summary(),
                attempts=outcome.attempts,
                status=state.status,
            )

        raise TypeError(f"unexpected outcome type: {type(outcome).__name__}")

    def _merge(self, state: SessionState, config: Mapping[str, object]) -> List[str]:
        """Merge an agent-produced config into confirmed via the single mutation
        path, then flip any change-requests it satisfied. Records are stashed on
        ``self.last_records`` so the service can persist them to the ledger."""
        records = apply_mutation(state, dict(config), source="agent")
        self.last_records = records
        mark_satisfied_requests(state)
        return [r.param for r in records]
