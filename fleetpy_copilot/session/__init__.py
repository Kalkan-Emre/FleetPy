"""session — the conversational outer loop: per-session state, persistence, the
controller that drives successive inner-loop turns, change-awareness, and
knowledge-gap tracking.

One session == one experiment design. The copilot layer owns the session's memory
as a typed :class:`SessionState`; the LLM provider stays stateless (no transcript
is ever sent to the model — continuity is re-injected as the ``confirmed`` dict +
a one-line summary). See ``docs/copilot/02-architecture-and-design.md`` and the
OpenSpec change ``copilot-m23-outer-loop``.
"""
