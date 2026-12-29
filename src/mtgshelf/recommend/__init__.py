"""Deck gap analysis, role tagging, owned swap scoring, and Commander builder."""

from mtgshelf.recommend.build import BuiltCommanderDeck, BuiltDeckSlot, build_commander_deck
from mtgshelf.recommend.missing import (
    DeckGapSummary,
    MissingCard,
    analyze_deck_missing,
    owned_oracle_counts,
    rank_decks,
)
from mtgshelf.recommend.roles import (
    BuildQuotas,
    RecommendConfig,
    RoleResolver,
    SwapWeights,
    build_oracle_tags_db_from_file,
    infer_roles_from_text,
    load_recommend_config,
    sync_oracle_tags,
)
from mtgshelf.recommend.substitute import (
    DeckGapsReport,
    MissingCardWithSwaps,
    SwapSuggestion,
    find_swaps_for_deck,
    rank_decks_with_swaps,
    score_swap,
)

__all__ = [
    "BuildQuotas",
    "BuiltCommanderDeck",
    "BuiltDeckSlot",
    "DeckGapSummary",
    "DeckGapsReport",
    "MissingCard",
    "MissingCardWithSwaps",
    "RecommendConfig",
    "RoleResolver",
    "SwapSuggestion",
    "SwapWeights",
    "analyze_deck_missing",
    "build_commander_deck",
    "build_oracle_tags_db_from_file",
    "find_swaps_for_deck",
    "infer_roles_from_text",
    "load_recommend_config",
    "owned_oracle_counts",
    "rank_decks",
    "rank_decks_with_swaps",
    "score_swap",
    "sync_oracle_tags",
]
