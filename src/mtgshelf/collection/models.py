"""Data models and canonical schema for collection.csv."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Finish = Literal["nonfoil", "foil", "etched"]
Condition = Literal["NM", "LP", "MP", "HP", "DMG"]

COLLECTION_COLUMNS: tuple[str, ...] = (
    "scryfall_id",
    "name",
    "set",
    "collector_number",
    "finish",
    "quantity",
    "condition",
    "language",
    "location",
    "added_at",
    "batch_id",
)

CollectionKey = tuple[str, Finish, Condition, str, str]


class CollectionRow(BaseModel):
    """One unique printing + finish + condition + language + location row in collection.csv."""

    scryfall_id: str
    name: str
    set: str
    collector_number: str
    finish: Finish = "nonfoil"
    quantity: int = Field(gt=0)
    condition: Condition = "NM"
    language: str = "en"
    location: str = ""
    added_at: str
    batch_id: str

    @field_validator("set", "language")
    @classmethod
    def _normalize_lower(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("scryfall_id", "name", "collector_number", "location", "added_at", "batch_id")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        return value.strip()

    @property
    def key(self) -> CollectionKey:
        """Composite primary key: (scryfall_id, finish, condition, language, location)."""
        return (
            self.scryfall_id,
            self.finish,
            self.condition,
            self.language,
            self.location,
        )

    def sort_key(self) -> tuple[str, str, str, str, str, str, str, str]:
        """Deterministic sort order for readable git diffs on collection.csv."""
        return (
            self.name.lower(),
            self.set,
            self.collector_number.lower(),
            self.finish,
            self.condition,
            self.language,
            self.location.lower(),
            self.scryfall_id,
        )

    def to_csv_dict(self) -> dict[str, str]:
        return {
            "scryfall_id": self.scryfall_id,
            "name": self.name,
            "set": self.set,
            "collector_number": self.collector_number,
            "finish": self.finish,
            "quantity": str(self.quantity),
            "condition": self.condition,
            "language": self.language,
            "location": self.location,
            "added_at": self.added_at,
            "batch_id": self.batch_id,
        }
