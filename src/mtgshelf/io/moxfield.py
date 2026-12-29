"""Moxfield collection CSV importer and exporter (13-column format)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from mtgshelf.collection.models import CollectionRow, Finish
from mtgshelf.io.common import (
    CONDITION_TO_LONG,
    ImportRow,
    language_to_display,
    normalize_condition,
    normalize_finish,
    normalize_language,
)

MOXFIELD_HEADERS: tuple[str, ...] = (
    "Count",
    "Tradelist Count",
    "Name",
    "Edition",
    "Condition",
    "Language",
    "Foil",
    "Tags",
    "Last Modified",
    "Collector Number",
    "Alter",
    "Proxy",
    "Purchase Price",
)

_FINISH_TO_MOXFIELD: dict[Finish, str] = {
    "nonfoil": "",
    "foil": "foil",
    "etched": "etched",
}


def parse_moxfield_csv(text: str) -> list[ImportRow]:
    """Parse a Moxfield collection CSV string (13-column or legacy 8-column)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        return []
    fields = {name.strip(): name for name in reader.fieldnames if name is not None}
    for required in ("Count", "Name", "Edition"):
        if required not in fields:
            raise ValueError(f"Moxfield CSV missing required column '{required}'.")

    rows: list[ImportRow] = []
    for line_no, raw in enumerate(reader, start=2):
        name = (raw.get(fields["Name"]) or "").strip()
        if not name:
            continue
        count_raw = (raw.get(fields["Count"]) or "").strip()
        quantity = int(count_raw) if count_raw else 0
        if quantity <= 0:
            continue

        edition = (raw.get(fields["Edition"]) or "").strip().lower() or None
        collector_number = (
            (raw.get(fields["Collector Number"]) or "").strip() or None
            if "Collector Number" in fields
            else None
        )
        condition = normalize_condition(
            raw.get(fields["Condition"]) if "Condition" in fields else None
        )
        language = normalize_language(
            raw.get(fields["Language"]) if "Language" in fields else None
        )
        finish = normalize_finish(raw.get(fields["Foil"]) if "Foil" in fields else None)
        tags = (raw.get(fields["Tags"]) or "").strip() if "Tags" in fields else ""

        rows.append(
            ImportRow(
                line_number=line_no,
                name=name,
                set_code=edition,
                collector_number=collector_number,
                finish=finish,
                quantity=quantity,
                condition=condition,
                language=language,
                location=tags,
            )
        )
    return rows


def export_moxfield_csv(rows: Iterable[CollectionRow]) -> str:
    """Serialize ``CollectionRow`` records to Moxfield's 13-column collection CSV."""
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=list(MOXFIELD_HEADERS),
        quoting=csv.QUOTE_ALL,
        lineterminator="\n",
    )
    writer.writeheader()
    for row in sorted(rows, key=lambda r: r.sort_key()):
        writer.writerow(
            {
                "Count": str(row.quantity),
                "Tradelist Count": "0",
                "Name": row.name,
                "Edition": row.set,
                "Condition": CONDITION_TO_LONG[row.condition],
                "Language": language_to_display(row.language),
                "Foil": _FINISH_TO_MOXFIELD[row.finish],
                "Tags": row.location,
                "Last Modified": row.added_at,
                "Collector Number": row.collector_number,
                "Alter": "False",
                "Proxy": "False",
                "Purchase Price": "",
            }
        )
    return buf.getvalue()
