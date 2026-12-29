"""Tests for CollectionStore: apply, composite key merging, idempotency, and undo."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from mtgshelf.collection.models import COLLECTION_COLUMNS
from mtgshelf.collection.store import CollectionStore, PendingAddition


def _sol_ring(**overrides: object) -> PendingAddition:
    base: dict[str, object] = {
        "scryfall_id": "58b26011-e25f-4be6-b159-5501a18dc672",
        "name": "Sol Ring",
        "set": "cmr",
        "collector_number": "472",
        "finish": "nonfoil",
        "quantity": 1,
        "condition": "NM",
        "language": "en",
        "location": "Binder A",
    }
    base.update(overrides)
    return PendingAddition(**base)  # type: ignore[arg-type]


def test_apply_writes_canonical_columns_and_merges_composite_key(tmp_path: Path) -> None:
    store = CollectionStore(tmp_path)

    r1 = store.apply(
        "batch-1",
        [_sol_ring(quantity=1), _sol_ring(quantity=2), _sol_ring(finish="foil", quantity=1)],
        source="scan:photo1.jpg",
        source_hash="sha-photo-1",
        timestamp="2026-12-28T10:00:00+00:00",
    )
    assert r1.applied is True
    assert r1.cards_added == 4
    assert r1.rows_changed == 2

    with store.collection_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert tuple(reader.fieldnames or ()) == COLLECTION_COLUMNS

    rows = store.read_rows()
    assert len(rows) == 2
    by_finish = {r.finish: r for r in rows}
    assert by_finish["nonfoil"].quantity == 3
    assert by_finish["foil"].quantity == 1

    # Second batch adds to the same nonfoil key and creates a new LP row.
    r2 = store.apply(
        "batch-2",
        [_sol_ring(quantity=1), _sol_ring(condition="LP", quantity=1)],
        source="scan:photo2.jpg",
        source_hash="sha-photo-2",
        timestamp="2026-12-28T11:00:00+00:00",
    )
    assert r2.applied is True
    rows_after = store.read_rows()
    assert len(rows_after) == 3
    nm_nonfoil = [r for r in rows_after if r.finish == "nonfoil" and r.condition == "NM"][0]
    assert nm_nonfoil.quantity == 4


def test_apply_is_idempotent_on_batch_id_and_source_hash(tmp_path: Path) -> None:
    store = CollectionStore(tmp_path)

    first = store.apply(
        "batch-1",
        [_sol_ring(quantity=2)],
        source="scan:photo1.jpg",
        source_hash="deadbeef1234",
    )
    assert first.applied is True

    dup_id = store.apply(
        "batch-1",
        [_sol_ring(quantity=2)],
        source="scan:photo1.jpg",
        source_hash="different-hash",
    )
    assert dup_id.applied is False
    assert dup_id.skipped_duplicate is True

    dup_hash = store.apply(
        "batch-2",
        [_sol_ring(quantity=2)],
        source="scan:photo1-copy.jpg",
        source_hash="deadbeef1234",
    )
    assert dup_hash.applied is False
    assert dup_hash.skipped_duplicate is True

    assert store.read_rows()[0].quantity == 2
    assert len(store.read_ledger()) == 1


def test_undo_reverses_batch_preserves_append_only_ledger_and_allows_reapply(
    tmp_path: Path,
) -> None:
    store = CollectionStore(tmp_path)

    store.apply("batch-1", [_sol_ring(quantity=2)], source="manual", source_hash="h1")
    store.apply(
        "batch-2",
        [_sol_ring(quantity=1), _sol_ring(finish="foil", quantity=1)],
        source="manual",
        source_hash="h2",
    )

    undo_res = store.undo("batch-2")
    assert undo_res.target_batch_id == "batch-2"
    assert undo_res.cards_removed == 2
    assert undo_res.rows_changed == 2

    rows = store.read_rows()
    assert len(rows) == 1
    assert rows[0].finish == "nonfoil"
    assert rows[0].quantity == 2

    # Ledger stays append-only: 2 apply + 1 undo = 3 lines.
    ledger = store.read_ledger()
    assert [e.action for e in ledger] == ["apply", "apply", "undo"]
    assert ledger[-1].target_batch_id == "batch-2"

    # Double undo fails loudly.
    with pytest.raises(ValueError, match="already been undone"):
        store.undo("batch-2")

    # Unknown batch fails loudly.
    with pytest.raises(KeyError, match="not found"):
        store.undo("no-such-batch")

    # Once undone, the same source_hash / batch_id can be re-applied cleanly.
    reapply = store.apply(
        "batch-2",
        [_sol_ring(quantity=1)],
        source="manual",
        source_hash="h2",
    )
    assert reapply.applied is True
    assert store.read_rows()[0].quantity == 3
