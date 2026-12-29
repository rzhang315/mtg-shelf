"""Parse pasted or exported text decklists into normalized Deck JSON."""

from __future__ import annotations

import re

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting, normalize_card_name
from mtgshelf.decks.models import Deck, DeckCard, slugify_deck_id

_COLOR_ORDER = ("W", "U", "B", "R", "G")
_DECK_LINE_RE = re.compile(
    r"^\s*(?P<qty>\d+)x?\s+(?P<name>.+?)"
    r"(?:\s+\((?P<set>[A-Za-z0-9]{2,6})\)\s+(?P<number>[A-Za-z0-9★†-]+))?"
    r"(?:\s+\*[FEfe]\*)?\s*$"
)
_IGNORED_SECTIONS = {"sideboard", "maybeboard", "considering", "about"}


def _sort_colors(colors: set[str]) -> list[str]:
    ordered = [c for c in _COLOR_ORDER if c in colors]
    extras = sorted(c for c in colors if c not in _COLOR_ORDER)
    return ordered + extras


def _resolve_deck_card_printing(
    catalog: CardCatalog,
    *,
    name: str,
    set_code: str | None = None,
    collector_number: str | None = None,
) -> CardPrinting | None:
    if set_code and collector_number:
        exact = catalog.resolve_printing(
            set_code=set_code,
            collector_number=collector_number,
            name=name,
        )
        if exact.card is not None:
            return exact.card
    by_name = catalog.find_by_name(name)
    if by_name:
        return by_name[0]
    return None


def ingest_deck_text(
    text: str,
    *,
    name: str,
    catalog: CardCatalog,
    commander_names: list[str] | None = None,
    source: str = "pasted",
    deck_id: str | None = None,
) -> Deck:
    """Parse a pasted text decklist and resolve each card's Oracle ID via ``catalog``."""
    section = "deck"
    commander_targets = {normalize_card_name(c) for c in (commander_names or []) if c.strip()}

    commanders: list[DeckCard] = []
    mainboard: list[DeckCard] = []
    commander_colors: set[str] = set()
    deck_colors: set[str] = set()

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("#"):
            continue

        header = stripped.rstrip(":").lower()
        if header in ("commander", "commanders"):
            section = "commander"
            continue
        if header in ("deck", "mainboard", "main"):
            section = "deck"
            continue
        if header in _IGNORED_SECTIONS:
            section = "ignored"
            continue
        if section == "ignored":
            continue

        match = _DECK_LINE_RE.match(stripped)
        if not match:
            raise ValueError(f"Could not parse decklist line {line_no}: '{raw_line}'")

        qty = int(match.group("qty"))
        if qty <= 0:
            continue
        raw_name = match.group("name").strip()
        set_code = match.group("set").lower() if match.group("set") else None
        number = match.group("number").strip() if match.group("number") else None

        printing = _resolve_deck_card_printing(
            catalog,
            name=raw_name,
            set_code=set_code,
            collector_number=number,
        )

        card_name = printing.name if printing is not None else raw_name
        norm_name = normalize_card_name(card_name)
        norm_raw = normalize_card_name(raw_name)
        is_cmd = (
            section == "commander"
            or norm_name in commander_targets
            or norm_raw in commander_targets
        )

        entry = DeckCard(
            name=card_name,
            quantity=qty,
            oracle_id=printing.oracle_id if printing is not None else None,
            scryfall_id=printing.scryfall_id if printing is not None else None,
            is_commander=is_cmd,
            is_basic_land=printing.is_basic_land if printing is not None else False,
        )

        if printing is not None:
            deck_colors.update(printing.color_identity)
            if is_cmd:
                commander_colors.update(printing.color_identity)

        if is_cmd:
            commanders.append(entry)
        else:
            mainboard.append(entry)

    # If no explicit Commander section or --commander flag was given, check whether
    # the first card of a 100-card list is a Legendary Creature / Planeswalker
    # (Moxfield's default text export places the commander on line 1).
    total_qty = sum(c.quantity for c in mainboard)
    if not commanders and mainboard and total_qty == 100:
        first = mainboard[0]
        first_printing = (
            catalog.get_by_scryfall_id(first.scryfall_id) if first.scryfall_id else None
        )
        if first_printing and "legendary" in first_printing.type_line.lower():
            cmd = mainboard.pop(0).model_copy(update={"is_commander": True})
            commanders.append(cmd)
            commander_colors.update(first_printing.color_identity)

    identity = _sort_colors(commander_colors if commanders else deck_colors)
    return Deck(
        deck_id=deck_id or slugify_deck_id(name),
        name=name.strip(),
        source=source,
        commanders=commanders,
        mainboard=mainboard,
        color_identity=identity,
    )
