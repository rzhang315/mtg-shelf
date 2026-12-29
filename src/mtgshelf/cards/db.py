"""SQLite schema and row serialization for the local Scryfall card cache."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from mtgshelf.cards.models import CardPrinting

SCHEMA_VERSION = "2"

SCHEMA_SQL = """
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE cards (
    scryfall_id TEXT PRIMARY KEY,
    oracle_id TEXT,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    front_name_norm TEXT NOT NULL,
    set_code TEXT NOT NULL,
    set_name TEXT NOT NULL,
    collector_number TEXT NOT NULL,
    collector_number_norm TEXT NOT NULL,
    lang TEXT NOT NULL,
    layout TEXT NOT NULL,
    mana_cost TEXT NOT NULL,
    cmc REAL NOT NULL,
    type_line TEXT NOT NULL,
    oracle_text TEXT NOT NULL,
    colors_json TEXT NOT NULL,
    color_identity_json TEXT NOT NULL,
    finishes_json TEXT NOT NULL,
    rarity TEXT NOT NULL,
    commander_legality TEXT NOT NULL,
    edhrec_rank INTEGER,
    price_usd REAL,
    price_usd_foil REAL,
    price_usd_etched REAL,
    released_at TEXT NOT NULL,
    image_uri TEXT NOT NULL,
    is_basic_land INTEGER NOT NULL
);
"""

INDEX_SQL = """
CREATE INDEX idx_cards_set_number ON cards(set_code, collector_number_norm);
CREATE INDEX idx_cards_name_norm ON cards(name_norm);
CREATE INDEX idx_cards_front_name_norm ON cards(front_name_norm);
CREATE INDEX idx_cards_oracle_id ON cards(oracle_id);
"""

INSERT_CARD_SQL = """
INSERT OR REPLACE INTO cards (
    scryfall_id,
    oracle_id,
    name,
    name_norm,
    front_name_norm,
    set_code,
    set_name,
    collector_number,
    collector_number_norm,
    lang,
    layout,
    mana_cost,
    cmc,
    type_line,
    oracle_text,
    colors_json,
    color_identity_json,
    finishes_json,
    rarity,
    commander_legality,
    edhrec_rank,
    price_usd,
    price_usd_foil,
    price_usd_etched,
    released_at,
    image_uri,
    is_basic_land
) VALUES (
    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
);
"""


def card_to_row(card: CardPrinting) -> tuple[object, ...]:
    """Serialize a ``CardPrinting`` to a parameter tuple for ``INSERT_CARD_SQL``."""
    return (
        card.scryfall_id,
        card.oracle_id,
        card.name,
        card.name_norm,
        card.front_name_norm,
        card.set_code,
        card.set_name,
        card.collector_number,
        card.collector_number_norm,
        card.lang,
        card.layout,
        card.mana_cost,
        card.cmc,
        card.type_line,
        card.oracle_text,
        json.dumps(card.colors),
        json.dumps(card.color_identity),
        json.dumps(card.finishes),
        card.rarity,
        card.commander_legality,
        card.edhrec_rank,
        card.price_usd,
        card.price_usd_foil,
        card.price_usd_etched,
        card.released_at,
        card.image_uri,
        1 if card.is_basic_land else 0,
    )


def row_to_card(row: sqlite3.Row) -> CardPrinting:
    """Deserialize a SQLite row into a ``CardPrinting`` model."""
    keys = row.keys()
    return CardPrinting(
        scryfall_id=row["scryfall_id"],
        oracle_id=row["oracle_id"],
        name=row["name"],
        name_norm=row["name_norm"],
        front_name_norm=row["front_name_norm"],
        set_code=row["set_code"],
        set_name=row["set_name"],
        collector_number=row["collector_number"],
        collector_number_norm=row["collector_number_norm"],
        lang=row["lang"],
        layout=row["layout"],
        mana_cost=row["mana_cost"],
        cmc=row["cmc"],
        type_line=row["type_line"],
        oracle_text=row["oracle_text"],
        colors=json.loads(row["colors_json"]),
        color_identity=json.loads(row["color_identity_json"]),
        finishes=json.loads(row["finishes_json"]),
        rarity=row["rarity"],
        commander_legality=row["commander_legality"],
        edhrec_rank=row["edhrec_rank"],
        price_usd=row["price_usd"],
        price_usd_foil=row["price_usd_foil"],
        price_usd_etched=row["price_usd_etched"],
        released_at=row["released_at"],
        image_uri=row["image_uri"] if "image_uri" in keys else "",
        is_basic_land=bool(row["is_basic_land"]),
    )


def open_readonly_connection(db_path: Path) -> sqlite3.Connection:
    """Open ``cards.sqlite`` in read-only mode with ``sqlite3.Row`` factory."""
    if not db_path.exists():
        raise FileNotFoundError(
            f"Card cache not found at {db_path}. Run `mtg cards sync` first."
        )
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def read_db_metadata(db_path: Path) -> dict[str, str]:
    """Read key-value metadata from an existing ``cards.sqlite`` database."""
    if not db_path.exists():
        return {}
    conn = open_readonly_connection(db_path)
    try:
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}
    finally:
        conn.close()
