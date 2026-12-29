"""Offline tests for Scryfall bulk sync and atomic cards.sqlite builds."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import httpx
import pytest

from mtgshelf.cards.db import read_db_metadata
from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.sync import (
    SCRYFALL_BULK_API_URL,
    build_cards_db_from_file,
    sync_cards,
)


def test_build_from_jsonl_and_jsonl_gz_and_json_array(
    tmp_path: Path,
    sample_jsonl_path: Path,
) -> None:
    raw_lines = [
        line for line in sample_jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    gz_path = tmp_path / "sample.jsonl.gz"
    with gzip.open(gz_path, "wt", encoding="utf-8") as fh:
        fh.write("\n".join(raw_lines) + "\n")

    json_array_path = tmp_path / "sample.json"
    json_array_path.write_text(
        json.dumps([json.loads(line) for line in raw_lines]),
        encoding="utf-8",
    )

    for label, source in (
        ("jsonl", sample_jsonl_path),
        ("jsonl_gz", gz_path),
        ("json_array", json_array_path),
    ):
        db_path = tmp_path / f"{label}.sqlite"
        result = build_cards_db_from_file(source, db_path)
        assert result.card_count == 9
        meta = read_db_metadata(db_path)
        assert meta["card_count"] == "9"
        assert meta["bulk_type"] == "default_cards"


def test_atomic_rebuild_preserves_existing_db_on_corrupt_input(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    bad_file = tmp_path / "corrupt.jsonl"
    bad_file.write_text("{not valid json\n", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        build_cards_db_from_file(bad_file, sample_cards_db)

    # Original DB must remain intact and readable, with no leftover .tmp files.
    with CardCatalog(sample_cards_db) as catalog:
        assert catalog.metadata()["card_count"] == "9"
        assert catalog.get_by_scryfall_id("58b26011-e25f-4be6-b159-5501a18dc672") is not None

    leftover_tmp = list(sample_cards_db.parent.glob("*.tmp"))
    assert leftover_tmp == []


def test_sync_cards_sends_required_headers_and_skips_when_up_to_date(
    tmp_path: Path,
    sample_jsonl_path: Path,
) -> None:
    gz_bytes = gzip.compress(sample_jsonl_path.read_bytes())
    bulk_uri = "https://data.scryfall.io/default-cards/default-cards-20261228.jsonl.gz"
    updated_at = "2026-12-28T10:06:00+00:00"
    seen_requests: list[tuple[str, str, str]] = []
    download_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal download_calls
        seen_requests.append(
            (
                str(request.url),
                request.headers.get("user-agent", ""),
                request.headers.get("accept", ""),
            )
        )
        if str(request.url) == SCRYFALL_BULK_API_URL:
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "has_more": False,
                    "data": [
                        {
                            "object": "bulk_data",
                            "type": "default_cards",
                            "name": "Default Cards",
                            "updated_at": updated_at,
                            "jsonl_download_uri": bulk_uri,
                            "compressed_size": len(gz_bytes),
                        }
                    ],
                },
            )
        if str(request.url) == bulk_uri:
            download_calls += 1
            return httpx.Response(200, content=gz_bytes)
        return httpx.Response(404)

    db_path = tmp_path / "cache" / "cards.sqlite"
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first = sync_cards(db_path, client=client)
        assert first.card_count == 9
        assert first.skipped_download is False
        assert download_calls == 1

        # Second sync with identical updated_at skips re-downloading.
        second = sync_cards(db_path, client=client)
        assert second.skipped_download is True
        assert second.card_count == 9
        assert download_calls == 1

        # Force rebuild re-downloads even with matching updated_at.
        third = sync_cards(db_path, force=True, client=client)
        assert third.skipped_download is False
        assert third.card_count == 9
        assert download_calls == 2

    assert any(
        url == SCRYFALL_BULK_API_URL and "mtg-shelf/" in ua and accept == "application/json"
        for url, ua, accept in seen_requests
    )
