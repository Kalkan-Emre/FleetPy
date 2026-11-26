"""dataprofile.py — cheap, lazy *descriptions* of the entities in FleetPy's ``data/``.

:mod:`datacatalog` answers *which* data exists (valid filenames to offer). This module
answers *what each one is* — so the copilot can reply to questions like "what is
``example_network``?" or "how do ``example_network`` and ``sumo_example`` differ?".

Design, mirroring :mod:`datacatalog`:
  - **Cheap only.** Row counts via a line count, a CRS string, small transposed CSVs,
    file presence. No ``.npy`` matrix load, no full geojson parse.
  - **Never raises.** A missing/odd layout yields a partial or empty dict, so the
    copilot still works on a partial checkout.
  - **Lazy + cached** per (kind, name) — profiled only when a name is actually asked
    about, not on every turn.

The data root is taken from :data:`datacatalog.DATA_DIR` so there is one source of
truth; ``clear_cache()`` here also clears the catalog so a changed ``data/`` tree is
picked up consistently.
"""
from __future__ import annotations

import functools
import os
from typing import Dict, List, Mapping, Optional

from . import datacatalog

#: entity kinds this module can profile, mapped to their catalog lister.
KINDS = ("network", "demand", "vehicle", "zone", "infra")


def _data_dir() -> str:
    # read through datacatalog so a monkeypatched DATA_DIR (tests) is honoured.
    return datacatalog.DATA_DIR


def _line_count(path: str) -> int:
    """Number of lines in a file, or 0 if unreadable. Cheap, streamed."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _rows(path: str) -> int:
    """CSV data rows = lines minus the header (never negative)."""
    n = _line_count(path)
    return n - 1 if n > 0 else 0


def _read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _network_profile(name: str) -> Dict[str, object]:
    base = os.path.join(_data_dir(), "networks", name, "base")
    if not os.path.isdir(base):
        return {}
    return {
        "kind": "network",
        "name": name,
        "nodes": _rows(os.path.join(base, "nodes.csv")),
        "edges": _rows(os.path.join(base, "edges.csv")),
        "crs": _read_text(os.path.join(base, "crs.info")),
        "has_travel_time_matrix": os.path.isfile(os.path.join(base, "tt_matrix.npy")),
        "has_distance_matrix": os.path.isfile(os.path.join(base, "dis_matrix.npy")),
    }


def _demand_profile(name: str) -> Dict[str, object]:
    root = os.path.join(_data_dir(), "demand", name)
    if not os.path.isdir(root):
        return {}
    matched = os.path.join(root, "matched")
    networks: List[str] = []
    files: List[str] = []
    try:
        networks = sorted(
            d for d in os.listdir(matched)
            if os.path.isdir(os.path.join(matched, d))
        )
    except OSError:
        networks = []
    for net in networks:
        try:
            files.extend(
                f for f in os.listdir(os.path.join(matched, net))
                if f.endswith(".csv")
            )
        except OSError:
            pass
    return {
        "kind": "demand",
        "name": name,
        "matched_networks": networks,
        "request_file_count": len(files),
        "example_request_files": sorted(set(files))[:5],
    }


def _vehicle_profile(name: str) -> Dict[str, object]:
    """Vehicle CSVs are *transposed*: ``key,value`` per line. Parse to a dict."""
    path = os.path.join(_data_dir(), "vehicles", name + ".csv")
    if not os.path.isfile(path):
        return {}
    spec: Dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.rstrip("\n").split(",", 1)
                if len(parts) == 2 and parts[0]:
                    spec[parts[0]] = parts[1]
    except OSError:
        return {}
    return {"kind": "vehicle", "name": name, "spec": spec}


def _zone_profile(name: str) -> Dict[str, object]:
    root = os.path.join(_data_dir(), "zones", name)
    if not os.path.isdir(root):
        return {}
    per_network: List[str] = []
    try:
        per_network = sorted(
            d for d in os.listdir(root)
            if os.path.isdir(os.path.join(root, d))
            and os.path.isfile(os.path.join(root, d, "node_zone_info.csv"))
        )
    except OSError:
        per_network = []
    return {
        "kind": "zone",
        "name": name,
        "zones": _rows(os.path.join(root, "general_information.csv")),
        "networks_with_zone_mapping": per_network,
    }


def _infra_profile(name: str) -> Dict[str, object]:
    root = os.path.join(_data_dir(), "infra", name)
    if not os.path.isdir(root):
        return {}
    per_network: Dict[str, Dict[str, int]] = {}
    try:
        nets = sorted(
            d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))
        )
    except OSError:
        nets = []
    for net in nets:
        ndir = os.path.join(root, net)
        per_network[net] = {
            "depots": _rows(os.path.join(ndir, "depots.csv")),
            "charging_stations": _rows(
                os.path.join(ndir, "public_charging_stations.csv")
            ),
        }
    return {"kind": "infra", "name": name, "per_network": per_network}


_PROFILERS = {
    "network": _network_profile,
    "demand": _demand_profile,
    "vehicle": _vehicle_profile,
    "zone": _zone_profile,
    "infra": _infra_profile,
}


@functools.lru_cache(maxsize=256)
def profile(kind: str, name: str) -> Dict[str, object]:
    """Cheap metadata profile for one entity. Unknown kind or missing entity → ``{}``.
    Never raises; cached per (kind, name)."""
    fn = _PROFILERS.get(kind)
    if fn is None or not name:
        return {}
    return fn(name)


def _known_names() -> Dict[str, List[str]]:
    """Map kind -> existing names, from the authoritative :mod:`datacatalog` scan."""
    cat = datacatalog.catalog()
    return {
        "network": list(cat.get("network_name", [])),
        "demand": list(cat.get("demand_name", [])),
        "vehicle": list(cat.get("vehicle_types", [])),
        "zone": list(cat.get("zone_system_name", [])),
        "infra": list(cat.get("infra_structure_name", [])),
    }


def facts_for_mentions(
    text: str,
    confirmed: Optional[Mapping[str, object]] = None,
    recent: Optional[List[Mapping[str, str]]] = None,
) -> Dict[str, Dict[str, object]]:
    """Profiles for every KNOWN data entity whose name appears in the user text,
    recent messages, or current config. Keyed ``"<kind>:<name>"``.

    Only names that really exist (per :func:`datacatalog.catalog`) are matched, so the
    model is never handed a profile for an invented entity. Returns ``{}`` when nothing
    is mentioned. Deterministic, LLM-free, never raises.
    """
    haystack = text or ""
    for m in recent or []:
        haystack += " " + str(m.get("content", ""))
    if confirmed:
        haystack += " " + " ".join(str(v) for v in confirmed.values())

    out: Dict[str, Dict[str, object]] = {}
    for kind, names in _known_names().items():
        for name in names:
            if name and name in haystack:
                prof = profile(kind, name)
                if prof:
                    out[f"{kind}:{name}"] = prof
    return out


def clear_cache() -> None:
    """Drop cached profiles (and the catalog) if ``data/`` changed on disk."""
    profile.cache_clear()
    datacatalog.clear_cache()
