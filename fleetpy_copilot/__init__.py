"""fleetpy_copilot — a deterministic layer on top of FleetPy.

Turns a natural-language request into the two CSV files FleetPy consumes, validated
against FleetPy's own parameter schema and module vocabulary and verified by loading
them in the simulator. The LLM proposes; the deterministic oracle (validate + dry-run)
decides.

Imports FleetPy read-only; never modifies anything under ``src/``. Sub-packages:
``core`` (schema/validate/serialize/dryrun), ``llm`` (providers + prompting),
``pipeline`` (generate + trace), ``session`` (the conversational outer loop),
``service`` (the HTTP/GUI adapter). Import via the dotted sub-package path, e.g.
``from fleetpy_copilot.pipeline.generate import generate_config``.
"""
__version__ = "0.1.0"
