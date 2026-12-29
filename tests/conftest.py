"""Shared pytest fixtures and a hard no-network guard."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from mtgshelf.cards.sync import build_cards_db_from_file

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _block_network_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enforce AGENTS.md rule: tests must never make external network calls."""
    real_create_connection = socket.create_connection
    real_connect = socket.socket.connect

    def _is_loopback(address: object) -> bool:
        if isinstance(address, tuple) and address:
            return str(address[0]) in ("127.0.0.1", "localhost", "::1")
        return False

    def _guarded_create_connection(address: object, *args: object, **kwargs: object) -> object:
        if _is_loopback(address):
            return real_create_connection(address, *args, **kwargs)  # type: ignore[arg-type]
        raise RuntimeError(
            "External network calls are forbidden in tests (AGENTS.md). "
            "Use local fixtures or MockTransport."
        )

    def _guarded_connect(self: socket.socket, address: object) -> None:
        if _is_loopback(address):
            real_connect(self, address)  # type: ignore[arg-type]
            return
        raise RuntimeError(
            "External network calls are forbidden in tests (AGENTS.md). "
            "Use local fixtures or MockTransport."
        )

    monkeypatch.setattr(socket, "create_connection", _guarded_create_connection)
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)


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
