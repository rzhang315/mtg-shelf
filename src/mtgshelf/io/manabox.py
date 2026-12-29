"""ManaBox collection CSV importer and exporter (17-column format)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.collection.models import CollectionRow, Finish
from mtgshelf.io.common import (
    CONDITION_TO_SNAKE,
    ImportRow,
    normalize_condition,
    normalize_finish,
    normalize_language,
)

MANABOX_HEADERS: tuple[str, ...] = (
    "Binder Name",
    "Binder Type",
    "Name",
    "Set code",
    "Set name",
    "Collector number",
    "Foil",
    "Rarity",
    "Quantity",
    "ManaBox ID",
    "Scryfall ID",
    "Purchase price",
    "Misprint",
    "Altered",
    "Condition",
    "Language",
    "Purchase price currency",
)

_FINISH_TO_MANABOX: dict[Finish, str] = {
    "nonfoil": "normal",
    "foil": "foil",
    "etched": "etched",
}


def parse_manabox_csv(
    text: str,
    *,
    include_non_binders: bool = False,
) -> tuple[list[ImportRow], int]:
    """Parse a ManaBox collection CSV string.

    By default, skips rows whose ``Binder Type`` is not ``binder`` (e.g., ``list``
    or ``deck``) to avoid counting unowned wishlists or duplicating deck cards.
    Returns ``(parsed_rows, skipped_count)``.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if reader.fieldnames is None:
        return [], 0
    fields = {name.strip().lower(): name for name in reader.fieldnames if name is not None}
    for required in ("name", "quantity"):
        if required not in fields:
            raise ValueError(f"ManaBox CSV missing required column '{required}'.")

    rows: list[ImportRow] = []
    skipped = 0
    for line_no, raw in enumerate(reader, start=2):
        binder_type = (
            (raw.get(fields["binder type"]) or "").strip().lower()
            if "binder type" in fields
            else ""
        )
        if not include_non_binders and binder_type and binder_type != "binder":
            skipped += 1
            continue

        name = (raw.get(fields["name"]) or "").strip()
        if not name:
            continue
        qty_raw = (raw.get(fields["quantity"]) or "").strip()
        quantity = int(qty_raw) if qty_raw else 0
        if quantity <= 0:
            continue

        set_code = (
            (raw.get(fields["set code"]) or "").strip().lower() or None
            if "set code" in fields
            else None
        )
        collector_number = (
            (raw.get(fields["collector number"]) or "").strip() or None
            if "collector number" in fields
            else None
        )
        scryfall_id = (
            (raw.get(fields["scryfall id"]) or "").strip() or None
            if "scryfall id" in fields
            else None
        )
        finish = normalize_finish(raw.get(fields["foil"]) if "foil" in fields else None)
        condition = normalize_condition(
            raw.get(fields["condition"]) if "condition" in fields else None
        )
        language = normalize_language(
            raw.get(fields["language"]) if "language" in fields else None
        )
        binder_name = (
            (raw.get(fields["binder name"]) or "").strip()
            if "binder name" in fields
            else ""
        )

        rows.append(
            ImportRow(
                line_number=line_no,
                name=name,
                set_code=set_code,
                collector_number=collector_number,
                scryfall_id=scryfall_id,
                finish=finish,
                quantity=quantity,
                condition=condition,
                language=language,
                location=binder_name,
            )
        )
    return rows, skipped


def export_manabox_csv(
    rows: Iterable[CollectionRow],
    *,
    catalog: CardCatalog | None = None,
) -> str:
    """Serialize ``CollectionRow`` records to ManaBox's 17-column collection CSV."""
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf,
        fieldnames=list(MANABOX_HEADERS),
        lineterminator="\n",
    )
    writer.writeheader()
    for row in sorted(rows, key=lambda r: r.sort_key()):
        set_name = ""
        rarity = ""
        if catalog is not None:
            card = catalog.get_by_scryfall_id(row.scryfall_id)
            if card is not None:
                set_name = card.set_name
                rarity = card.rarity

        writer.writerow(
            {
                "Binder Name": row.location or "Main",
                "Binder Type": "binder",
                "Name": row.name,
                "Set code": row.set.upper(),
                "Set name": set_name,
                "Collector number": row.collector_number,
                "Foil": _FINISH_TO_MANABOX[row.finish],
                "Rarity": rarity,
                "Quantity": str(row.quantity),
                "ManaBox ID": "",
                "Scryfall ID": row.scryfall_id,
                "Purchase price": "",
                "Misprint": "false",
                "Altered": "false",
                "Condition": CONDITION_TO_SNAKE[row.condition],
                "Language": row.language,
                "Purchase price currency": "USD",
            }
        )
    return buf.getvalue()
