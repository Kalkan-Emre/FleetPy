<!-- Local-only (WORKFLOW.md): no manifest/branches/PRs. Done = code+tests + suite green.
     Implemented group-by-group; all complete. -->

## 1. build the graph (operator step)
- [x] 1.1 graphify AST graph of FleetPy src/ into fleetpy_copilot/knowledge_graph/graphify-out/ (4043 nodes/7433 edges/206 communities, code-only free path); gitignored
- [x] 1.2 Verified node structure: class/module nodes present (PoolingIRSOnly etc), no param/G_* nodes -> grounding is module/class-level (ref: "A known class grounds in real source")

## 2. query adapter
- [x] 2.1 knowledge/graph.py — reads graph.json directly; graph_available/explain/compare/query; COPILOT_GRAPH_DIR; None with no graph; stdlib + core.schema only (ref: "Optional, read-only code-graph adapter")
- [x] 2.2 Tests: grounded explain/compare/query on real graph (skip-if-absent) + no-graph no-op + no graphify import + suite green

## 3. reasoner grounding
- [x] 3.1 build_context gains optional 'knowledge' field; controller queries adapter with module-param valid-values candidates and passes it in; traced + in reason_log (ref: "Grounding enriches the reasoner without changing the config path")
- [x] 3.2 reasoner prompt rule (v4->v5 + changelog): base module/class explanation on 'knowledge', don't invent
- [x] 3.3 Tests: question turn carries src/-grounded knowledge when graph exists; empty + unchanged without; live-verified + suite green

## 4. docs + OpenSpec
- [x] 4.1 docs/copilot/ note on the knowledge graph (build/refresh command + advisory contract); re-copy into package
- [x] 4.2 OpenSpec change copilot-m30-knowledge-graph + archive
