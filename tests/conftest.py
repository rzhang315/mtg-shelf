"""Shared pytest fixtures and a hard no-network guard."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from mtgshelf.cards.sync import build_cards_db_from_file

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _block_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enforce AGENTS.md rule: tests must never make live network calls."""

    def _forbid_network(*args: object, **kwargs: object) -> None:
        raise RuntimeError(
            "Network calls are forbidden in tests (AGENTS.md). Use local fixtures or MockTransport."
        )

    monkeypatch.setattr(socket, "create_connection", _forbid_network)
    monkeypatch.setattr(socket.socket, "connect", _forbid_network)


@pytest.fixture
def sample_jsonl_path() -> Path:
    return FIXTURES_DIR / "scryfall_sample.jsonl"


@pytest.fixture
def sample_cards_db(tmp_path: Path, sample_jsonl_path: Path) -> Path:
    db_path = tmp_path / "cache" / "cards.sqlite"
    build_cards_db_from_file(
        sample_jsonl_path,
        db_path,
        bulk_type="default_cards",
        updated_at="2026-12-28T10:06:00+00:00",
    )
    return db_path
