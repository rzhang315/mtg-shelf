"""Pydantic models and JSON storage for saved Commander decks and precons."""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

UTC = timezone.utc

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify_deck_id(name: str) -> str:
    """Turn a deck name into a clean, filesystem-safe slug."""
    slug = _SLUG_RE.sub("-", name.strip().lower()).strip("-")
    return slug or "deck"


class DeckCard(BaseModel):
    """One card entry in a Commander decklist."""

    name: str
    quantity: int = Field(default=1, gt=0)
    oracle_id: str | None = None
    scryfall_id: str | None = None
    is_commander: bool = False
    is_basic_land: bool = False
    note: str = ""


class Deck(BaseModel):
    """Normalized Commander deck JSON stored under `<data_dir>/decks/<deck_id>.json`."""

    deck_id: str
    name: str
    source: str = "pasted"
    set_code: str = ""
    release_date: str = ""
    commanders: list[DeckCard] = Field(default_factory=list)
    mainboard: list[DeckCard] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    summary: str = ""
    style_tags: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    def all_cards(self) -> list[DeckCard]:
        """Return commanders followed by mainboard cards."""
        return [*self.commanders, *self.mainboard]


def save_deck(deck: Deck, decks_dir: Path) -> Path:
    """Atomically write ``deck`` to ``<decks_dir>/<deck_id>.json``."""
    decks_dir = Path(decks_dir).resolve()
    decks_dir.mkdir(parents=True, exist_ok=True)
    path = decks_dir / f"{deck.deck_id}.json"
    content = json.dumps(deck.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{path.name}.",
        suffix=".tmp",
        dir=str(decks_dir),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return path


def load_deck(path: Path) -> Deck:
    """Load and validate one deck JSON file."""
    return Deck.model_validate_json(path.read_text(encoding="utf-8"))


def load_all_decks(decks_dir: Path) -> list[Deck]:
    """Load every ``*.json`` deck file inside ``decks_dir``."""
    decks_dir = Path(decks_dir).resolve()
    if not decks_dir.exists():
        return []
    decks: list[Deck] = []
    for path in sorted(decks_dir.glob("*.json")):
        decks.append(load_deck(path))
    return decks


def find_deck_by_id_or_name(decks_dir: Path, query: str) -> Deck:
    """Resolve a saved deck by exact deck_id, filename stem, or case-insensitive name."""
    query_path = Path(query)
    if query_path.exists() and query_path.suffix.lower() == ".json":
        return load_deck(query_path)

    decks = load_all_decks(decks_dir)
    q_norm = query.strip().lower()
    q_slug = slugify_deck_id(query)
    for deck in decks:
        if deck.deck_id.lower() in (q_norm, q_slug) or deck.name.strip().lower() == q_norm:
            return deck

    matches = [d for d in decks if q_norm in d.name.lower() or q_slug in d.deck_id.lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(d.deck_id for d in matches[:5])
        raise ValueError(f"Deck query '{query}' matched multiple decks: {names}")
    raise FileNotFoundError(f"Deck '{query}' not found in {decks_dir}.")
