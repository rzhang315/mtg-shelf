"""Moxfield deck text format (`1 Abrade (VOW) 139 *F*`) importer and exporter."""

from __future__ import annotations

import re
from collections.abc import Iterable

from mtgshelf.collection.models import CollectionRow, Finish
from mtgshelf.io.common import ImportRow, normalize_finish

_SECTION_HEADERS = {
    "commander",
    "deck",
    "mainboard",
    "sideboard",
    "maybeboard",
    "companion",
    "considering",
    "about",
}

_MOXFIELD_TEXT_RE = re.compile(
    r"^\s*(?P<qty>\d+)x?\s+(?P<name>.+?)"
    r"(?:\s+\((?P<set>[A-Za-z0-9]{2,6})\)\s+(?P<number>[A-Za-z0-9★†-]+))?"
    r"(?:\s+(?P<finish>\*[FEfe]\*))?\s*$"
)

_FINISH_SUFFIX: dict[Finish, str] = {
    "nonfoil": "",
    "foil": " *F*",
    "etched": " *E*",
}


def parse_deck_text(text: str, *, location: str = "") -> list[ImportRow]:
    """Parse Moxfield / MTGO plain-text card lists.

    Supports exact Moxfield deck export lines such as:
    - ``1 Obeka, Brute Chronologist (CMR) 289``
    - ``1 Abrade (VOW) 139 *F*``
    - ``1 Command Tower (CMR) 350a *E*``
    - ``9 Island (TLA) 283``
    - ``1 Sol Ring`` (name-only; resolved as ``name_only`` unless printing given)
    """
    rows: list[ImportRow] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("#"):
            continue
        header_token = stripped.rstrip(":").lower()
        if header_token in _SECTION_HEADERS:
            continue

        match = _MOXFIELD_TEXT_RE.match(stripped)
        if not match:
            raise ValueError(f"Could not parse deck text line {line_no}: '{raw_line}'")

        qty = int(match.group("qty"))
        if qty <= 0:
            continue

        name = match.group("name").strip()
        set_code = match.group("set").lower() if match.group("set") else None
        collector_number = match.group("number").strip() if match.group("number") else None
        finish = normalize_finish(match.group("finish"))

        rows.append(
            ImportRow(
                line_number=line_no,
                name=name,
                set_code=set_code,
                collector_number=collector_number,
                finish=finish,
                quantity=qty,
                condition="NM",
                language="en",
                location=location,
            )
        )
    return rows


def export_moxfield_text(rows: Iterable[CollectionRow]) -> str:
    """Serialize ``CollectionRow`` entries in exact Moxfield deck text format."""
    lines: list[str] = []
    for row in sorted(rows, key=lambda r: r.sort_key()):
        suffix = _FINISH_SUFFIX[row.finish]
        lines.append(
            f"{row.quantity} {row.name} ({row.set.upper()}) {row.collector_number}{suffix}"
        )
    return ("\n".join(lines) + "\n") if lines else ""
