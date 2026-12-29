"""Download Scryfall bulk card data (.jsonl.gz) and build local cards.sqlite."""

from __future__ import annotations

import gzip
import io
import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from mtgshelf import __version__
from mtgshelf.cards.db import (
    INDEX_SQL,
    INSERT_CARD_SQL,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    card_to_row,
    read_db_metadata,
)
from mtgshelf.cards.models import CardPrinting

SCRYFALL_BULK_API_URL = "https://api.scryfall.com/bulk-data"
DEFAULT_BULK_TYPE = "default_cards"
DEFAULT_USER_AGENT = f"mtg-shelf/{__version__} (+https://github.com/rzhang315/mtg-shelf)"
_BATCH_SIZE = 5000


class BulkFileInfo(BaseModel):
    """Metadata for one Scryfall bulk data export."""

    bulk_type: str
    name: str
    updated_at: str
    download_uri: str
    compressed_size: int | None = None


class SyncResult(BaseModel):
    """Summary returned after syncing or rebuilding ``cards.sqlite``."""

    db_path: Path
    bulk_type: str
    updated_at: str
    card_count: int
    skipped_download: bool = False
    source_path: Path | None = None


def scryfall_headers(user_agent: str = DEFAULT_USER_AGENT) -> dict[str, str]:
    """Return required Scryfall API headers (`User-Agent` and `Accept`)."""
    return {
        "User-Agent": user_agent,
        "Accept": "application/json",
    }


def fetch_bulk_metadata(
    bulk_type: str = DEFAULT_BULK_TYPE,
    *,
    client: httpx.Client | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> BulkFileInfo:
    """Fetch Scryfall bulk-data manifest and return metadata for ``bulk_type``."""
    own_client = client is None
    http = client or httpx.Client(headers=scryfall_headers(user_agent), timeout=30.0)
    try:
        response = http.get(SCRYFALL_BULK_API_URL, headers=scryfall_headers(user_agent))
        response.raise_for_status()
        payload = response.json()
    finally:
        if own_client:
            http.close()

    for entry in payload.get("data", []):
        if entry.get("type") == bulk_type:
            download_uri = entry.get("jsonl_download_uri") or entry.get("download_uri")
            if not download_uri:
                raise ValueError(
                    f"Scryfall bulk entry '{bulk_type}' is missing a download URI."
                )
            return BulkFileInfo(
                bulk_type=bulk_type,
                name=str(entry.get("name") or bulk_type),
                updated_at=str(entry.get("updated_at") or ""),
                download_uri=str(download_uri),
                compressed_size=entry.get("compressed_size") or entry.get("size"),
            )

    raise ValueError(f"Bulk data type '{bulk_type}' not found in Scryfall manifest.")


def _open_text_stream(path: Path) -> io.TextIOBase:
    """Open plain or gzip-compressed UTF-8 text stream based on magic bytes or suffix."""
    with path.open("rb") as probe:
        magic = probe.read(2)
    if magic == b"\x1f\x8b" or path.suffix.lower() == ".gz":
        return gzip.open(path, mode="rt", encoding="utf-8")
    return path.open(mode="r", encoding="utf-8")


def iter_scryfall_cards(source_path: Path) -> Iterator[dict[str, Any]]:
    """Stream raw Scryfall card dicts from ``.jsonl.gz``, ``.jsonl``, ``.json.gz``, or ``.json``."""
    with _open_text_stream(source_path) as stream:
        first_non_ws = ""
        while True:
            ch = stream.read(1)
            if not ch:
                return
            if not ch.isspace():
                first_non_ws = ch
                break

        if first_non_ws == "[":
            # JSON array format (legacy Scryfall bulk or compact test fixtures)
            rest = stream.read()
            items = json.loads("[" + rest)
            for item in items:
                if isinstance(item, dict) and item.get("object", "card") == "card":
                    yield item
            return

        # JSON Lines format (current Scryfall .jsonl.gz bulk format)
        first_line = first_non_ws + stream.readline()
        for line in _chain_first_line(first_line, stream):
            stripped = line.strip()
            if not stripped:
                continue
            item = json.loads(stripped)
            if isinstance(item, dict) and item.get("object", "card") == "card":
                yield item


def _chain_first_line(first_line: str, stream: io.TextIOBase) -> Iterator[str]:
    yield first_line
    yield from stream


def build_cards_db_from_file(
    source_path: Path,
    db_path: Path,
    *,
    bulk_type: str = DEFAULT_BULK_TYPE,
    updated_at: str = "",
) -> SyncResult:
    """Build ``cards.sqlite`` atomically from a local Scryfall bulk file."""
    source_path = Path(source_path).resolve()
    db_path = Path(db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    synced_at = datetime.now(UTC).isoformat()
    effective_updated_at = updated_at or synced_at

    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{db_path.name}.",
        suffix=".tmp",
        dir=str(db_path.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)

    count = 0
    try:
        conn = sqlite3.connect(tmp_path)
        try:
            conn.execute("PRAGMA journal_mode = OFF;")
            conn.execute("PRAGMA synchronous = OFF;")
            conn.executescript(SCHEMA_SQL)

            batch: list[tuple[object, ...]] = []
            for raw_card in iter_scryfall_cards(source_path):
                card = CardPrinting.from_scryfall(raw_card)
                batch.append(card_to_row(card))
                count += 1
                if len(batch) >= _BATCH_SIZE:
                    conn.executemany(INSERT_CARD_SQL, batch)
                    batch.clear()
            if batch:
                conn.executemany(INSERT_CARD_SQL, batch)
                batch.clear()

            conn.executescript(INDEX_SQL)
            meta_rows = [
                ("schema_version", SCHEMA_VERSION),
                ("bulk_type", bulk_type),
                ("bulk_updated_at", effective_updated_at),
                ("synced_at", synced_at),
                ("card_count", str(count)),
            ]
            conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta_rows)
            conn.commit()
        finally:
            conn.close()

        os.replace(tmp_path, db_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return SyncResult(
        db_path=db_path,
        bulk_type=bulk_type,
        updated_at=effective_updated_at,
        card_count=count,
        skipped_download=False,
        source_path=source_path,
    )


def download_bulk_file(
    download_uri: str,
    dest_path: Path,
    *,
    client: httpx.Client | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> Path:
    """Stream-download a Scryfall bulk archive atomically into ``dest_path``."""
    dest_path = Path(dest_path).resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f"{dest_path.name}.",
        suffix=".part",
        dir=str(dest_path.parent),
    )
    os.close(fd)
    tmp_path = Path(tmp_name)

    own_client = client is None
    http = client or httpx.Client(
        headers=scryfall_headers(user_agent),
        timeout=httpx.Timeout(connect=30.0, read=120.0, write=30.0, pool=30.0),
        follow_redirects=True,
    )
    try:
        with http.stream("GET", download_uri, headers=scryfall_headers(user_agent)) as resp:
            resp.raise_for_status()
            with tmp_path.open("wb") as out:
                for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                    out.write(chunk)
        os.replace(tmp_path, dest_path)
        return dest_path
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    finally:
        if own_client:
            http.close()


def sync_cards(
    db_path: Path,
    *,
    bulk_type: str = DEFAULT_BULK_TYPE,
    force: bool = False,
    keep_archive: bool = False,
    client: httpx.Client | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> SyncResult:
    """Download Scryfall bulk data if newer and rebuild ``cards.sqlite``."""
    db_path = Path(db_path).resolve()
    info = fetch_bulk_metadata(bulk_type=bulk_type, client=client, user_agent=user_agent)

    if not force and db_path.exists():
        existing_meta = read_db_metadata(db_path)
        if (
            existing_meta.get("bulk_type") == bulk_type
            and existing_meta.get("bulk_updated_at") == info.updated_at
            and existing_meta.get("schema_version") == SCHEMA_VERSION
        ):
            return SyncResult(
                db_path=db_path,
                bulk_type=bulk_type,
                updated_at=info.updated_at,
                card_count=int(existing_meta.get("card_count", "0")),
                skipped_download=True,
            )

    suffix = ".jsonl.gz" if info.download_uri.endswith(".jsonl.gz") else ".json"
    archive_path = db_path.parent / f"{bulk_type}{suffix}"

    download_bulk_file(
        info.download_uri,
        archive_path,
        client=client,
        user_agent=user_agent,
    )
    try:
        result = build_cards_db_from_file(
            archive_path,
            db_path,
            bulk_type=bulk_type,
            updated_at=info.updated_at,
        )
    finally:
        if not keep_archive and archive_path.exists():
            archive_path.unlink()

    if not keep_archive:
        result.source_path = None
    return result
