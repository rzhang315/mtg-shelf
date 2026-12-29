"""Score and rank owned legal Commander replacements for missing deck cards."""

from __future__ import annotations

import math

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting
from mtgshelf.collection.models import CollectionRow
from mtgshelf.decks.models import Deck
from mtgshelf.recommend.missing import (
    DeckGapSummary,
    MissingCard,
    analyze_deck_missing,
    owned_oracle_counts,
)
from mtgshelf.recommend.roles import (
    RecommendConfig,
    RoleResolver,
    SwapWeights,
    primary_card_types,
)


class SwapSuggestion(BaseModel):
    """One ranked owned replacement candidate for a missing card."""

    scryfall_id: str
    oracle_id: str | None = None
    name: str
    set_code: str
    collector_number: str
    cmc: float
    type_line: str
    score: float
    shared_tags: list[str] = Field(default_factory=list)
    price_usd: float | None = None


class MissingCardWithSwaps(BaseModel):
    """A missing deck card paired with up to N owned legal Commander swaps."""

    missing: MissingCard
    roles: list[str] = Field(default_factory=list)
    swaps: list[SwapSuggestion] = Field(default_factory=list)


class DeckGapsReport(BaseModel):
    """Full gap report for one deck, including owned swaps and missing_after_swaps."""

    summary: DeckGapSummary
    items: list[MissingCardWithSwaps] = Field(default_factory=list)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _popularity_closeness(rank_a: int | None, rank_b: int | None) -> float:
    """Compare EDHREC ranks on a log scale mapped cleanly to [0.0, 1.0]."""
    if rank_a is None or rank_b is None or rank_a <= 0 or rank_b <= 0:
        return 0.5
    diff = abs(math.log10(rank_a) - math.log10(rank_b))
    # 0 orders of magnitude apart -> 1.0; >= 3 orders of magnitude apart -> 0.0.
    return max(0.0, 1.0 - diff / 3.0)


def score_swap(
    missing_card: CardPrinting,
    candidate: CardPrinting,
    *,
    missing_tags: set[str],
    candidate_tags: set[str],
    weights: SwapWeights | None = None,
) -> float:
    """Score how well ``candidate`` replaces ``missing_card`` using the spec formula."""
    w = weights or SwapWeights()

    role_overlap = _jaccard(missing_tags, candidate_tags)
    mana_closeness = max(0.0, 1.0 - abs(missing_card.cmc - candidate.cmc) / 3.0)
    type_overlap = _jaccard(
        primary_card_types(missing_card.type_line),
        primary_card_types(candidate.type_line),
    )
    pop_closeness = _popularity_closeness(missing_card.edhrec_rank, candidate.edhrec_rank)

    total = (
        w.role_tag_overlap * role_overlap
        + w.mana_value_closeness * mana_closeness
        + w.same_card_type * type_overlap
        + w.popularity_closeness * pop_closeness
    )
    return round(total, 4)


def owned_unique_printings(
    rows: list[CollectionRow],
    catalog: CardCatalog,
) -> dict[str, CardPrinting]:
    """Return one representative ``CardPrinting`` per owned Oracle ID."""
    owned: dict[str, CardPrinting] = {}
    for row in rows:
        card = catalog.get_by_scryfall_id(row.scryfall_id)
        if card is None:
            continue
        key = card.oracle_id or card.scryfall_id
        if key not in owned:
            owned[key] = card
    return owned


def is_legal_swap_candidate(
    candidate: CardPrinting,
    *,
    missing_card: CardPrinting,
    commander_identity: set[str],
    deck_oracle_ids: set[str],
) -> bool:
    """Enforce hard Commander swap eligibility rules."""
    if candidate.commander_legality != "legal":
        return False
    if candidate.oracle_id and candidate.oracle_id in deck_oracle_ids:
        return False
    if not set(candidate.color_identity).issubset(commander_identity):
        return False
    if candidate.is_basic_land and not missing_card.is_basic_land:
        return False
    missing_types = primary_card_types(missing_card.type_line)
    cand_types = primary_card_types(candidate.type_line)
    # Keep land slots swapping for lands and non-land slots swapping for non-lands
    # (MDFCs with both Spell // Land qualify for either).
    missing_is_pure_land = missing_types == {"land"}
    cand_is_pure_land = cand_types == {"land"}
    if missing_is_pure_land != cand_is_pure_land:
        return False
    return True


def find_swaps_for_deck(
    deck: Deck,
    collection_rows: list[CollectionRow],
    catalog: CardCatalog,
    role_resolver: RoleResolver,
    *,
    config: RecommendConfig | None = None,
    top_k: int = 3,
) -> DeckGapsReport:
    """Analyze a deck's missing cards and suggest up to ``top_k`` owned legal swaps each."""
    cfg = config or RecommendConfig()
    owned_counts = owned_oracle_counts(collection_rows, catalog)
    summary = analyze_deck_missing(deck, owned_counts, catalog)

    owned_cards = owned_unique_printings(collection_rows, catalog)
    deck_oracle_ids = {c.oracle_id for c in deck.all_cards() if c.oracle_id}
    commander_identity = set(deck.color_identity)

    # Precompute tags for eligible owned pool once per deck.
    owned_tags_cache: dict[str, set[str]] = {
        key: role_resolver.tags_for_card(card) for key, card in owned_cards.items()
    }

    items: list[MissingCardWithSwaps] = []
    used_for_swap_count: set[str] = set()
    covered_slots = 0

    for missing in summary.missing_cards:
        missing_printing: CardPrinting | None = None
        if missing.oracle_id:
            matches = catalog.find_by_oracle_id(missing.oracle_id)
            if matches:
                missing_printing = matches[0]
        if missing_printing is None:
            by_name = catalog.find_by_name(missing.name)
            if by_name:
                missing_printing = by_name[0]

        if missing_printing is None or missing.is_commander:
            items.append(MissingCardWithSwaps(missing=missing, roles=[], swaps=[]))
            continue

        missing_tags = role_resolver.tags_for_card(missing_printing)
        scored: list[SwapSuggestion] = []

        for key, candidate in owned_cards.items():
            if not is_legal_swap_candidate(
                candidate,
                missing_card=missing_printing,
                commander_identity=commander_identity,
                deck_oracle_ids=deck_oracle_ids,
            ):
                continue
            cand_tags = owned_tags_cache[key]
            sc = score_swap(
                missing_printing,
                candidate,
                missing_tags=missing_tags,
                candidate_tags=cand_tags,
                weights=cfg.weights,
            )
            scored.append(
                SwapSuggestion(
                    scryfall_id=candidate.scryfall_id,
                    oracle_id=candidate.oracle_id,
                    name=candidate.name,
                    set_code=candidate.set_code,
                    collector_number=candidate.collector_number,
                    cmc=candidate.cmc,
                    type_line=candidate.type_line,
                    score=sc,
                    shared_tags=sorted(missing_tags & cand_tags),
                    price_usd=candidate.price_usd,
                )
            )

        scored.sort(key=lambda s: (-s.score, s.name.lower()))
        top_swaps = scored[:top_k]
        items.append(
            MissingCardWithSwaps(
                missing=missing,
                roles=sorted(missing_tags),
                swaps=top_swaps,
            )
        )

        # Count distinct owned replacements clearing min_swap_score toward missing_after_swaps.
        for suggestion in top_swaps:
            sug_key = suggestion.oracle_id or suggestion.scryfall_id
            if suggestion.score >= cfg.min_swap_score and sug_key not in used_for_swap_count:
                used_for_swap_count.add(sug_key)
                covered_slots += 1
                break

    updated_summary = summary.model_copy(
        update={"missing_after_swaps": max(0, summary.missing_count - covered_slots)}
    )
    return DeckGapsReport(summary=updated_summary, items=items)


def rank_decks_with_swaps(
    decks: list[Deck],
    collection_rows: list[CollectionRow],
    catalog: CardCatalog,
    role_resolver: RoleResolver,
    *,
    config: RecommendConfig | None = None,
) -> list[DeckGapSummary]:
    """Rank decks with both raw missing count and ``missing_after_swaps`` populated."""
    summaries = [
        find_swaps_for_deck(
            deck,
            collection_rows,
            catalog,
            role_resolver,
            config=config,
            top_k=3,
        ).summary
        for deck in decks
    ]
    summaries.sort(
        key=lambda s: (
            s.missing_count,
            s.missing_after_swaps,
            s.missing_cost_usd,
            s.deck_name.lower(),
        )
    )
    return summaries
