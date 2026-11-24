"""_env.py — a tiny stdlib ``.env`` loader (no dependency).

The service loads a ``.env`` file at startup so a proxy/API key can persist across
runs without re-exporting it each shell session. Deliberately minimal and
dependency-free (keeps the copilot env-agnostic): ``KEY=value`` lines, ``#``
comments, blank lines, optional surrounding quotes, and a leading ``export``.

Precedence: a variable already set in the real environment WINS over the ``.env``
file (so an inline ``COPILOT_PROVIDER=... python -m fleetpy_copilot`` still overrides
the file). Nothing is logged — values may be secrets.
"""
from __future__ import annotations

import os
from typing import Dict


def parse_env(text: str) -> Dict[str, str]:
    """Parse ``.env`` text into a dict. Pure (no I/O, no os.environ side effects)."""
    out: Dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        # strip a single layer of matching quotes
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[key] = value
    return out


def load_dotenv(path: str = ".env", *, override: bool = False) -> Dict[str, str]:
    """Load ``path`` into ``os.environ`` if it exists. Returns the KEYS applied
    (never the values — they may be secrets).

    By default an existing real-environment variable is NOT overwritten (the shell
    wins over the file); pass ``override=True`` to flip that. Missing file is a
    no-op (returns ``{}``).
    """
    if not os.path.isfile(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        parsed = parse_env(fh.read())
    applied: Dict[str, str] = {}
    for key, value in parsed.items():
        if override or key not in os.environ:
            os.environ[key] = value
            applied[key] = value
    return applied
