"""knowledge/graph.py — optional, read-only grounding from the FleetPy code graph.

A thin adapter that lets the copilot answer "what does this module do / how do these
options differ" with facts grounded in the real FleetPy ``src/`` rather than an
LLM guess. It reads a prebuilt graphify ``graph.json`` **directly** (stdlib json +
an in-memory index) — graphify is needed only to BUILD the graph, never to query it.

The graph is an AST symbol graph: it has nodes for every class/function in ``src/``
and edges for inheritance, methods, and calls. It does NOT have nodes for config
*parameter* names or ``G_*`` constants (those are dict keys / module constants, not
symbols). So the grounding this provides is **module/class-level**: given a
FleetPy class name (e.g. a value of ``op_module`` like ``PoolingIRSOnly``), it
returns the class's base class, source file, and representative methods. Parameter
meaning/type/default still comes from the pipe-table via ``core.schema`` — the
reasoner combines both.

Entirely OPTIONAL and degrades to nothing: if no graph is present (``COPILOT_GRAPH_DIR``
unset or the file missing), every function returns ``None``/``False`` and the copilot
behaves exactly as without it. Nothing here is imported at package load by the core,
and it imports only the stdlib + ``core.schema``, so the suite stays env-agnostic.
"""
from __future__ import annotations

import functools
import json
import os
import re
from typing import Dict, List, Optional

# default location of the simulator graph built by the graphify skill (gitignored)
_DEFAULT_GRAPH_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "knowledge_graph", "graphify-out",
)


def _graph_dir() -> str:
    return os.environ.get("COPILOT_GRAPH_DIR", _DEFAULT_GRAPH_DIR)


def _graph_path() -> str:
    return os.path.join(_graph_dir(), "graph.json")


def graph_available() -> bool:
    """True if a readable graph.json exists at the configured location."""
    return os.path.isfile(_graph_path())


@functools.lru_cache(maxsize=1)
def _load() -> Optional[Dict[str, object]]:
    """Load + index the graph once. Returns a dict with ``nodes`` (id->node),
    ``by_label`` (lower label -> [ids]), and ``adj`` (id -> [neighbor ids]).
    ``None`` if no graph or it fails to parse (never raises)."""
    path = _graph_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            g = json.load(fh)
    except Exception:
        return None
    nodes = {n["id"]: n for n in g.get("nodes", []) if "id" in n}
    by_label: Dict[str, List[str]] = {}
    for nid, n in nodes.items():
        lab = str(n.get("label", "")).strip().lower()
        if lab:
            by_label.setdefault(lab, []).append(nid)
    adj: Dict[str, List[str]] = {}
    for e in g.get("edges", g.get("links", [])):
        s, t = e.get("source"), e.get("target")
        if s in nodes and t in nodes:
            adj.setdefault(s, []).append(t)
            adj.setdefault(t, []).append(s)
    return {"nodes": nodes, "by_label": by_label, "adj": adj}


def clear_cache() -> None:
    """Drop the cached graph (e.g. after a rebuild)."""
    _load.cache_clear()


def _class_node_ids(label: str, idx: Dict[str, object]) -> List[str]:
    """Find the class node(s) for a FleetPy class name. Prefers the node whose id
    ends with the doubled class slug (graphify names a class node
    ``<module>_<class>_<class>``), else any label match."""
    want = label.strip().lower()
    nodes = idx["nodes"]
    by_label = idx["by_label"]
    # exact label match first (the class node itself, not its methods)
    exact = [nid for nid in by_label.get(want, [])
             if str(nodes[nid].get("label", "")).lower() == want]
    if exact:
        # the class node has the fewest underscores past its slug; pick the shortest id
        return sorted(exact, key=len)[:1]
    # fall back to substring in id (methods/related), shortest first
    sub = [nid for nid in nodes if want.replace("_", "") in nid.replace("_", "")]
    return sorted(sub, key=len)[:1]


def _summarize_class(nid: str, idx: Dict[str, object]) -> str:
    """A grounded one-paragraph summary of a class node from its graph edges:
    source file, base class, and representative methods."""
    nodes = idx["nodes"]
    adj = idx["adj"]
    node = nodes[nid]
    label = node.get("label", nid)
    src = node.get("source_file", "?")
    neigh = [nodes[x] for x in adj.get(nid, []) if x in nodes]
    # base classes: neighbors whose label looks like a *Base / *Control class and
    # live in a different file (inheritance target)
    bases = sorted({n.get("label") for n in neigh
                    if isinstance(n.get("label"), str)
                    and re.search(r"(Base|Control|Simulation)$", n["label"])
                    and n.get("source_file") != src})
    # methods: neighbor ids that are this class's own members (id starts with nid + '_')
    methods = sorted({n.get("label") for n in neigh
                      if str(n.get("id", "")).startswith(nid + "_")
                      and isinstance(n.get("label"), str)})
    parts = [f"{label} (defined in src/{src})"]
    if bases:
        parts.append("extends " + ", ".join(list(bases)[:3]))
    if methods:
        shown = ", ".join(methods[:8]) + ("…" if len(methods) > 8 else "")
        parts.append(f"key methods: {shown}")
    return "; ".join(parts) + "."


def explain(topic: str) -> Optional[str]:
    """Grounded explanation of a FleetPy class/module name (e.g. a value of
    ``op_module`` like ``PoolingIRSOnly``), from the code graph. ``None`` if no
    graph or the name isn't found."""
    idx = _load()
    if idx is None or not topic:
        return None
    ids = _class_node_ids(topic, idx)
    if not ids:
        return None
    return _summarize_class(ids[0], idx)


def compare(options: List[str]) -> Optional[str]:
    """Grounded comparison of several class options (e.g. fleet-control modules).
    Returns one grounded line per option found; ``None`` if the graph or none of
    the options resolve."""
    idx = _load()
    if idx is None or not options:
        return None
    lines = []
    for opt in options:
        ids = _class_node_ids(opt, idx)
        if ids:
            lines.append(f"- {_summarize_class(ids[0], idx)}")
    return "\n".join(lines) if lines else None


def query(question: str, *, candidates: Optional[List[str]] = None) -> Optional[str]:
    """Best-effort grounding for a free-text question. If ``candidates`` (e.g. a
    param's valid class values) are given, explain/compare those; otherwise scan the
    question for any class label present in the graph. ``None`` if nothing grounds."""
    idx = _load()
    if idx is None or not question:
        return None
    if candidates:
        found = [c for c in candidates if _class_node_ids(c, idx)]
        if len(found) >= 2:
            return compare(found)
        if len(found) == 1:
            return explain(found[0])
    # scan the question text for a class label that exists in the graph
    q = question.lower()
    for lab, ids in idx["by_label"].items():
        if len(lab) >= 5 and lab in q.replace("_", "").replace(" ", "") or lab in q:
            return _summarize_class(sorted(ids, key=len)[0], idx)
    return None
