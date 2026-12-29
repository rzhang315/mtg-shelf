"""Archidekt collection CSV importer and exporter."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.collection.models import CollectionRow, Finish
from mtgshelf.io.common import (
    ImportRow,
    language_to_display,
    normalize_condition,
    normalize_finish,
    normalize_language,
)

ARCHIDEKT_HEADERS: tuple[str, ...] = (
    "Quantity",
    "Name",
    "Finish",
    "Condition",
    "Date Added",
    "Language",
    "Purchase Price",
    "Tags",
    "Edition Name",
    "Edition Code",
    "Multiverse Id",
    "Scryfall ID",
    "Collector Number",
)

_FINISH_TO_ARCHIDEKT: dict[Finish, str] = {
    "nonfoil": "Normal",
    "foil": "Foil",
    "etched": "Etched",
}


def _first_present(fields: dict[str, str], *candidates: str) -> str | None:
    for name in candidates:
        if name in fields:
            return fields[name]
    return None


def parse_archidekt_csv(text: str) -> list[ImportRow]:
    """Parse an Archidekt collection CSV export."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        return []
    fields = {name.strip().lower(): name for name in reader.fieldnames if name is not None}

    qty_col = _first_present(fields, "quantity", "count")
    name_col = _first_present(fields, "name", "card name")
    if not qty_col or not name_col:
        raise ValueError("Archidekt CSV missing required 'Quantity' or 'Name' column.")

    set_col = _first_present(fields, "edition code", "edition", "set code", "set")
    num_col = _first_present(fields, "collector number", "number")
    id_col = _first_present(fields, "scryfall id", "scryfall_id")
    finish_col = _first_present(fields, "finish", "foil")
    cond_col = _first_present(fields, "condition")
    lang_col = _first_present(fields, "language")
    tags_col = _first_present(fields, "tags", "folder", "location")

    rows: list[ImportRow] = []
    for line_no, raw in enumerate(reader, start=2):
        name = (raw.get(name_col) or "").strip()
        if not name:
            continue
        qty_raw = (raw.get(qty_col) or "").strip()
        quantity = int(qty_raw) if qty_raw else 0
        if quantity <= 0:
            continue

        rows.append(
            ImportRow(
                line_number=line_no,
                name=name,
                set_code=(raw.get(set_col) or "").strip().lower() or None if set_col else None,
                collector_number=(raw.get(num_col) or "").strip() or None if num_col else None,
                scryfall_id=(raw.get(id_col) or "").strip() or None if id_col else None,
                finish=normalize_finish(raw.get(finish_col) if finish_col else None),
                condition=normalize_condition(raw.get(cond_col) if cond_col else None),
                language=normalize_language(raw.get(lang_col) if lang_col else None),
                quantity=quantity,
                location=(raw.get(tags_col) or "").strip() if tags_col else "",
            )
        )
    return rows


def export_archidekt_csv(
    rows: Iterable[CollectionRow],
    *,
    catalog: CardCatalog | None = None,
) -> str:
    """Serialize ``CollectionRow`` records to an Archidekt-compatible CSV."""
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=list(ARCHIDEKT_HEADERS),
        lineterminator="\n",
    )
    writer.writeheader()
    for row in sorted(rows, key=lambda r: r.sort_key()):
        edition_name = ""
        if catalog is not None:
            card = catalog.get_by_scryfall_id(row.scryfall_id)
            if card is not None:
                edition_name = card.set_name

        writer.writerow(
            {
                "Quantity": str(row.quantity),
                "Name": row.name,
                "Finish": _FINISH_TO_ARCHIDEKT[row.finish],
                "Condition": row.condition,
                "Date Added": row.added_at,
                "Language": language_to_display(row.language),
                "Purchase Price": "",
                "Tags": row.location,
                "Edition Name": edition_name,
                "Edition Code": row.set,
                "Multiverse Id": "",
                "Scryfall ID": row.scryfall_id,
                "Collector Number": row.collector_number,
            }
        )
    return buf.getvalue()
