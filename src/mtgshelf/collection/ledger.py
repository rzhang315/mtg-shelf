"""Append-only JSONL ledger tracking every apply and undo batch."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mtgshelf.collection.models import Condition, Finish

LedgerAction = Literal["apply", "undo"]


class LedgerDelta(BaseModel):
    """One signed quantity change recorded inside a ledger batch."""

    scryfall_id: str
    name: str
    set: str
    collector_number: str
    finish: Finish = "nonfoil"
    quantity_delta: int
    condition: Condition = "NM"
    language: str = "en"
    location: str = ""


class LedgerEntry(BaseModel):
    """One immutable line appended to ``ledger.jsonl``."""

    batch_id: str
    action: LedgerAction
    timestamp: str
    source: str
    source_hash: str | None = None
    target_batch_id: str | None = None
    items: list[LedgerDelta] = Field(default_factory=list)


def read_ledger(ledger_path: Path) -> list[LedgerEntry]:
    """Read all entries from ``ledger.jsonl`` in chronological order."""
    if not ledger_path.exists():
        return []
    entries: list[LedgerEntry] = []
    with ledger_path.open("r", encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                entries.append(LedgerEntry.model_validate_json(stripped))
            except Exception as exc:
                raise ValueError(
                    f"Malformed ledger entry at {ledger_path}:{line_no}: {exc}"
                ) from exc
    return entries


def append_ledger_entry(ledger_path: Path, entry: LedgerEntry) -> None:
    """Append one JSON line to ``ledger.jsonl`` (strictly append-only)."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry.model_dump(mode="json"), separators=(",", ":"), ensure_ascii=False)
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
        fh.flush()
