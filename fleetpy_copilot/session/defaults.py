"""defaults.py — curated, newcomer-safe default values for low-stakes params.

The copilot exists to lower FleetPy's ~200-param barrier. Several *mandatory* params
have no schema default (they come back as empty strings from FleetPy), so the plain
pipeline asks the newcomer to supply them — e.g. ``random_seed``,
``user_max_decision_time``, ``nr_mod_operators``. Those are low-stakes: a sensible
value lets the design reach "runnable" without a detour, and the user can always
override (the value is provenance-tagged ``agent_default`` and shown in the config
panel).

This map is deliberately CONSERVATIVE. It holds only params where a default is
safe for a newcomer and does NOT shape the study's meaning. **Study-shaping params
are never defaulted** — fleet size, network, demand, operator module, simulation
environment, start/end time all stay things the user (or the extractor from the
user's request) must choose. The reasoner decides *which* of these to propose each
turn; this module only says what a safe value would be.
"""
from __future__ import annotations

from typing import Dict, Iterable, Mapping

from fleetpy_copilot.core import schema

#: param -> newcomer-safe default. Only low-stakes, non-study-shaping params.
SMART_DEFAULTS: Dict[str, object] = {
    "random_seed": 0,              # reproducible; any fixed seed is fine for a first run
    "user_max_decision_time": 0,   # immediate-decision default (no user deliberation window)
    "nr_mod_operators": 1,         # single MoD operator — the common case
    "route_output_flag": True,     # emit routes (useful output, harmless)
    "replay_flag": True,           # deterministic replay of the demand
    "op_const_boarding_time": 0,   # no fixed boarding delay unless the user wants one
    "op_add_boarding_time": 0,
}

#: params that must NEVER be auto-defaulted — they define what the study *is*.
STUDY_SHAPING: frozenset = frozenset({
    "sim_env", "op_module", "network_type", "network_name", "demand_name",
    "rq_file", "rq_type", "start_time", "end_time", "op_fleet_composition",
    "scenario_name",
})


def smart_default_for(param: str) -> object:
    """The curated default for ``param``, or ``None`` if there is no safe one.

    Named distinctly from :func:`fleetpy_copilot.core.schema.default_for` (FleetPy's
    own schema default) — this is the newcomer-safe curated default, a different map.
    """
    return SMART_DEFAULTS.get(param)


def has_default(param: str) -> bool:
    return param in SMART_DEFAULTS


def proposable_defaults(missing: Iterable[str], confirmed: Mapping[str, object]) -> Dict[str, object]:
    """Of the still-``missing`` mandatory params, the subset that have a safe default
    and are not already set and are not study-shaping. Returns ``{param: value}``.

    This is the deterministic backstop; the reasoner may propose a subset of it (it
    sees the user's intent and might, say, leave ``random_seed`` to the user for a
    reproducibility study). The controller applies whatever is proposed via the one
    ``apply_mutation`` write path with ``source="agent_default"``.
    """
    out: Dict[str, object] = {}
    for p in missing:
        if p in STUDY_SHAPING:
            continue
        if p in confirmed:
            continue
        if has_default(p) and schema.is_known_param(p):
            out[p] = SMART_DEFAULTS[p]
    return out
