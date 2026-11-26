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
    SessionState, ChangeRequest, apply_mutation, mark_satisfied_requests, derive_turn_context,
    STATUS_DESIGNING, STATUS_READY,
)
from . import changeawareness
from . import gaps as gaps_mod
from . import defaults as defaults_mod
from . import ask as ask_mod
from . import reasoner as reasoner_mod


# Outcome kinds surfaced to the caller (service/GUI).
OUTCOME_GENERATED = "GeneratedConfig"
OUTCOME_NEEDS_INPUT = "NeedsInput"
OUTCOME_GENERATION_FAILED = "GenerationFailed"
OUTCOME_DRY_RUN_FAILED = "DryRunFailed"
OUTCOME_CLARIFY = "Clarify"  # change-awareness raised a churn clarification
OUTCOME_ANSWER = "Answer"    # reasoner answered a question / reacted to a manual edit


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
    ask_items: List[dict] = field(default_factory=list)       # humanized asks (label/doc/example)
    intent: str = "build"                                     # reasoner-decided intent
    defaults_applied: List[str] = field(default_factory=list) # params auto-filled this turn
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

    def __init__(self, provider: Provider, *, do_dry_run: bool = True, max_repairs: int = 0):
        # max_repairs=0: the extractor makes ONE attempt per turn (inner repair loop
        # OFF). The outer two-agent loop (reasoner + conversation state) owns all
        # iteration — a bad/under-specified extraction surfaces as NeedsInput/
        # other_errors and the next turn's reasoner handles it, rather than a silent
        # inner re-ask. Set >0 to re-enable the bounded inner repair loop.
        self.provider = provider
        self.do_dry_run = do_dry_run
        self.max_repairs = max_repairs
        # the accumulated free-text intent per session (Option A re-parse input)
        self._intent: Dict[str, str] = {}
        # the open slots from the previous NeedsInput, per session (for reasoner context)
        self._last_slots: Dict[str, list] = {}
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
        recent_messages: Optional[List[Mapping[str, str]]] = None,
        manual_review: bool = False,
    ) -> TurnResult:
        """Run one conversational turn as the two-agent loop:

          1. REASONER (Agent 1) reads the curated state context + the message and
             returns a plan (intent / answer / ask / defaults / run_extractor).
          2. Apply the reasoner's proposed smart defaults via the single
             ``apply_mutation`` path (``source="agent_default"``).
          3. If the plan says so, run the EXTRACTOR (Agent 2 = unchanged
             ``generate_config``) to (re)build config from the accumulated request.
          4. Compose the assistant turn by intent: a question/manual_review is
             ANSWERED (prose, no slot dump); a build surfaces a humanized ask.

        Mutates ``state`` in place; does NOT persist (the service owns the store).
        """
        state.turn += 1
        sid = state.session_id
        self.last_records = []
        open_slots = [s.name for s in self._last_slots.get(sid, [])]

        # --- optional: ground module/class questions in the FleetPy code graph ---
        # advisory, best-effort, None if no graph (COPILOT_GRAPH_DIR). Candidates are
        # the valid class values of module-selecting params in play, so a question
        # like 'how do the fleet controls differ' resolves to real src/ classes.
        knowledge = None
        try:
            from fleetpy_copilot.knowledge import graph as _kg
            if _kg.graph_available():
                from fleetpy_copilot.core import schema as _schema
                cands: List[str] = []
                for p in set(open_slots) | set(state.confirmed.keys()):
                    if p in _schema.MODULE_PARAMS:
                        cands += _schema.valid_values_for(p)
                knowledge = _kg.query(user_text, candidates=cands or None)
        except Exception:
            knowledge = None

        # --- Agent 1: reason over the full picture ---------------------------
        context = reasoner_mod.build_context(
            state, user_text,
            recent_messages=recent_messages,
            open_slots=open_slots,
            manual_review=manual_review,
            knowledge=knowledge,
        )
        with tracer.span("reason"):
            plan = reasoner_mod.run_reasoner(self.provider, context)
        tracer.emit("reason", message=f"intent={plan.intent} run_extractor={plan.run_extractor}",
                    intent=plan.intent, notes=plan.notes)
        if knowledge:
            tracer.emit("reason", message="grounded in FleetPy code graph", knowledge=knowledge)
        # hidden dev trail: record the reasoner's plan for this turn (Dev panel only)
        state.reason_log.append({
            "turn": state.turn,
            "user_message": user_text,
            "intent": plan.intent,
            "run_extractor": plan.run_extractor,
            "ask": list(plan.ask),
            "defaults": list(plan.defaults),
            "knowledge_gaps": list(plan.knowledge_gaps),
            "change_requests": list(plan.change_requests),
            "notes": plan.notes,
            "message": plan.message,
            "manual_review": manual_review,
        })

        # --- write the formerly-dead hidden states (reasoner emits, we record) ---
        # change requests: the user asked to change already-set value(s). Recorded
        # now; mark_satisfied_requests (after the extractor merge) flips applied=True
        # once confirmed reflects them.
        for cr in plan.change_requests:
            params = cr.get("params") if isinstance(cr, dict) else None
            if isinstance(params, dict) and params:
                state.change_requests.append(ChangeRequest(
                    params=dict(params), turn=state.turn, text=str(cr.get("text", "") or "")))
        # knowledge gaps: under-specified design choices (advisory). add_gap dedupes
        # open topics; resolve_satisfied_gaps later closes any the config now covers.
        for g in plan.knowledge_gaps:
            topic = g.get("topic") if isinstance(g, dict) else None
            question = g.get("question") if isinstance(g, dict) else None
            if topic and question:
                gaps_mod.add_gap(state, str(topic), str(question))
        if plan.change_requests or plan.knowledge_gaps:
            tracer.emit("reason",
                        message=f"recorded {len(plan.change_requests)} change-request(s), "
                        f"{len(plan.knowledge_gaps)} knowledge-gap(s)")

        # --- apply reasoner-proposed smart defaults (single write path) ------
        defaults_applied: List[str] = []
        proposed = {p: defaults_mod.default_for(p) for p in plan.defaults
                    if defaults_mod.has_default(p)}
        if proposed:
            recs = apply_mutation(state, proposed, source="agent_default")
            self.last_records += recs
            defaults_applied = [r.param for r in recs]
        if defaults_applied:
            tracer.emit("defaults", message=f"auto-filled {len(defaults_applied)}: "
                        + ", ".join(f"{p}={proposed[p]}" for p in defaults_applied),
                        params=defaults_applied)

        # --- a pure question / smalltalk: answer, don't extract --------------
        if plan.intent in (reasoner_mod.INTENT_QUESTION, reasoner_mod.INTENT_SMALLTALK) \
                and not plan.run_extractor:
            state.summary = _summarize(state)
            tracer.emit("answer", message=f"answered ({plan.intent}), extractor skipped")
            return TurnResult(
                outcome=OUTCOME_ANSWER,
                assistant_message=(plan.message or plan.answer
                                   or "Happy to help, what would you like to know?"),
                config=dict(state.confirmed),
                intent=plan.intent,
                defaults_applied=defaults_applied,
                status=state.status,
            )

        # --- a manual-edit review: react, don't extract ----------------------
        if plan.intent == reasoner_mod.INTENT_MANUAL_REVIEW and not plan.run_extractor:
            state.summary = _summarize(state)
            tracer.emit("answer", message="manual-edit reaction, extractor skipped")
            return TurnResult(
                outcome=OUTCOME_ANSWER,
                assistant_message=(plan.message or plan.answer
                                   or "Got it, I've noted your change."),
                config=dict(state.confirmed),
                intent=plan.intent,
                defaults_applied=defaults_applied,
                status=state.status,
            )

        # --- Agent 2: run the (unchanged) extractor --------------------------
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
        result = self._classify(state, outcome, plan=plan, tracer=tracer)
        result.intent = plan.intent
        result.defaults_applied = defaults_applied
        tracer.emit("classify",
                    message=f"{result.outcome} · {len(result.config)} param(s) confirmed"
                    + (f" · ask {len(result.ask_items)}" if result.ask_items else "")
                    + (f" · status {result.status}"))
        return result

    # ---- outcome classification ------------------------------------------------

    def _classify(self, state: SessionState, outcome, *, plan=None, tracer: Tracer = NULL_TRACER) -> TurnResult:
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
            msg = (plan.message if (plan and plan.message)
                   else "Your config is valid and passed the dry run. You're ready to run it.")
            return TurnResult(
                outcome=OUTCOME_GENERATED,
                assistant_message=msg,
                config=dict(state.confirmed),
                knowledge_gaps=advisory,  # advisory, non-blocking — still ready
                mutated=mutated,
                attempts=outcome.attempts,
                status=state.status,
            )

        if isinstance(outcome, NeedsInput):
            # params the model got WRONG (present but invalid: bad dir/enum/range/type)
            # must NOT be merged as if settled, and must be surfaced — otherwise an
            # invalid network_name/demand_name silently enters confirmed and breaks
            # downstream (e.g. the conditional rq_file path lookup).
            errored = set(outcome.other_errors.keys())
            slot_names = {s.name for s in outcome.slots}
            settled = {k: v for k, v in outcome.candidate.items()
                       if k not in slot_names and k not in errored}
            mutated = self._merge(state, settled)
            # drop any previously-accepted value for an errored param so a stale bad
            # value (e.g. network_name="NetworkBasic") does not linger in confirmed
            for p in errored:
                state.confirmed.pop(p, None)
            state.summary = _summarize(state)
            state.turn_context = derive_turn_context(
                state, missing_mandatory=len(outcome.slots))
            # remember the open slots so the NEXT turn's reasoner context has them
            self._last_slots[state.session_id] = list(outcome.slots)
            # humanized ask: reasoner's chosen 'ask' subset if any, else all slots;
            # ALWAYS include errored params so the user learns the value was rejected.
            ask_names = list(plan.ask) if (plan and plan.ask) else [s.name for s in outcome.slots]
            ask_names += [p for p in errored if p not in ask_names]
            items = ask_mod.humanize_asks(ask_names, state.confirmed)
            if not items:  # reasoner narrowed to nothing still-missing -> fall back to slots
                items = ask_mod.humanize_asks([s.name for s in outcome.slots], state.confirmed)
            # the reasoner authors the conversational copy; the humanized bullet list
            # is the deterministic fallback only when it gave nothing. The GUI shows
            # ask_items as chips regardless, so the prose never needs to name params.
            reasoner_failed = bool(plan and reasoner_mod.FAILED_NOTE in (plan.notes or ""))
            if plan and plan.message and not reasoner_failed:
                msg = plan.message
            elif reasoner_failed:
                msg = ("I had trouble thinking that through just now. Here's what I "
                       "still need to continue:\n" + (ask_mod.render_ask_text(items) or ""))
            else:
                msg = ask_mod.render_ask_text(items) or "I need a bit more detail to continue."
            if outcome.other_errors:
                bad = "; ".join(f"{k} ({v})" for k, v in outcome.other_errors.items())
                msg += f"\n\nAlso, a couple of values weren't valid and need fixing: {bad}"
            return TurnResult(
                outcome=OUTCOME_NEEDS_INPUT,
                assistant_message=msg,
                config=dict(state.confirmed),
                slots=list(outcome.slots),
                other_errors=dict(outcome.other_errors),
                ask_items=[it.to_json() for it in items],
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
        path, then flip any change-requests it satisfied. Records are appended to
        ``self.last_records`` (which may already hold this turn's default records)
        so the service persists them all to the ledger."""
        records = apply_mutation(state, dict(config), source="agent")
        self.last_records += records
        mark_satisfied_requests(state)
        return [r.param for r in records]
