"""schema.py — the closed vocabulary, derived live from FleetPy.

Nothing here is hand-maintained. Valid parameter names come from
``Input_Parameters.md`` (parsed by FleetPy's own ``scenario_creator``); valid
module values come from FleetPy's registry loaders. Because the vocabulary is a
closed set read from the simulator itself, it can never drift, and a parameter
or module value that FleetPy does not know is simply not a member of these sets.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Dict, List, Optional

from . import _fleetpy as _fp

#: every valid parameter name (the closed name vocabulary)
VALID_PARAM_NAMES: frozenset = frozenset(_fp.parameter_types.keys())

#: the parameters that select a module (and therefore have an enum of valid values)
MODULE_PARAMS: frozenset = frozenset(_fp.MODULE_PARAM_TO_DICT_LOAD.keys())


@lru_cache(maxsize=1)
def module_enums() -> Dict[str, List[str]]:
    """Map each module-selecting parameter (e.g. ``op_module``) to the sorted
    list of valid string keys, loaded live from FleetPy's registry functions."""
    enums: Dict[str, List[str]] = {}
    for param, loader in _fp.MODULE_PARAM_TO_DICT_LOAD.items():
        enums[param] = sorted(loader().keys())
    return enums


def valid_values_for(param: str) -> List[str]:
    """Valid values for a module-selecting parameter; ``[]`` if ``param`` is not
    module-selecting (i.e. free-valued)."""
    return module_enums().get(param, [])


def is_known_param(name: str) -> bool:
    return name in VALID_PARAM_NAMES


def default_for(name: str) -> Optional[object]:
    return _fp.parameter_defaults.get(name)


def doc_for(name: str) -> str:
    return _fp.parameter_docs.get(name, "")


def type_for(name: str) -> str:
    """Declared Type-column string for a param (``""`` if blank/unknown)."""
    return _fp.parameter_types.get(name, "") or ""


# --- human-readable labels + a browsable catalog (for the "See configs" UI) ----
#
# Raw parameter names (e.g. ``op_max_wait_time``) must never be shown in the UI.
# :func:`humanize` turns a name into a clean label ("Operator max wait time") with
# a deterministic token rule plus a small override table for acronyms, units, and
# domain prefixes that would otherwise humanize badly. The table is intentionally
# tiny — tokens, not 201 per-param hand labels — so it survives schema changes.

#: leading-token/prefix expansions (applied to the first token of a name)
_PREFIX_WORDS: Dict[str, str] = {
    "op": "Operator", "nr": "Number of", "rq": "Request", "ch": "Charging",
    "bp": "Boarding point", "rl": "RL", "sim": "Simulation",
}

#: whole-token replacements applied to every token (acronyms, abbreviations, units)
_TOKEN_WORDS: Dict[str, str] = {
    "soc": "SOC", "vot": "VoT", "mod": "MoD", "id": "ID", "ids": "IDs",
    "url": "URL", "csv": "CSV", "gtfs": "GTFS", "vr": "vehicle-routing",
    "func": "function", "dict": "", "nr": "number of", "max": "max",
    "min": "min", "avg": "average", "init": "initial", "repo": "repository",
    "config": "config", "dir": "directory", "db": "database",
    "ttmatrix": "travel-time-matrix", "zonal": "zonal", "fc": "fleet-control",
}

#: curated whole-name labels where the token rule is too clumsy to read well
_NAME_OVERRIDES: Dict[str, str] = {
    "op_module": "Operator fleet-control module",
    "sim_env": "Simulation environment",
    "rq_file": "Request (demand) file",
    "rq_type": "Request type",
    "nr_mod_operators": "Number of MoD operators",
    "network_type": "Network type",
    "network_name": "Network name",
    "demand_name": "Demand name",
    "scenario_name": "Scenario name",
    "study_name": "Study name",
    "start_time": "Simulation start time",
    "end_time": "Simulation end time",
    "time_step": "Simulation time step",
    "random_seed": "Random seed",
}

#: group a param belongs to, by leading token — keeps a 201-row list navigable
_GROUP_BY_PREFIX: Dict[str, str] = {
    "op": "Operator / fleet control", "network": "Network", "demand": "Demand",
    "rq": "Requests / demand", "sim": "Simulation", "start": "Simulation",
    "end": "Simulation", "time": "Simulation", "ch": "Charging",
    "bp": "Boarding points", "rl": "Reinforcement learning", "nr": "Core / scenario",
    "study": "Core / scenario", "scenario": "Core / scenario", "random": "Core / scenario",
    "log": "Core / scenario", "zonal": "Zoning", "forecast": "Forecasting",
    "aimsun": "Co-simulation (Aimsun/SUMO)", "sumo": "Co-simulation (Aimsun/SUMO)",
}


def humanize(name: str) -> str:
    """Turn a raw parameter name into a clean, human-readable label.

    Never surfaces the raw snake_case name. Uses a whole-name override when one
    exists, else expands the leading domain token and applies per-token acronym/unit
    fixes, e.g. ``op_max_wait_time`` -> "Operator max wait time",
    ``demand_name`` -> "Demand name".
    """
    if name in _NAME_OVERRIDES:
        return _NAME_OVERRIDES[name]
    tokens = name.split("_")
    out: List[str] = []
    for i, tok in enumerate(tokens):
        if i == 0 and tok in _PREFIX_WORDS:
            out.append(_PREFIX_WORDS[tok])
            continue
        word = _TOKEN_WORDS.get(tok, tok)
        if word == "":  # dropped filler token (e.g. trailing "dict")
            continue
        out.append(word)
    if not out:
        out = [name]
    label = " ".join(out).strip()
    return label[:1].upper() + label[1:]


def group_for(name: str) -> str:
    """A section label for grouping the catalog; falls back to "Other"."""
    head = name.split("_", 1)[0]
    return _GROUP_BY_PREFIX.get(head, "Other")


def param_catalog() -> List[Dict[str, object]]:
    """The full browsable catalog of every known parameter, for the "See configs"
    panel. One entry per name with a clean label, type, default, explanation,
    group, and (for module params) the valid values. Sorted by group then label.

    ``doc`` is ``""`` for the ~two-thirds of params FleetPy does not document; the
    UI shows those with an explicit "no description" note rather than hiding them.
    """
    entries: List[Dict[str, object]] = []
    for name in VALID_PARAM_NAMES:
        default = default_for(name)
        entries.append({
            "name": name,
            "label": humanize(name),
            "type": type_for(name),
            "default": default,
            "doc": doc_for(name),
            "group": group_for(name),
            "is_module": name in MODULE_PARAMS,
            "valid_values": valid_values_for(name),
        })
    entries.sort(key=lambda e: (e["group"], e["label"]))
    return entries
