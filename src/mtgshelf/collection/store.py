"""Transactional read, write, apply, and undo for collection.csv + ledger.jsonl.

Hard invariant (AGENTS.md): all mutations to ``collection.csv`` go through
``CollectionStore.apply`` or ``CollectionStore.undo`` so ``ledger.jsonl`` stays
an exact, reversible audit log.
"""

from __future__ import annotations

import csv
import os
import tempfile
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path

from pydantic import BaseModel

from mtgshelf.collection.ledger import (
    LedgerDelta,
    LedgerEntry,
    append_ledger_entry,
    read_ledger,
)
from mtgshelf.collection.models import (
    COLLECTION_COLUMNS,
    CollectionKey,
    CollectionRow,
    Condition,
    Finish,
)
from mtgshelf.config import get_data_dir


class PendingAddition(BaseModel):
    """One confirmed card addition passed into ``CollectionStore.apply``."""

    scryfall_id: str
    name: str
    set: str
    collector_number: str
    finish: Finish = "nonfoil"
    quantity: int = 1
    condition: Condition = "NM"
    language: str = "en"
    location: str = ""


class ApplyResult(BaseModel):
    """Outcome summary returned by ``CollectionStore.apply``."""

    batch_id: str
    applied: bool
    skipped_duplicate: bool = False
    reason: str = ""
    rows_changed: int = 0
    cards_added: int = 0


class UndoResult(BaseModel):
    """Outcome summary returned by ``CollectionStore.undo``."""

    undo_batch_id: str
    target_batch_id: str
    rows_changed: int
    cards_removed: int


class CollectionStore:
    """Manages ``collection.csv`` and ``ledger.jsonl`` inside ``data_dir``."""

    def __init__(self, data_dir: Path | str | None = None) -> None:
        self.data_dir = get_data_dir(data_dir)
        self.collection_path = self.data_dir / "collection.csv"
        self.ledger_path = self.data_dir / "ledger.jsonl"

    def read_rows(self) -> list[CollectionRow]:
        """Load all rows from ``collection.csv`` in deterministic order."""
        if not self.collection_path.exists():
            return []
        rows: list[CollectionRow] = []
        with self.collection_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames is None:
                return []
            missing = set(COLLECTION_COLUMNS) - set(reader.fieldnames)
            if missing:
                raise ValueError(
                    f"collection.csv is missing required column(s): {sorted(missing)}"
                )
            for raw in reader:
                rows.append(
                    CollectionRow(
                        scryfall_id=raw["scryfall_id"],
                        name=raw["name"],
                        set=raw["set"],
                        collector_number=raw["collector_number"],
                        finish=raw["finish"],  # type: ignore[arg-type]
                        quantity=int(raw["quantity"]),
                        condition=raw["condition"],  # type: ignore[arg-type]
                        language=raw["language"],
                        location=raw["location"],
                        added_at=raw["added_at"],
                        batch_id=raw["batch_id"],
                    )
                )
        rows.sort(key=lambda r: r.sort_key())
        return rows

    def read_ledger(self) -> list[LedgerEntry]:
        return read_ledger(self.ledger_path)

    def _active_applied_batches(self, entries: list[LedgerEntry]) -> dict[str, LedgerEntry]:
        """Return currently active (applied and not undone) batches by batch_id."""
        active: dict[str, LedgerEntry] = {}
        for entry in entries:
            if entry.action == "apply":
                active[entry.batch_id] = entry
            elif entry.action == "undo" and entry.target_batch_id:
                active.pop(entry.target_batch_id, None)
        return active

    def _write_rows_atomic(self, rows: list[CollectionRow]) -> None:
        """Atomically write ``collection.csv`` with canonical columns and sort order."""
        self.collection_path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(rows, key=lambda r: r.sort_key())

        fd, tmp_name = tempfile.mkstemp(
            prefix="collection.csv.",
            suffix=".tmp",
            dir=str(self.collection_path.parent),
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with tmp_path.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(COLLECTION_COLUMNS))
                writer.writeheader()
                for row in ordered:
                    writer.writerow(row.to_csv_dict())
            os.replace(tmp_path, self.collection_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise

    def apply(
        self,
        batch_id: str,
        additions: list[PendingAddition],
        *,
        source: str,
        source_hash: str | None = None,
        timestamp: str | None = None,
    ) -> ApplyResult:
        """Apply confirmed additions to ``collection.csv`` and append to ``ledger.jsonl``.

        Idempotent on both ``batch_id`` and active ``source_hash`` (so applying
        the same scan photo or batch twice does nothing).
        """
        batch_id = batch_id.strip()
        if not batch_id:
            raise ValueError("batch_id cannot be empty.")

        entries = self.read_ledger()
        active_batches = self._active_applied_batches(entries)

        if batch_id in active_batches:
            return ApplyResult(
                batch_id=batch_id,
                applied=False,
                skipped_duplicate=True,
                reason=f"Batch '{batch_id}' is already applied.",
            )

        if source_hash:
            for existing in active_batches.values():
                if existing.source_hash == source_hash:
                    return ApplyResult(
                        batch_id=batch_id,
                        applied=False,
                        skipped_duplicate=True,
                        reason=(
                            f"Source hash '{source_hash[:12]}...' was already applied "
                            f"in batch '{existing.batch_id}'."
                        ),
                    )

        if not additions:
            return ApplyResult(
                batch_id=batch_id,
                applied=False,
                reason="No cards to apply.",
            )

        now = timestamp or datetime.now(UTC).isoformat()

        # Coalesce duplicate keys inside the same batch before mutating state.
        coalesced: dict[CollectionKey, LedgerDelta] = {}
        for item in additions:
            if item.quantity <= 0:
                raise ValueError(
                    f"Quantity must be positive for '{item.name}' (got {item.quantity})."
                )
            key: CollectionKey = (
                item.scryfall_id.strip(),
                item.finish,
                item.condition,
                item.language.strip().lower(),
                item.location.strip(),
            )
            if key in coalesced:
                coalesced[key].quantity_delta += item.quantity
            else:
                coalesced[key] = LedgerDelta(
                    scryfall_id=key[0],
                    name=item.name.strip(),
                    set=item.set.strip().lower(),
                    collector_number=item.collector_number.strip(),
                    finish=key[1],
                    quantity_delta=item.quantity,
                    condition=key[2],
                    language=key[3],
                    location=key[4],
                )

        existing_map: dict[CollectionKey, CollectionRow] = {
            row.key: row for row in self.read_rows()
        }

        deltas = list(coalesced.values())
        for delta in deltas:
            key = (
                delta.scryfall_id,
                delta.finish,
                delta.condition,
                delta.language,
                delta.location,
            )
            if key in existing_map:
                row = existing_map[key]
                existing_map[key] = row.model_copy(
                    update={"quantity": row.quantity + delta.quantity_delta}
                )
            else:
                existing_map[key] = CollectionRow(
                    scryfall_id=delta.scryfall_id,
                    name=delta.name,
                    set=delta.set,
                    collector_number=delta.collector_number,
                    finish=delta.finish,
                    quantity=delta.quantity_delta,
                    condition=delta.condition,
                    language=delta.language,
                    location=delta.location,
                    added_at=now,
                    batch_id=batch_id,
                )

        entry = LedgerEntry(
            batch_id=batch_id,
            action="apply",
            timestamp=now,
            source=source,
            source_hash=source_hash,
            items=deltas,
        )

        # Write collection atomically first, then append ledger entry.
        self._write_rows_atomic(list(existing_map.values()))
        append_ledger_entry(self.ledger_path, entry)

        return ApplyResult(
            batch_id=batch_id,
            applied=True,
            rows_changed=len(deltas),
            cards_added=sum(d.quantity_delta for d in deltas),
            reason="Applied batch and appended ledger entry.",
        )

    def undo(self, target_batch_id: str, *, timestamp: str | None = None) -> UndoResult:
        """Reverse a previously applied batch and log the undo in ``ledger.jsonl``."""
        target_batch_id = target_batch_id.strip()
        entries = self.read_ledger()
        active_batches = self._active_applied_batches(entries)

        if target_batch_id not in active_batches:
            ever_applied = any(
                e.action == "apply" and e.batch_id == target_batch_id for e in entries
            )
            if ever_applied:
                raise ValueError(f"Batch '{target_batch_id}' has already been undone.")
            raise KeyError(f"Batch '{target_batch_id}' not found in ledger.")

        target = active_batches[target_batch_id]
        existing_map: dict[CollectionKey, CollectionRow] = {
            row.key: row for row in self.read_rows()
        }

        undo_deltas: list[LedgerDelta] = []
        for delta in target.items:
            key: CollectionKey = (
                delta.scryfall_id,
                delta.finish,
                delta.condition,
                delta.language,
                delta.location,
            )
            if key not in existing_map:
                raise ValueError(
                    f"Cannot undo batch '{target_batch_id}': row '{delta.name}' "
                    f"({delta.set} #{delta.collector_number}) is missing from collection.csv."
                )
            current = existing_map[key]
            new_qty = current.quantity - delta.quantity_delta
            if new_qty < 0:
                raise ValueError(
                    f"Cannot undo batch '{target_batch_id}': quantity for '{delta.name}' "
                    f"would drop below zero ({current.quantity} - {delta.quantity_delta})."
                )
            if new_qty == 0:
                del existing_map[key]
            else:
                existing_map[key] = current.model_copy(update={"quantity": new_qty})

            undo_deltas.append(
                delta.model_copy(update={"quantity_delta": -delta.quantity_delta})
            )

        now = timestamp or datetime.now(UTC).isoformat()
        undo_batch_id = f"undo-{target_batch_id}"
        undo_entry = LedgerEntry(
            batch_id=undo_batch_id,
            action="undo",
            timestamp=now,
            source=f"undo:{target_batch_id}",
            target_batch_id=target_batch_id,
            items=undo_deltas,
        )

        self._write_rows_atomic(list(existing_map.values()))
        append_ledger_entry(self.ledger_path, undo_entry)

        return UndoResult(
            undo_batch_id=undo_batch_id,
            target_batch_id=target_batch_id,
            rows_changed=len(undo_deltas),
            cards_removed=sum(d.quantity_delta for d in target.items),
        )
