"""Shared normalization and catalog resolution for collection importers/exporters."""

from __future__ import annotations

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog, MatchStatus
from mtgshelf.cards.models import CardPrinting
from mtgshelf.collection.models import Condition, Finish
from mtgshelf.collection.store import PendingAddition

_CONDITION_ALIASES: dict[str, Condition] = {
    "nm": "NM",
    "near mint": "NM",
    "near_mint": "NM",
    "mint": "NM",
    "m": "NM",
    "lp": "LP",
    "lightly played": "LP",
    "lightly_played": "LP",
    "light play": "LP",
    "sp": "LP",
    "slightly played": "LP",
    "mp": "MP",
    "moderately played": "MP",
    "moderately_played": "MP",
    "moderate play": "MP",
    "hp": "HP",
    "heavily played": "HP",
    "heavily_played": "HP",
    "heavy play": "HP",
    "dmg": "DMG",
    "damaged": "DMG",
    "d": "DMG",
    "poor": "DMG",
}

CONDITION_TO_LONG: dict[Condition, str] = {
    "NM": "Near Mint",
    "LP": "Lightly Played",
    "MP": "Moderately Played",
    "HP": "Heavily Played",
    "DMG": "Damaged",
}

CONDITION_TO_SNAKE: dict[Condition, str] = {
    "NM": "near_mint",
    "LP": "lightly_played",
    "MP": "moderately_played",
    "HP": "heavily_played",
    "DMG": "damaged",
}

_FINISH_ALIASES: dict[str, Finish] = {
    "": "nonfoil",
    "normal": "nonfoil",
    "nonfoil": "nonfoil",
    "non-foil": "nonfoil",
    "regular": "nonfoil",
    "false": "nonfoil",
    "0": "nonfoil",
    "foil": "foil",
    "true": "foil",
    "1": "foil",
    "*f*": "foil",
    "etched": "etched",
    "etched foil": "etched",
    "foil etched": "etched",
    "*e*": "etched",
}

_LANGUAGE_ALIASES: dict[str, str] = {
    "english": "en",
    "en": "en",
    "spanish": "es",
    "es": "es",
    "french": "fr",
    "fr": "fr",
    "german": "de",
    "de": "de",
    "italian": "it",
    "it": "it",
    "portuguese": "pt",
    "pt": "pt",
    "japanese": "ja",
    "ja": "ja",
    "jp": "ja",
    "korean": "ko",
    "ko": "ko",
    "russian": "ru",
    "ru": "ru",
    "simplified chinese": "zhs",
    "chinese simplified": "zhs",
    "zhs": "zhs",
    "traditional chinese": "zht",
    "chinese traditional": "zht",
    "zht": "zht",
    "phyrexian": "ph",
    "ph": "ph",
}

LANGUAGE_TO_LONG: dict[str, str] = {
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "ja": "Japanese",
    "ko": "Korean",
    "ru": "Russian",
    "zhs": "Simplified Chinese",
    "zht": "Traditional Chinese",
    "ph": "Phyrexian",
}


def normalize_condition(raw: str | None) -> Condition:
    """Normalize condition text to NM/LP/MP/HP/DMG (default NM)."""
    if not raw or not raw.strip():
        return "NM"
    key = raw.strip().lower()
    if key in _CONDITION_ALIASES:
        return _CONDITION_ALIASES[key]
    raise ValueError(f"Unsupported card condition: '{raw}'")


def normalize_finish(raw: str | None) -> Finish:
    """Normalize finish/foil column text to nonfoil/foil/etched."""
    key = (raw or "").strip().lower()
    if key in _FINISH_ALIASES:
        return _FINISH_ALIASES[key]
    raise ValueError(f"Unsupported card finish: '{raw}'")


def normalize_language(raw: str | None) -> str:
    """Normalize language name or code to Scryfall lowercase code (default en)."""
    if not raw or not raw.strip():
        return "en"
    key = raw.strip().lower()
    return _LANGUAGE_ALIASES.get(key, key)


def language_to_display(code: str) -> str:
    """Return Moxfield-style display language name for a lowercase code."""
    return LANGUAGE_TO_LONG.get(code.strip().lower(), code.strip())


class ImportRow(BaseModel):
    """One parsed row from an external CSV or text list before Scryfall resolution."""

    line_number: int
    name: str
    set_code: str | None = None
    collector_number: str | None = None
    scryfall_id: str | None = None
    finish: Finish = "nonfoil"
    quantity: int = Field(gt=0)
    condition: Condition = "NM"
    language: str = "en"
    location: str = ""


class UnresolvedImportRow(BaseModel):
    """An imported row that could not be uniquely resolved without guessing."""

    row: ImportRow
    status: MatchStatus
    reason: str
    candidates: list[CardPrinting] = Field(default_factory=list)


class ImportBatchPlan(BaseModel):
    """Result of resolving parsed import rows against ``cards.sqlite``."""

    resolved: list[PendingAddition] = Field(default_factory=list)
    unresolved: list[UnresolvedImportRow] = Field(default_factory=list)
    skipped_rows: int = 0


def resolve_import_rows(
    rows: list[ImportRow],
    catalog: CardCatalog,
    *,
    location_override: str | None = None,
    skipped_rows: int = 0,
) -> ImportBatchPlan:
    """Resolve parsed ``ImportRow`` entries strictly against local ``cards.sqlite``."""
    resolved: list[PendingAddition] = []
    unresolved: list[UnresolvedImportRow] = []

    for row in rows:
        location = (
            location_override.strip()
            if location_override is not None
            else row.location.strip()
        )
        card: CardPrinting | None = None

        if row.scryfall_id:
            card = catalog.get_by_scryfall_id(row.scryfall_id)

        if card is not None:
            resolved.append(
                PendingAddition(
                    scryfall_id=card.scryfall_id,
                    name=card.name,
                    set=card.set_code,
                    collector_number=card.collector_number,
                    finish=row.finish,
                    quantity=row.quantity,
                    condition=row.condition,
                    language=row.language,
                    location=location,
                )
            )
            continue

        lookup = catalog.resolve_printing(
            set_code=row.set_code,
            collector_number=row.collector_number,
            name=row.name,
        )
        if lookup.status == "exact" and lookup.card is not None:
            resolved.append(
                PendingAddition(
                    scryfall_id=lookup.card.scryfall_id,
                    name=lookup.card.name,
                    set=lookup.card.set_code,
                    collector_number=lookup.card.collector_number,
                    finish=row.finish,
                    quantity=row.quantity,
                    condition=row.condition,
                    language=row.language,
                    location=location,
                )
            )
        else:
            unresolved.append(
                UnresolvedImportRow(
                    row=row,
                    status=lookup.status,
                    reason=lookup.reason,
                    candidates=lookup.candidates,
                )
            )

    return ImportBatchPlan(
        resolved=resolved,
        unresolved=unresolved,
        skipped_rows=skipped_rows,
    )
