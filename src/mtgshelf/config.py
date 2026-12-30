"""Path and runtime configuration for mtg-shelf.

Personal collection files, scan batches, decks, and card caches live outside
the public repository under ``~/mtg-data`` by default, overridable via the
``MTG_DATA_DIR`` environment variable or explicit CLI ``--data-dir`` flags.
"""

from __future__ import annotations

import os
from pathlib import Path

ENV_DATA_DIR = "MTG_DATA_DIR"
DEFAULT_DATA_DIR_NAME = "mtg-data"


def get_data_dir(override: Path | str | None = None) -> Path:
    """Resolve the private user data directory without touching the repo."""
    if override is not None:
        return Path(override).expanduser().resolve()
    env_val = os.environ.get(ENV_DATA_DIR, "").strip()
    if env_val:
        return Path(env_val).expanduser().resolve()
    return (Path.home() / DEFAULT_DATA_DIR_NAME).resolve()


def get_cache_dir(data_dir: Path | str | None = None) -> Path:
    """Return the local cache directory (`<data_dir>/cache`)."""
    return get_data_dir(data_dir) / "cache"


def get_cards_db_path(data_dir: Path | str | None = None) -> Path:
    """Return the local SQLite card cache path (`<data_dir>/cache/cards.sqlite`)."""
    return get_cache_dir(data_dir) / "cards.sqlite"


def get_oracle_tags_db_path(data_dir: Path | str | None = None) -> Path:
    """Return the local SQLite Oracle Tags cache path (`<data_dir>/cache/oracle_tags.sqlite`)."""
    return get_cache_dir(data_dir) / "oracle_tags.sqlite"


def get_scans_dir(data_dir: Path | str | None = None) -> Path:
    """Return the scan batch JSON directory (`<data_dir>/scans`)."""
    return get_data_dir(data_dir) / "scans"


def get_decks_dir(data_dir: Path | str | None = None) -> Path:
    """Return the saved decklists directory (`<data_dir>/decks`)."""
    return get_data_dir(data_dir) / "decks"


def get_card_tags_path(data_dir: Path | str | None = None) -> Path:
    """Return the persistent per-card tag SSOT path (`<data_dir>/card_tags.json`)."""
    return get_data_dir(data_dir) / "card_tags.json"
