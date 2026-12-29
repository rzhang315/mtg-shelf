"""Decklist models, text ingestion, and MTGJSON Commander precon loaders."""

from mtgshelf.decks.ingest import ingest_deck_text
from mtgshelf.decks.models import (
    Deck,
    DeckCard,
    load_all_decks,
    load_deck,
    save_deck,
    slugify_deck_id,
)
from mtgshelf.decks.precons import (
    import_precons_from_dir,
    parse_mtgjson_deck,
    sync_mtgjson_precons,
)

__all__ = [
    "Deck",
    "DeckCard",
    "import_precons_from_dir",
    "ingest_deck_text",
    "load_all_decks",
    "load_deck",
    "parse_mtgjson_deck",
    "save_deck",
    "slugify_deck_id",
    "sync_mtgjson_precons",
]
