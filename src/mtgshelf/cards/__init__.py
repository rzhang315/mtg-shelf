"""Card catalog models, Scryfall bulk sync, and offline SQLite lookup."""

from mtgshelf.cards.lookup import CardCatalog, LookupResult
from mtgshelf.cards.models import (
    CardPrinting,
    normalize_card_name,
    normalize_collector_number,
)
from mtgshelf.cards.sync import build_cards_db_from_file, sync_cards

__all__ = [
    "CardCatalog",
    "CardPrinting",
    "LookupResult",
    "build_cards_db_from_file",
    "normalize_card_name",
    "normalize_collector_number",
    "sync_cards",
]
