"""Compare Commander decks against owned collection by Oracle ID, skipping basic lands."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import normalize_card_name
from mtgshelf.collection.models import CollectionRow
from mtgshelf.decks.models import Deck


class MissingCard(BaseModel):
    """One non-basic card missing from the user's collection for a deck."""

    name: str
    oracle_id: str | None = None
    quantity_needed: int
    quantity_owned: int
    quantity_missing: int
    cheapest_usd: float | None = None
    line_cost_usd: float = 0.0
    is_commander: bool = False


class DeckGapSummary(BaseModel):
    """Deck-level ownership and cost summary for ranking."""

    deck_id: str
    deck_name: str
    source: str
    commanders: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    total_nonbasic_cards: int
    owned_count: int
    missing_count: int
    missing_cost_usd: float
    missing_after_swaps: int
    missing_cards: list[MissingCard] = Field(default_factory=list)


def owned_oracle_counts(
    rows: Iterable[CollectionRow],
    catalog: CardCatalog,
) -> dict[str, int]:
    """Sum owned quantities by Oracle ID so any printing counts toward a deck."""
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        card = catalog.get_by_scryfall_id(row.scryfall_id)
        if card is not None and card.oracle_id:
            counts[card.oracle_id] += row.quantity
        else:
            # Fallback key if a card has no oracle_id in cache.
            counts[f"name:{normalize_card_name(row.name)}"] += row.quantity
    return dict(counts)


def analyze_deck_missing(
    deck: Deck,
    owned_by_oracle: dict[str, int],
    catalog: CardCatalog,
) -> DeckGapSummary:
    """Calculate missing non-basic cards and cheapest-printing USD cost for one deck."""
    needed_by_key: dict[str, dict[str, object]] = {}

    for entry in deck.all_cards():
        if entry.is_basic_land:
            continue
        key = entry.oracle_id or f"name:{normalize_card_name(entry.name)}"
        if key in needed_by_key:
            needed_by_key[key]["qty"] = int(needed_by_key[key]["qty"]) + entry.quantity
            if entry.is_commander:
                needed_by_key[key]["is_commander"] = True
        else:
            needed_by_key[key] = {
                "name": entry.name,
                "oracle_id": entry.oracle_id,
                "qty": entry.quantity,
                "is_commander": entry.is_commander,
            }

    total_nonbasic = 0
    owned_total = 0
    missing_total = 0
    missing_cost = 0.0
    missing_cards: list[MissingCard] = []

    for key, info in needed_by_key.items():
        qty_needed = int(info["qty"])
        qty_owned = min(qty_needed, owned_by_oracle.get(key, 0))
        qty_missing = qty_needed - qty_owned

        total_nonbasic += qty_needed
        owned_total += qty_owned

        if qty_missing > 0:
            oracle_id = info["oracle_id"]
            cheapest = catalog.cheapest_price_usd(str(oracle_id)) if oracle_id is not None else None
            line_cost = round((cheapest or 0.0) * qty_missing, 2)
            missing_total += qty_missing
            missing_cost += line_cost
            missing_cards.append(
                MissingCard(
                    name=str(info["name"]),
                    oracle_id=str(oracle_id) if oracle_id is not None else None,
                    quantity_needed=qty_needed,
                    quantity_owned=qty_owned,
                    quantity_missing=qty_missing,
                    cheapest_usd=cheapest,
                    line_cost_usd=line_cost,
                    is_commander=bool(info["is_commander"]),
                )
            )

    missing_cards.sort(key=lambda m: (not m.is_commander, -(m.cheapest_usd or 0.0), m.name.lower()))

    return DeckGapSummary(
        deck_id=deck.deck_id,
        deck_name=deck.name,
        source=deck.source,
        commanders=[c.name for c in deck.commanders],
        color_identity=deck.color_identity,
        total_nonbasic_cards=total_nonbasic,
        owned_count=owned_total,
        missing_count=missing_total,
        missing_cost_usd=round(missing_cost, 2),
        missing_after_swaps=missing_total,
        missing_cards=missing_cards,
    )


def rank_decks(
    decks: Iterable[Deck],
    owned_by_oracle: dict[str, int],
    catalog: CardCatalog,
) -> list[DeckGapSummary]:
    """Rank decks by fewest missing non-basic cards, then lowest missing cost."""
    summaries = [analyze_deck_missing(deck, owned_by_oracle, catalog) for deck in decks]
    summaries.sort(key=lambda s: (s.missing_count, s.missing_cost_usd, s.deck_name.lower()))
    return summaries
