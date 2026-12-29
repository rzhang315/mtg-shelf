"""Role tagging from cached Scryfall Oracle Tags bulk data plus text-rule fallbacks."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from mtgshelf.cards.models import CardPrinting
from mtgshelf.cards.sync import (
    DEFAULT_USER_AGENT,
    _open_text_stream,
    download_bulk_file,
    fetch_bulk_metadata,
)

ORACLE_TAGS_BULK_TYPE = "oracle_tags"

# Map Scryfall Tagger oracle tag labels to canonical Commander role buckets.
SCRYFALL_TAG_TO_ROLE: dict[str, str] = {
    "ramp": "ramp",
    "mana-rock": "ramp",
    "mana-dork": "ramp",
    "land-ramp": "ramp",
    "mana-doubler": "ramp",
    "cost-reducer": "ramp",
    "draw": "draw",
    "card-advantage": "draw",
    "cantrip": "draw",
    "looting": "draw",
    "impulse-draw": "draw",
    "wheel": "draw",
    "removal": "removal",
    "spot-removal": "removal",
    "creature-removal": "removal",
    "artifact-removal": "removal",
    "enchantment-removal": "removal",
    "bounce": "removal",
    "edict": "removal",
    "counterspell": "counterspell",
    "sweeper": "wipe",
    "board-wipe": "wipe",
    "mass-removal": "wipe",
    "wrath": "wipe",
    "tutor": "tutor",
    "recursion": "recursion",
    "reanimate": "recursion",
    "regrowth": "recursion",
    "protection": "protection",
    "hexproof": "protection",
    "indestructible": "protection",
    "token-generator": "tokens",
    "sacrifice-outlet": "sacrifice",
    "graveyard-hate": "graveyard_hate",
}

_PRIMARY_CARD_TYPES = (
    "artifact",
    "battle",
    "creature",
    "enchantment",
    "instant",
    "land",
    "planeswalker",
    "sorcery",
)

_WIPE_RE = re.compile(
    r"\b(destroy all|exile all|each creature gets -|all creatures get -|"
    r"deals? \d+|x damage to each creature|return all (?:nonland )?permanents|"
    r"return all creatures to their owners' hands|each player sacrifices all)\b",
    re.IGNORECASE,
)
_REMOVAL_RE = re.compile(
    r"\b(destroy target|exile target|return target .* to its owner's hand|"
    r"deals? (?:\d+|x) damage to (?:any target|target )|target creature gets -|"
    r"target opponent sacrifices)\b",
    re.IGNORECASE,
)
_COUNTER_RE = re.compile(r"\bcounter target (?:[\w\s]+ )?spell\b", re.IGNORECASE)
_DRAW_RE = re.compile(
    r"\b(draw a card|draw (?:two|three|four|five|six|seven|x|\d+) cards|"
    r"draws? cards|look at the top .* put .* into your hand|"
    r"exile the top .* you may play)\b",
    re.IGNORECASE,
)
_RAMP_RE = re.compile(
    r"(search your library for (?:a|up to \w+) (?:basic )?land|"
    r"\{t\}: add (?:\{[wubrgc]\}|one mana|two mana|three mana|mana of any)|"
    r"you may play an additional land|spells you cast cost \{\d+\} less)",
    re.IGNORECASE,
)
_TUTOR_RE = re.compile(
    r"\bsearch your library for (?:a|an) (?!basic land|land card)",
    re.IGNORECASE,
)
_RECURSION_RE = re.compile(
    r"\breturn target .* from (?:your|a) graveyard\b|"
    r"\bonto the battlefield from (?:your|a) graveyard\b",
    re.IGNORECASE,
)
_PROTECTION_RE = re.compile(
    r"\b(gains? hexproof|gains? indestructible|gains? protection from|phases? out)\b",
    re.IGNORECASE,
)


class SwapWeights(BaseModel):
    """Configurable weights for the owned swap scoring formula."""

    role_tag_overlap: float = 0.5
    mana_value_closeness: float = 0.2
    same_card_type: float = 0.2
    popularity_closeness: float = 0.1


class BuildQuotas(BaseModel):
    """Configurable 100-card Commander deck builder role quotas."""

    lands: int = 37
    ramp: int = 10
    draw: int = 10
    removal: int = 8
    wipe: int = 3


class RecommendConfig(BaseModel):
    """Top-level configuration loaded from `<data_dir>/recommend.json` (or defaults)."""

    weights: SwapWeights = Field(default_factory=SwapWeights)
    quotas: BuildQuotas = Field(default_factory=BuildQuotas)
    min_swap_score: float = 0.25


def load_recommend_config(data_dir: Path | None = None) -> RecommendConfig:
    """Load optional `<data_dir>/recommend.json`, falling back to spec defaults."""
    if data_dir is not None:
        cfg_path = Path(data_dir) / "recommend.json"
        if cfg_path.exists():
            return RecommendConfig.model_validate_json(cfg_path.read_text(encoding="utf-8"))
    return RecommendConfig()


def primary_card_types(type_line: str) -> set[str]:
    """Extract normalized primary MTG card types from a card's type line."""
    # Check both faces for MDFCs/splits (e.g., "Sorcery // Land").
    found: set[str] = set()
    for face in type_line.split("//"):
        front = face.split("—", 1)[0].split("-", 1)[0].lower()
        words = set(re.findall(r"[a-z]+", front))
        for card_type in _PRIMARY_CARD_TYPES:
            if card_type in words:
                found.add(card_type)
    return found


def infer_roles_from_text(card: CardPrinting) -> set[str]:
    """Fallback keyword role classifier on ``type_line`` and ``oracle_text``."""
    roles: set[str] = set()
    types = primary_card_types(card.type_line)
    text = card.oracle_text or ""

    if "land" in types:
        roles.add("land")

    if _WIPE_RE.search(text):
        roles.add("wipe")
        roles.add("removal")
    if _REMOVAL_RE.search(text):
        roles.add("removal")
    if _COUNTER_RE.search(text):
        roles.add("counterspell")
        roles.add("removal")
    if _DRAW_RE.search(text):
        roles.add("draw")
    if _RAMP_RE.search(text) and ("land" not in types or "search your library" in text.lower()):
        roles.add("ramp")
    if _TUTOR_RE.search(text):
        roles.add("tutor")
    if _RECURSION_RE.search(text):
        roles.add("recursion")
    if _PROTECTION_RE.search(text):
        roles.add("protection")

    return roles


def _iter_tag_objects(source_path: Path) -> list[dict[str, Any]]:
    with _open_text_stream(source_path) as stream:
        first_non_ws = ""
        while True:
            ch = stream.read(1)
            if not ch:
                return []
            if not ch.isspace():
                first_non_ws = ch
                break
        if first_non_ws == "[":
            return list(json.loads("[" + stream.read()))
        items: list[dict[str, Any]] = []
        first_line = first_non_ws + stream.readline()
        for line in (first_line, *stream):
            stripped = line.strip()
            if stripped:
                items.append(json.loads(stripped))
        return items


def build_oracle_tags_db_from_file(source_path: Path, db_path: Path) -> int:
    """Build local ``oracle_tags.sqlite`` from a Scryfall ``oracle_tags`` bulk file.

    Traverses ``child_ids`` hierarchy per Scryfall's Tags API documentation so
    parent tags inherit all descendant direct taggings.
    """
    source_path = Path(source_path).resolve()
    db_path = Path(db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    raw_tags = _iter_tag_objects(source_path)
    by_id: dict[str, dict[str, Any]] = {}
    direct_oracles: dict[str, set[str]] = defaultdict(set)
    children_map: dict[str, list[str]] = defaultdict(list)

    for tag in raw_tags:
        tag_id = str(tag.get("id") or tag.get("label") or tag.get("name") or "")
        if not tag_id:
            continue
        by_id[tag_id] = tag
        for child_id in tag.get("child_ids") or []:
            children_map[tag_id].append(str(child_id))
        for oid in tag.get("oracle_ids") or []:
            direct_oracles[tag_id].add(str(oid))
        for tagging in tag.get("taggings") or []:
            if isinstance(tagging, dict) and tagging.get("oracle_id"):
                direct_oracles[tag_id].add(str(tagging["oracle_id"]))

    memo: dict[str, set[str]] = {}

    def collect_oracles(tag_id: str, visiting: set[str]) -> set[str]:
        if tag_id in memo:
            return memo[tag_id]
        if tag_id in visiting:
            return set()
        visiting.add(tag_id)
        acc = set(direct_oracles.get(tag_id, set()))
        for child_id in children_map.get(tag_id, []):
            acc.update(collect_oracles(child_id, visiting))
        visiting.remove(tag_id)
        memo[tag_id] = acc
        return acc

    rows: set[tuple[str, str]] = set()
    for tag_id, tag in by_id.items():
        label = str(tag.get("label") or tag.get("name") or tag.get("slug") or "").strip().lower()
        if not label:
            continue
        oracle_ids = collect_oracles(tag_id, set())
        canonical = SCRYFALL_TAG_TO_ROLE.get(label)
        for oid in oracle_ids:
            rows.add((oid, label))
            if canonical:
                rows.add((oid, canonical))

    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{db_path.name}.", suffix=".tmp", dir=str(db_path.parent)
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        conn = sqlite3.connect(tmp_path)
        try:
            conn.execute(
                "CREATE TABLE oracle_tags (oracle_id TEXT NOT NULL, tag TEXT NOT NULL, "
                "PRIMARY KEY (oracle_id, tag))"
            )
            conn.executemany(
                "INSERT OR IGNORE INTO oracle_tags (oracle_id, tag) VALUES (?, ?)",
                list(rows),
            )
            conn.execute("CREATE INDEX idx_oracle_tags_oid ON oracle_tags(oracle_id)")
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return len(rows)


def sync_oracle_tags(
    db_path: Path,
    *,
    client: httpx.Client | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> int:
    """Download Scryfall's ``oracle_tags`` bulk archive and rebuild ``oracle_tags.sqlite``."""
    info = fetch_bulk_metadata(
        bulk_type=ORACLE_TAGS_BULK_TYPE,
        client=client,
        user_agent=user_agent,
    )
    archive_path = db_path.parent / "oracle_tags.jsonl.gz"
    download_bulk_file(info.download_uri, archive_path, client=client, user_agent=user_agent)
    try:
        return build_oracle_tags_db_from_file(archive_path, db_path)
    finally:
        if archive_path.exists():
            archive_path.unlink()


class RoleResolver:
    """Resolves functional Commander role tags from cached Scryfall tags + text fallback."""

    def __init__(self, tags_db_path: Path | None = None) -> None:
        self.tags_db_path = Path(tags_db_path).resolve() if tags_db_path else None
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection | None:
        if self.tags_db_path is None or not self.tags_db_path.exists():
            return None
        if self._conn is None:
            self._conn = sqlite3.connect(f"file:{self.tags_db_path}?mode=ro", uri=True)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> RoleResolver:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def tags_for_card(self, card: CardPrinting) -> set[str]:
        """Return Scryfall oracle tags for ``card``, falling back to keyword rules if untagged."""
        tags: set[str] = set()
        conn = self._connect()
        if conn is not None and card.oracle_id:
            rows = conn.execute(
                "SELECT tag FROM oracle_tags WHERE oracle_id = ?",
                (card.oracle_id,),
            ).fetchall()
            tags.update(str(r[0]) for r in rows)

        # Always keep the 'land' structural role accurate, and fall back to text
        # keyword rules whenever a card has no cached Scryfall oracle tags.
        if not tags:
            tags = infer_roles_from_text(card)
        elif "land" in primary_card_types(card.type_line):
            tags.add("land")
        return tags
