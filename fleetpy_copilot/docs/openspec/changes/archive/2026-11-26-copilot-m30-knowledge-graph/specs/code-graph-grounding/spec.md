# code-graph-grounding

The copilot can explain FleetPy modules and classes using facts drawn from a prebuilt graph of the
simulator source, rather than guessing. The graph is built once (operator step, gitignored) from
`src/` via graphify; a pure-stdlib adapter reads `graph.json` directly at runtime and grounds the
reasoner's answers. The capability is optional and advisory: with no graph the copilot is unchanged,
and grounding never gates a config or overrides the validator/dry-run.

## ADDED Requirements

### Requirement: Optional, read-only code-graph adapter

The package SHALL provide a `knowledge/graph.py` adapter that reads a prebuilt graphify `graph.json`
directly (no graphify dependency at runtime) and exposes `graph_available()`, `explain(class)`,
`compare(options)`, and `query(question, candidates=…)`. The graph location SHALL be configurable via
`COPILOT_GRAPH_DIR`. Every function SHALL return `None`/`False` when no graph is present, and the
module SHALL import only the standard library plus `core.schema`.

#### Scenario: No graph is a clean no-op
- **WHEN** no graph exists at the configured location
- **THEN** `graph_available()` SHALL be false, `explain`/`compare`/`query` SHALL return `None`, and importing the adapter SHALL NOT require graphify

#### Scenario: A known class grounds in real source
- **WHEN** a graph is present and `explain("RidePoolingBatchAssignmentFleetcontrol")` is called
- **THEN** it SHALL return a summary citing the real `src/` source file and the class's base classes and/or methods

### Requirement: Grounding enriches the reasoner without changing the config path

On a turn, the controller SHALL query the adapter with the valid class values of module-selecting
parameters in play and pass any result into the reasoner context as a `knowledge` field; the reasoner
SHALL base module/class explanations on it. Grounding SHALL be advisory only: it SHALL NOT write
config, gate a `GeneratedConfig`, or override the validator or dry-run.

#### Scenario: Question turn carries grounding when a graph exists
- **WHEN** a graph is present and the user asks how fleet-control options differ
- **THEN** the reasoner context SHALL include a non-empty `knowledge` string grounded in `src/`

#### Scenario: Behavior is unchanged without a graph
- **WHEN** no graph is present
- **THEN** the turn SHALL proceed exactly as before, with an empty `knowledge` field and no error

### Requirement: FleetPy source stays untouched

Building the graph SHALL only read `src/`; the graph output SHALL live under a gitignored directory
and SHALL NOT modify any FleetPy source or introduce a runtime dependency on graphify.

#### Scenario: src/ is read-only
- **WHEN** the graph is built or queried
- **THEN** no file under FleetPy `src/` SHALL be modified, and the test suite SHALL pass without graphify installed
