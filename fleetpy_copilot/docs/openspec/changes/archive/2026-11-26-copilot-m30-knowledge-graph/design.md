## Context

The copilot could not explain the system (32% doc coverage, myopic context). This adds a prebuilt
FleetPy source graph the reasoner queries for module/class grounding. Invariants: src/ untouched,
graph output gitignored, no runtime graphify dependency, env-agnostic (suite green with/without a
graph), reasoner never writes config, local-only copilot.

## Goals / Non-Goals

**Goals:** ground module/class answers (what a fleet-control module does, how options differ) in real
`src/` facts; keep it optional + advisory.

**Non-Goals:** no param-level nodes (AST has none; param meaning stays in the pipe-table via
`schema`); no semantic doc extraction (the structured table is exact and cheaper); no runtime
graphify; not the auto-improve loop (B).

## Decisions

### 1. Read graph.json directly, don't shell out
Pure-stdlib JSON read + adjacency index. graphify builds the graph; the copilot never runs it.
**Alternative (shell out to `graphify query`):** rejected — heavier runtime dep, not offline-testable.

### 2. Graph grounds modules/classes; the table grounds params
The AST graph has class/function nodes but no config-param or `G_*` nodes. So a module-selecting
param (e.g. `op_module`) grounds via its valid class values (which ARE graph nodes); scalar-param
meaning comes from `schema.doc_for`/`param_catalog`. The reasoner combines both.

### 3. Optional + advisory
No graph -> every function returns None/False, copilot unchanged (the CI default). Grounding enriches
answers only; it never gates config or overrides the oracle.

## Risks / Trade-offs

- **[Risk] A class name resolves to the file-module node, not the class** (e.g. `PoolingIRSOnly` the
  file vs `PoolingInsertionHeuristicOnly` the class). → The answer is still sourced and not wrong,
  just shallower; acceptable. Can refine node resolution later.
- **[Risk] Graph goes stale as `src/` changes.** → `graphify --update` refresh documented; grounding
  is advisory so mild staleness is low-harm.
- **[Risk] New runtime cost.** → None: stdlib JSON read, cached (`lru_cache`), only on turns where a
  module param is in play.

## Test & verification plan

- Unit: adapter grounded explain/compare/query on the real graph (skip-if-absent) + no-graph no-op +
  no graphify import at load.
- Integration (role-aware mock): question turn carries `knowledge` when a graph exists; empty + 
  unchanged without one.
- Regression: all prior flows green; suite green with and without a graph (CI default = no graph).
- Live: ask "how do the fleet control modules differ" with a graph present -> grounded reply; Dev
  reason trail shows the grounding.
- Gate: `.venv/bin/python -m pytest fleetpy_copilot/tests -q`.

## Open Questions
- Whether to refine class-vs-file node resolution for the handful of file==module cases. Deferred.
