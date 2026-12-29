"""Pydantic models and text normalization for Scryfall card printings."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field

_WHITESPACE_RE = re.compile(r"\s+")
_LEADING_ZEROS_RE = re.compile(r"^0+(?=\d)")


def normalize_card_name(name: str) -> str:
    """Normalize a card name for case-, accent-, and spacing-insensitive matching."""
    text = name.strip().replace("\u2019", "'").replace("\u2018", "'")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _WHITESPACE_RE.sub(" ", text).lower()
    return text


def extract_front_face_name(name: str) -> str:
    """Return the front face name for double-faced/split cards, else the full name."""
    if " // " in name:
        return name.split(" // ", 1)[0].strip()
    return name.strip()


def normalize_collector_number(number: str) -> str:
    """Normalize a collector number for exact lookup (trim + lowercase)."""
    return number.strip().lower()


def strip_leading_zeros(number_norm: str) -> str:
    """Strip leading zeros from the numeric prefix (e.g., ``0472`` -> ``472``)."""
    return _LEADING_ZEROS_RE.sub("", number_norm)


def _parse_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class CardPrinting(BaseModel):
    """One concrete Scryfall printing stored in ``cards.sqlite``."""

    scryfall_id: str
    oracle_id: str | None = None
    name: str
    name_norm: str
    front_name_norm: str
    set_code: str
    set_name: str = ""
    collector_number: str
    collector_number_norm: str
    lang: str = "en"
    layout: str = "normal"
    mana_cost: str = ""
    cmc: float = 0.0
    type_line: str = ""
    oracle_text: str = ""
    colors: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    finishes: list[str] = Field(default_factory=list)
    rarity: str = ""
    commander_legality: str = "not_legal"
    edhrec_rank: int | None = None
    price_usd: float | None = None
    price_usd_foil: float | None = None
    price_usd_etched: float | None = None
    released_at: str = ""
    image_uri: str = ""
    is_basic_land: bool = False

    @classmethod
    def from_scryfall(cls, raw: dict[str, Any]) -> CardPrinting:
        """Convert a raw Scryfall card object into a normalized ``CardPrinting``."""
        faces: list[dict[str, Any]] = raw.get("card_faces") or []

        oracle_id = raw.get("oracle_id")
        if not oracle_id and faces:
            for face in faces:
                if face.get("oracle_id"):
                    oracle_id = str(face["oracle_id"])
                    break

        name = str(raw["name"])
        name_norm = normalize_card_name(name)
        front_name_norm = normalize_card_name(extract_front_face_name(name))

        set_code = str(raw["set"]).strip().lower()
        collector_number = str(raw["collector_number"]).strip()
        collector_number_norm = normalize_collector_number(collector_number)

        mana_cost = raw.get("mana_cost")
        if mana_cost is None and faces:
            face_costs = [str(f.get("mana_cost", "")) for f in faces if f.get("mana_cost")]
            mana_cost = " // ".join(face_costs)
        mana_cost = str(mana_cost or "")

        oracle_text = raw.get("oracle_text")
        if oracle_text is None and faces:
            face_texts = [str(f.get("oracle_text", "")) for f in faces if f.get("oracle_text")]
            oracle_text = "\n//\n".join(face_texts)
        oracle_text = str(oracle_text or "")

        type_line = raw.get("type_line")
        if not type_line and faces:
            face_types = [str(f.get("type_line", "")) for f in faces if f.get("type_line")]
            type_line = " // ".join(face_types)
        type_line = str(type_line or "")

        colors_raw = raw.get("colors")
        if colors_raw is None and faces:
            color_set: list[str] = []
            for face in faces:
                for color in face.get("colors") or []:
                    if color not in color_set:
                        color_set.append(str(color))
            colors = color_set
        else:
            colors = [str(c) for c in (colors_raw or [])]

        color_identity = [str(c) for c in (raw.get("color_identity") or [])]
        finishes = [str(f) for f in (raw.get("finishes") or [])]

        legalities = raw.get("legalities") or {}
        commander_legality = str(legalities.get("commander") or "not_legal")

        prices = raw.get("prices") or {}
        image_uris = raw.get("image_uris") or {}
        if not image_uris and faces:
            image_uris = faces[0].get("image_uris") or {}
        image_uri = str(
            image_uris.get("normal")
            or image_uris.get("small")
            or image_uris.get("png")
            or ""
        )

        type_front = type_line.split("—", 1)[0].split("-", 1)[0]
        type_words = set(type_front.lower().split())
        is_basic_land = "basic" in type_words and "land" in type_words

        return cls(
            scryfall_id=str(raw["id"]),
            oracle_id=str(oracle_id) if oracle_id else None,
            name=name,
            name_norm=name_norm,
            front_name_norm=front_name_norm,
            set_code=set_code,
            set_name=str(raw.get("set_name") or ""),
            collector_number=collector_number,
            collector_number_norm=collector_number_norm,
            lang=str(raw.get("lang") or "en").lower(),
            layout=str(raw.get("layout") or "normal"),
            mana_cost=mana_cost,
            cmc=float(raw.get("cmc") or 0.0),
            type_line=type_line,
            oracle_text=oracle_text,
            colors=colors,
            color_identity=color_identity,
            finishes=finishes,
            rarity=str(raw.get("rarity") or ""),
            commander_legality=commander_legality,
            edhrec_rank=_parse_optional_int(raw.get("edhrec_rank")),
            price_usd=_parse_optional_float(prices.get("usd")),
            price_usd_foil=_parse_optional_float(prices.get("usd_foil")),
            price_usd_etched=_parse_optional_float(prices.get("usd_etched")),
            released_at=str(raw.get("released_at") or ""),
            image_uri=image_uri,
            is_basic_land=is_basic_land,
        )
