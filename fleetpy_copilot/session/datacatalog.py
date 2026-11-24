"""datacatalog.py — discover file-backed field values from FleetPy's ``data/`` tree.

Several config fields are backed by files/directories on disk, so their real valid
values are *discoverable* rather than free text:

  - ``network_name``        -> directory names under ``data/networks/``
  - ``demand_name``         -> directory names under ``data/demand/``
  - ``rq_file``             -> CSVs under ``data/demand/{demand}/matched/{network}/``
                               (CONDITIONAL on the chosen demand + network)
  - vehicle types (for ``op_fleet_composition``) -> CSVs under ``data/vehicles/``
  - ``zone_system_name``    -> directory names under ``data/zones/``
  - ``infra_structure_name``-> directory names under ``data/infra/``

The tree is scanned ONCE and cached (it is static for a session). The result is a
plain dict, exposed to the GUI (as selectable options) and to the reasoner context
(so it offers only files that exist). The deterministic validator + dry-run remain
the final authority — this only narrows the *offered* choices to real ones.

Read-only. Never raises on a missing/odd ``data/`` layout — a missing folder just
yields an empty list, so the copilot still works on a partial checkout.
"""
from __future__ import annotations

import functools
import os
from typing import Dict, List

from fleetpy_copilot.core._fleetpy import REPO_ROOT

DATA_DIR = os.path.join(REPO_ROOT, "data")


def _subdirs(path: str) -> List[str]:
    try:
        return sorted(d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d)))
    except OSError:
        return []


def _csv_stems(path: str) -> List[str]:
    """CSV file names (without the .csv) directly under ``path``."""
    try:
        return sorted(f[:-4] for f in os.listdir(path)
                      if f.endswith(".csv") and os.path.isfile(os.path.join(path, f)))
    except OSError:
        return []


def _csv_files(path: str) -> List[str]:
    """CSV file names (WITH extension) directly under ``path`` — rq_file keeps .csv."""
    try:
        return sorted(f for f in os.listdir(path)
                      if f.endswith(".csv") and os.path.isfile(os.path.join(path, f)))
    except OSError:
        return []


def networks() -> List[str]:
    return _subdirs(os.path.join(DATA_DIR, "networks"))


def demands() -> List[str]:
    return _subdirs(os.path.join(DATA_DIR, "demand"))


def vehicle_types() -> List[str]:
    return _csv_stems(os.path.join(DATA_DIR, "vehicles"))


def zone_systems() -> List[str]:
    return _subdirs(os.path.join(DATA_DIR, "zones"))


def infra_structures() -> List[str]:
    return _subdirs(os.path.join(DATA_DIR, "infra"))


def rq_files(demand_name: str, network_name: str) -> List[str]:
    """Request files for a (demand, network) pair: CSVs under
    ``data/demand/{demand}/matched/{network}/``. Empty if either is unset/unknown —
    this is the CONDITIONAL field, only offerable once both are chosen."""
    if not demand_name or not network_name:
        return []
    path = os.path.join(DATA_DIR, "demand", demand_name, "matched", network_name)
    return _csv_files(path)


#: field name -> the scanner that lists its unconditional options. ``rq_file`` is
#: intentionally absent (it is conditional on demand+network — use ``rq_files``).
FIELD_OPTIONS = {
    "network_name": networks,
    "demand_name": demands,
    "zone_system_name": zone_systems,
    "infra_structure_name": infra_structures,
}

#: file-backed fields whose options depend on other, already-chosen fields.
CONDITIONAL_FIELDS = {"rq_file"}


@functools.lru_cache(maxsize=1)
def catalog() -> Dict[str, object]:
    """The static data catalog, scanned once. ``rq_file`` is listed as a per-pair
    map ``{demand: {network: [files]}}`` so the GUI can show the right set and the
    reasoner knows the dependency. Vehicle types are offered for the fleet spec."""
    dmd = demands()
    nets = networks()
    rq_by_pair: Dict[str, Dict[str, List[str]]] = {}
    for d in dmd:
        for n in nets:
            files = rq_files(d, n)
            if files:
                rq_by_pair.setdefault(d, {})[n] = files
    return {
        "network_name": nets,
        "demand_name": dmd,
        "vehicle_types": vehicle_types(),
        "zone_system_name": zone_systems(),
        "infra_structure_name": infra_structures(),
        "rq_file_by_demand_network": rq_by_pair,
    }


def options_for(field: str, confirmed: Dict[str, object]) -> List[str]:
    """The on-disk options to OFFER for ``field`` given the current ``confirmed``
    config. Handles the conditional ``rq_file`` (needs demand+network set); returns
    ``[]`` for fields with no data backing. Deterministic, never raises."""
    if field in FIELD_OPTIONS:
        return FIELD_OPTIONS[field]()
    if field == "rq_file":
        return rq_files(str(confirmed.get("demand_name", "")),
                        str(confirmed.get("network_name", "")))
    return []


def clear_cache() -> None:
    """Drop the cached scan (e.g. if ``data/`` changed on disk between runs)."""
    catalog.cache_clear()
