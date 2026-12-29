"""Pydantic models and file I/O for photo-scan batch JSON files."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mtgshelf.collection.models import Condition, Finish

UTC = timezone.utc

ScanMatchStatus = Literal["pending", "exact", "name_only", "ambiguous", "not_found"]


class ScanCandidate(BaseModel):
    """Compact candidate printing shown to the user during review."""

    scryfall_id: str
    name: str
    set_code: str
    collector_number: str
    released_at: str = ""
    price_usd: float | None = None


class ScannedCard(BaseModel):
    """One card entry read from a photo and resolved against cards.sqlite."""

    position: str
    name_read: str
    set_read: str = "unreadable"
    number_read: str = "unreadable"
    foil_guess: bool = False
    language: str = "en"
    read_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    resolved_scryfall_id: str | None = None
    match: ScanMatchStatus = "pending"
    note: str = ""
    # Optional review / confirmation fields (populated during resolve or user review)
    approved: bool | None = None
    finish: Finish | None = None
    condition: Condition = "NM"
    location: str = ""
    candidates: list[ScanCandidate] = Field(default_factory=list)


class ScanBatch(BaseModel):
    """One photo's scan batch stored under `<data_dir>/scans/<batch_id>.json`."""

    batch_id: str
    photo: str
    photo_sha256: str
    cards: list[ScannedCard] = Field(default_factory=list)


def compute_file_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a photo or input file."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def make_batch_id(photo_sha256: str, *, now: datetime | None = None) -> str:
    """Generate a deterministic date + hash-prefix batch ID."""
    dt = now or datetime.now(UTC)
    return f"{dt.strftime('%Y-%m-%d')}-{photo_sha256[:6]}"


def load_scan_batch(path: Path) -> ScanBatch:
    """Load and validate a scan batch JSON file."""
    return ScanBatch.model_validate_json(path.read_text(encoding="utf-8"))


def save_scan_batch(batch: ScanBatch, path: Path) -> Path:
    """Atomically save a ``ScanBatch`` as pretty-printed JSON."""
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(batch.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"

    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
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
