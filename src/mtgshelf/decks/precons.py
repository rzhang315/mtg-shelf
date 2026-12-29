"""Load MTGJSON v5 Commander preconstructed decklists (offline dir or HTTP sync)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from mtgshelf import __version__
from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting
from mtgshelf.decks.models import Deck, DeckCard, save_deck, slugify_deck_id

MTGJSON_DECK_LIST_URL = "https://mtgjson.com/api/v5/DeckList.json"
MTGJSON_DECK_BASE_URL = "https://mtgjson.com/api/v5/decks"
_COLOR_ORDER = ("W", "U", "B", "R", "G")
_USER_AGENT = f"mtg-shelf/{__version__} (+https://github.com/rzhang315/mtg-shelf)"


def _sort_colors(colors: set[str]) -> list[str]:
    ordered = [c for c in _COLOR_ORDER if c in colors]
    extras = sorted(c for c in colors if c not in _COLOR_ORDER)
    return ordered + extras


def _resolve_mtgjson_card(
    raw_card: dict[str, Any],
    catalog: CardCatalog,
    *,
    is_commander: bool,
) -> tuple[DeckCard, list[str]]:
    identifiers = raw_card.get("identifiers") or {}
    scryfall_id = identifiers.get("scryfallId")
    oracle_id = identifiers.get("scryfallOracleId")
    name = str(raw_card.get("name") or "").strip()
    qty = int(raw_card.get("count") or 1)

    printing: CardPrinting | None = None
    if scryfall_id:
        printing = catalog.get_by_scryfall_id(str(scryfall_id))
    if printing is None and name:
        matches = catalog.find_by_name(name)
        if matches:
            printing = matches[0]

    if printing is not None:
        return (
            DeckCard(
                name=printing.name,
                quantity=qty,
                oracle_id=printing.oracle_id or (str(oracle_id) if oracle_id else None),
                scryfall_id=printing.scryfall_id,
                is_commander=is_commander,
                is_basic_land=printing.is_basic_land,
            ),
            printing.color_identity,
        )

    supertypes = {str(s).lower() for s in (raw_card.get("supertypes") or [])}
    types = {str(t).lower() for t in (raw_card.get("types") or [])}
    is_basic = "basic" in supertypes and "land" in types
    color_identity = [str(c) for c in (raw_card.get("colorIdentity") or [])]

    return (
        DeckCard(
            name=name,
            quantity=qty,
            oracle_id=str(oracle_id) if oracle_id else None,
            scryfall_id=str(scryfall_id) if scryfall_id else None,
            is_commander=is_commander,
            is_basic_land=is_basic,
        ),
        color_identity,
    )


def parse_mtgjson_deck(
    payload: dict[str, Any],
    catalog: CardCatalog,
    *,
    source: str = "mtgjson_precon",
) -> Deck:
    """Convert one MTGJSON v5 deck JSON payload into a normalized ``Deck``."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    name = str(data.get("name") or "Untitled Precon").strip()
    set_code = str(data.get("code") or "").strip().lower()
    release_date = str(data.get("releaseDate") or "").strip()

    commanders: list[DeckCard] = []
    mainboard: list[DeckCard] = []
    cmd_colors: set[str] = set()
    all_colors: set[str] = set()

    for raw_cmd in data.get("commander") or []:
        card, ci = _resolve_mtgjson_card(raw_cmd, catalog, is_commander=True)
        commanders.append(card)
        cmd_colors.update(ci)
        all_colors.update(ci)

    for raw_main in data.get("mainBoard") or []:
        card, ci = _resolve_mtgjson_card(raw_main, catalog, is_commander=False)
        mainboard.append(card)
        all_colors.update(ci)

    deck_slug = slugify_deck_id(f"{set_code}-{name}" if set_code else name)
    return Deck(
        deck_id=deck_slug,
        name=name,
        source=source,
        set_code=set_code,
        release_date=release_date,
        commanders=commanders,
        mainboard=mainboard,
        color_identity=_sort_colors(cmd_colors if commanders else all_colors),
    )


def import_precons_from_dir(
    precon_dir: Path,
    decks_dir: Path,
    catalog: CardCatalog,
    *,
    commander_only: bool = True,
) -> list[Deck]:
    """Load MTGJSON precon ``.json`` files from a local folder into ``decks_dir``."""
    precon_dir = Path(precon_dir).resolve()
    imported: list[Deck] = []
    for path in sorted(precon_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        deck_type = str(data.get("type") or "").strip().lower()
        if commander_only and deck_type and "commander" not in deck_type:
            continue
        deck = parse_mtgjson_deck(payload, catalog)
        save_deck(deck, decks_dir)
        imported.append(deck)
    return imported


def sync_mtgjson_precons(
    decks_dir: Path,
    catalog: CardCatalog,
    *,
    limit: int | None = None,
    client: httpx.Client | None = None,
) -> list[Deck]:
    """Download MTGJSON Commander precon decks and store them under ``decks_dir``."""
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
    own_client = client is None
    http = client or httpx.Client(headers=headers, timeout=60.0, follow_redirects=True)
    try:
        list_resp = http.get(MTGJSON_DECK_LIST_URL, headers=headers)
        list_resp.raise_for_status()
        entries = list_resp.json().get("data") or []

        commander_entries = [
            e
            for e in entries
            if "commander" in str(e.get("type") or "").lower() and e.get("fileName")
        ]
        commander_entries.sort(
            key=lambda e: (str(e.get("releaseDate") or ""), str(e.get("name") or "")),
            reverse=True,
        )
        if limit is not None:
            commander_entries = commander_entries[:limit]

        saved: list[Deck] = []
        for meta in commander_entries:
            file_name = str(meta["fileName"])
            deck_url = f"{MTGJSON_DECK_BASE_URL}/{file_name}.json"
            resp = http.get(deck_url, headers=headers)
            resp.raise_for_status()
            deck = parse_mtgjson_deck(resp.json(), catalog)
            save_deck(deck, decks_dir)
            saved.append(deck)
        return saved
    finally:
        if own_client:
            http.close()
