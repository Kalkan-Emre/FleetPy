"""ask.py — render missing-parameter asks in human terms.

The plain pipeline surfaces missing mandatory params as a bare list of raw names
(``nr_mod_operators, op_vr_control_func_dict, …``) — opaque to a newcomer and
repeated near-verbatim each turn. This module turns a set of param names into a
readable ask using the schema catalog (friendly label + one-line explanation +
an example or the valid values), and never re-asks a param already set.

Deterministic and LLM-free: it reads :func:`schema.param_catalog` /
:func:`schema.doc_for` / :func:`schema.valid_values_for`. The reasoner decides
*which* params to ask; this module decides *how the ask reads*.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional

from fleetpy_copilot.core import schema
from . import datacatalog


@dataclass
class AskItem:
    """One humanized question about a missing param."""
    name: str
    label: str
    doc: str
    valid_values: List[str]
    example: Optional[str] = None
    options: List[str] = None  # on-disk choices (data/-backed fields); None if n/a

    def __post_init__(self):
        if self.options is None:
            self.options = []

    def to_json(self) -> Dict[str, object]:
        return {"name": self.name, "label": self.label, "doc": self.doc,
                "valid_values": list(self.valid_values), "example": self.example,
                "options": list(self.options)}


# a few friendly examples for common opaque params (purely cosmetic hints)
_EXAMPLES: Dict[str, str] = {
    "fleet_size": "e.g. 5",
    "end_time": "e.g. 7200 (seconds = 2h)",
    "start_time": "e.g. 0",
    "rq_file": "e.g. example_100.csv",
    "op_vr_control_func_dict": 'e.g. {"func_key": "total_distance"}',
}


def _example_for(name: str, valid_values: List[str], options: Optional[List[str]] = None) -> Optional[str]:
    # prefer real on-disk options for file-backed fields
    if options:
        shown = ", ".join(options[:6]) + ("…" if len(options) > 6 else "")
        return "available: " + shown
    if name in _EXAMPLES:
        return _EXAMPLES[name]
    if valid_values:
        return "one of: " + ", ".join(valid_values[:6]) + ("…" if len(valid_values) > 6 else "")
    return None


def humanize_asks(
    params: Iterable[str],
    confirmed: Mapping[str, object],
) -> List[AskItem]:
    """Build readable :class:`AskItem`s for ``params`` not already in ``confirmed``,
    de-duplicated and in a stable order. Unknown names are skipped.

    For file-backed fields (``network_name``/``demand_name``/``rq_file``/…) the real
    on-disk options from :mod:`datacatalog` are attached and used as the example, so
    the user picks an existing file rather than typing a name blind. ``rq_file`` is
    conditional — its options are empty until demand+network are set."""
    seen = set()
    items: List[AskItem] = []
    for name in params:
        if name in confirmed or name in seen or not schema.is_known_param(name):
            continue
        seen.add(name)
        vals = schema.valid_values_for(name)
        options = datacatalog.options_for(name, dict(confirmed))
        items.append(AskItem(
            name=name,
            label=schema.humanize(name),
            doc=schema.doc_for(name),
            valid_values=vals,
            example=_example_for(name, vals, options),
            options=options,
        ))
    return items


def render_ask_text(items: List[AskItem]) -> str:
    """A plain fallback ask for the chat thread, used only when the reasoner did not
    author a message. Empty -> ''. Avoids em dashes so it does not read as generated."""
    if not items:
        return ""
    lead = "A few more details would let me build this. You can give any or all:"
    lines = []
    for it in items:
        bit = f"• {it.label}"
        if it.doc:
            bit += f": {it.doc}"
        if it.example:
            bit += f" ({it.example})"
        lines.append(bit)
    return lead + "\n" + "\n".join(lines)
