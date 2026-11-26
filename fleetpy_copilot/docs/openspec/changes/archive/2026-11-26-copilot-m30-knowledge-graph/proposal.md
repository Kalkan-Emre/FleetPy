## Why

The copilot was data-rich but knowledge-poor: it knew parameter names, enums, and file-backed
values, but only ~32% of params have a doc string and the reasoner only saw docs for params already
in play. So "what does this module do", "how do PoolingIRSOnly and RidePoolingBatchAssignmentFleetcontrol
differ", "what does op_module change" had nothing to answer from. The copilot could slot-fill but not
explain the system.

## Intent Source

Plain-text input (2026-11-26): make the chat realistic enough that a user can ask about the system,
possible values, and what a parameter changes. Roadmap step A (C done; B = LLM-judge auto-improve).

## Milestone

**M3.0** — code-graph grounding (builds on the M2.4 two-agent loop + M2.7 live states).

## What Changes

- A prebuilt **knowledge graph of FleetPy `src/`** (graphify AST graph: ~4000 class/function nodes +
  inheritance/method/call edges), built once as an operator step into the gitignored
  `fleetpy_copilot/knowledge_graph/graphify-out/`.
- A new **optional, pure-stdlib read-only adapter** `knowledge/graph.py` that reads `graph.json`
  directly (no graphify at runtime) and, given a FleetPy class name (e.g. a value of `op_module`),
  returns a grounded summary: source file, base classes, key methods. `explain` / `compare` / `query`;
  `graph_available()`; `COPILOT_GRAPH_DIR`.
- The reasoner is grounded: on each turn the controller queries the adapter with the valid class
  values of module-selecting params in play and passes the result into the reasoner context as a
  `knowledge` field; the reasoner prompt says to base module/class explanations on it.
- **NOT breaking / fully optional:** with no graph present every adapter function returns None/False,
  nothing imports graphify at module load, and the copilot behaves exactly as before (the CI default).

## Capabilities

### New Capabilities
- `code-graph-grounding` — the copilot answers module/class questions from a prebuilt FleetPy source
  graph, advisory and optional, never gating config.

### Modified Capabilities
- Extends `reasoner-orchestrator` additively (new optional `knowledge` context field).

## Scope & Impact

- New: `knowledge/__init__.py`, `knowledge/graph.py`. Modified: `session/reasoner.py` (context field),
  `session/controller.py` (query + pass grounding), `llm/_prompting.py` (one rule, v5).
- FleetPy `src/` **untouched** (graphify only reads it; graph output gitignored). Env-agnostic: no new
  runtime dependency (graphify builds the graph, stdlib reads it); suite green with and without a
  graph. Local-only `copilot`.
