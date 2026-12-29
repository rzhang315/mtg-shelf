"""Match scanned card rows against cards.sqlite and apply confirmed rows safely."""

from __future__ import annotations

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting
from mtgshelf.collection.models import Finish
from mtgshelf.collection.store import ApplyResult, CollectionStore, PendingAddition
from mtgshelf.scan.schema import ScanBatch, ScanCandidate, ScannedCard

DEFAULT_MIN_EXACT_CONFIDENCE = 0.70


class BatchApplySummary(BaseModel):
    """Summary returned when applying a reviewed scan batch."""

    batch_id: str
    apply_result: ApplyResult
    flagged_unapproved: list[ScannedCard] = Field(default_factory=list)


def _to_candidate(card: CardPrinting) -> ScanCandidate:
    return ScanCandidate(
        scryfall_id=card.scryfall_id,
        name=card.name,
        set_code=card.set_code,
        collector_number=card.collector_number,
        released_at=card.released_at,
        price_usd=card.price_usd,
    )


def resolve_scan_batch(
    batch: ScanBatch,
    catalog: CardCatalog,
    *,
    min_exact_confidence: float = DEFAULT_MIN_EXACT_CONFIDENCE,
) -> ScanBatch:
    """Resolve every card in ``batch`` against local ``cards.sqlite``.

    Hard invariants:
    - Set + collector number must match a unique printing AND the card name must
      agree to receive ``match = "exact"``.
    - If ``read_confidence < min_exact_confidence``, even a matching row is
      downgraded to ``ambiguous`` so the user reviews low-confidence reads.
    - Never guesses a printing for ``name_only``, ``ambiguous``, or ``not_found``.
    - Preserves already user-approved non-exact selections if ``approved=True``
      and ``resolved_scryfall_id`` already exists in the catalog.
    """
    resolved_cards: list[ScannedCard] = []

    for row in batch.cards:
        # Preserve explicit user confirmation from a prior review pass.
        if row.approved is True and row.resolved_scryfall_id:
            confirmed = catalog.get_by_scryfall_id(row.resolved_scryfall_id)
            if confirmed is not None:
                resolved_cards.append(row)
                continue

        lookup = catalog.resolve_printing(
            set_code=row.set_read,
            collector_number=row.number_read,
            name=row.name_read,
        )
        candidates = [_to_candidate(c) for c in lookup.candidates]

        if lookup.status == "exact" and lookup.card is not None:
            if row.read_confidence < min_exact_confidence:
                note = (
                    f"Low read confidence ({row.read_confidence:.2f} < "
                    f"{min_exact_confidence:.2f}); confirm {lookup.card.name} "
                    f"({lookup.card.set_code} #{lookup.card.collector_number})."
                )
                resolved_cards.append(
                    row.model_copy(
                        update={
                            "resolved_scryfall_id": None,
                            "match": "ambiguous",
                            "note": note,
                            "candidates": candidates,
                        }
                    )
                )
            else:
                resolved_cards.append(
                    row.model_copy(
                        update={
                            "resolved_scryfall_id": lookup.card.scryfall_id,
                            "match": "exact",
                            "note": row.note or lookup.reason,
                            "candidates": candidates,
                        }
                    )
                )
        else:
            resolved_cards.append(
                row.model_copy(
                    update={
                        "resolved_scryfall_id": None,
                        "match": lookup.status,
                        "note": lookup.reason,
                        "candidates": candidates,
                    }
                )
            )

    return batch.model_copy(update={"cards": resolved_cards})


def apply_scan_batch(
    batch: ScanBatch,
    store: CollectionStore,
    catalog: CardCatalog,
    *,
    location: str = "",
    allow_partial: bool = False,
) -> BatchApplySummary:
    """Apply confirmed scan rows to ``collection.csv`` via ``CollectionStore.apply``.

    Any row whose ``match != "exact"`` MUST have ``approved=True`` and a valid
    ``resolved_scryfall_id``. Unless ``allow_partial=True``, the presence of any
    unapproved non-exact row blocks applying the entire batch so wrong reads
    cannot slip silently into ``collection.csv``.
    """
    additions: list[PendingAddition] = []
    flagged: list[ScannedCard] = []

    for row in batch.cards:
        # User explicitly rejected this row during review.
        if row.approved is False:
            continue

        is_confirmed_exact = row.match == "exact" and row.resolved_scryfall_id is not None
        is_user_approved = row.approved is True and row.resolved_scryfall_id is not None

        if not (is_confirmed_exact or is_user_approved):
            flagged.append(row)
            continue

        assert row.resolved_scryfall_id is not None
        printing = catalog.get_by_scryfall_id(row.resolved_scryfall_id)
        if printing is None:
            flagged.append(
                row.model_copy(
                    update={
                        "note": f"Resolved Scryfall ID '{row.resolved_scryfall_id}' not in cache."
                    }
                )
            )
            continue

        finish: Finish = row.finish or ("foil" if row.foil_guess else "nonfoil")
        additions.append(
            PendingAddition(
                scryfall_id=printing.scryfall_id,
                name=printing.name,
                set=printing.set_code,
                collector_number=printing.collector_number,
                finish=finish,
                quantity=1,
                condition=row.condition,
                language=row.language or "en",
                location=row.location or location,
            )
        )

    if flagged and not allow_partial:
        return BatchApplySummary(
            batch_id=batch.batch_id,
            apply_result=ApplyResult(
                batch_id=batch.batch_id,
                applied=False,
                reason=(
                    f"{len(flagged)} row(s) are not exact and need user approval before applying."
                ),
            ),
            flagged_unapproved=flagged,
        )

    result = store.apply(
        batch.batch_id,
        additions,
        source=f"scan:{batch.photo}",
        source_hash=batch.photo_sha256,
    )
    return BatchApplySummary(
        batch_id=batch.batch_id,
        apply_result=result,
        flagged_unapproved=flagged,
    )
