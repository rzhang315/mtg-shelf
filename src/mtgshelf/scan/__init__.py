"""Photo scanning, Gemini API extraction, and Scryfall batch resolution."""

from mtgshelf.scan.resolve import (
    BatchApplySummary,
    apply_scan_batch,
    resolve_scan_batch,
)
from mtgshelf.scan.schema import (
    ScanBatch,
    ScanCandidate,
    ScanMatchStatus,
    ScannedCard,
    compute_file_sha256,
    load_scan_batch,
    save_scan_batch,
)

__all__ = [
    "BatchApplySummary",
    "ScanBatch",
    "ScanCandidate",
    "ScanMatchStatus",
    "ScannedCard",
    "apply_scan_batch",
    "compute_file_sha256",
    "load_scan_batch",
    "resolve_scan_batch",
    "save_scan_batch",
]
