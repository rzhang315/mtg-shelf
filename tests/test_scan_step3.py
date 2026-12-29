"""Step 3 tests: photo scan schema, Gemini mock, 20-card wrong-read flagging, and apply."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
from typer.testing import CliRunner

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cli import app
from mtgshelf.collection.store import CollectionStore
from mtgshelf.scan.gemini import load_scan_prompt, scan_photo_with_gemini
from mtgshelf.scan.resolve import apply_scan_batch, resolve_scan_batch
from mtgshelf.scan.schema import (
    ScanBatch,
    ScannedCard,
    compute_file_sha256,
    load_scan_batch,
    save_scan_batch,
)

runner = CliRunner()


def test_scan_prompt_and_gemini_mock_transport(tmp_path: Path) -> None:
    prompt = load_scan_prompt()
    assert "unreadable" in prompt
    assert "JSON" in prompt

    photo = tmp_path / "IMG_0412.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg-data")

    mock_json = json.dumps(
        {
            "cards": [
                {
                    "position": "row1-col1",
                    "name_read": "Sol Ring",
                    "set_read": "cmr",
                    "number_read": "472",
                    "foil_guess": False,
                    "language": "en",
                    "read_confidence": 0.94,
                    "note": "",
                },
                {
                    "position": "row1-col2",
                    "name_read": "Arcane Signet",
                    "set_read": "unreadable",
                    "number_read": "unreadable",
                    "foil_guess": True,
                    "language": "en",
                    "read_confidence": 0.62,
                    "note": "glare on bottom-left",
                },
            ]
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "test-key"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": mock_json}]}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        batch = scan_photo_with_gemini(photo, api_key="test-key", client=client)

    assert batch.photo == "IMG_0412.jpg"
    assert batch.photo_sha256 == compute_file_sha256(photo)
    assert len(batch.cards) == 2
    assert batch.cards[0].name_read == "Sol Ring"
    assert batch.cards[1].set_read == "unreadable"


def test_step3_twenty_card_test_flags_every_wrong_read(sample_cards_db: Path) -> None:
    """Step 3 acceptance bar: in a 20-card test, every wrong read is flagged."""
    # 10 clean, accurate reads (should resolve as exact)
    good_reads = [
        ScannedCard(
            position="p1",
            name_read="Sol Ring",
            set_read="cmr",
            number_read="472",
            read_confidence=0.95,
        ),
        ScannedCard(
            position="p2",
            name_read="Sol Ring",
            set_read="c21",
            number_read="263",
            read_confidence=0.92,
        ),
        ScannedCard(
            position="p3",
            name_read="Arcane Signet",
            set_read="cmr",
            number_read="297",
            read_confidence=0.96,
        ),
        ScannedCard(
            position="p4",
            name_read="Swords to Plowshares",
            set_read="mkc",
            number_read="88",
            read_confidence=0.91,
        ),
        ScannedCard(
            position="p5",
            name_read="Rhystic Study",
            set_read="pcy",
            number_read="45",
            read_confidence=0.93,
        ),
        ScannedCard(
            position="p6",
            name_read="Bala Ged Recovery",
            set_read="znr",
            number_read="180",
            read_confidence=0.89,
        ),
        ScannedCard(
            position="p7",
            name_read="Lim-Dul's Vault",
            set_read="all",
            number_read="114",
            read_confidence=0.88,
        ),
        ScannedCard(
            position="p8",
            name_read="Command Tower",
            set_read="cmr",
            number_read="350a",
            read_confidence=0.94,
        ),
        ScannedCard(
            position="p9",
            name_read="Forest",
            set_read="znr",
            number_read="278",
            read_confidence=0.97,
        ),
        ScannedCard(
            position="p10",
            name_read="Sol Ring",
            set_read="CMR",
            number_read="0472",
            read_confidence=0.90,
        ),
    ]

    # 10 intentionally wrong / flawed reads (EVERY ONE must be flagged != "exact")
    wrong_reads = [
        # 1. Name disagrees with set+number (Sol Ring printing read as Arcane Signet)
        ScannedCard(
            position="w1",
            name_read="Arcane Signet",
            set_read="cmr",
            number_read="472",
            read_confidence=0.95,
        ),
        # 2. Wrong collector number for valid set (falls back to name_only)
        ScannedCard(
            position="w2",
            name_read="Sol Ring",
            set_read="cmr",
            number_read="999",
            read_confidence=0.91,
        ),
        # 3. Wrong set code for valid card (falls back to name_only)
        ScannedCard(
            position="w3",
            name_read="Rhystic Study",
            set_read="cmr",
            number_read="45",
            read_confidence=0.90,
        ),
        # 4. Unreadable set & collector number (name_only)
        ScannedCard(
            position="w4",
            name_read="Sol Ring",
            set_read="unreadable",
            number_read="unreadable",
            read_confidence=0.80,
        ),
        # 5. Misspelled card name with valid set+number (ambiguous)
        ScannedCard(
            position="w5",
            name_read="Swords to Plowshare",
            set_read="mkc",
            number_read="88",
            read_confidence=0.92,
        ),
        # 6. Completely garbled name & bad set/number (not_found)
        ScannedCard(
            position="w6",
            name_read="Sl Rng",
            set_read="zzz",
            number_read="001",
            read_confidence=0.40,
        ),
        # 7. Everything unreadable (not_found)
        ScannedCard(
            position="w7",
            name_read="unreadable",
            set_read="unreadable",
            number_read="unreadable",
            read_confidence=0.10,
        ),
        # 8. Low-confidence read even though fields match (flagged ambiguous for human check)
        ScannedCard(
            position="w8",
            name_read="Arcane Signet",
            set_read="cmr",
            number_read="297",
            read_confidence=0.45,
        ),
        # 9. Swapped collector number pointing to another card in the same set (ambiguous)
        ScannedCard(
            position="w9",
            name_read="Command Tower",
            set_read="cmr",
            number_read="297",
            read_confidence=0.94,
        ),
        # 10. Nonexistent card name with unreadable set/number (not_found)
        ScannedCard(
            position="w10",
            name_read="Black Lotus",
            set_read="unreadable",
            number_read="unreadable",
            read_confidence=0.85,
        ),
    ]

    batch = ScanBatch(
        batch_id="2026-12-28-20test",
        photo="inbox/test_20.jpg",
        photo_sha256="a" * 64,
        cards=good_reads + wrong_reads,
    )
    assert len(batch.cards) == 20

    with CardCatalog(sample_cards_db) as catalog:
        resolved = resolve_scan_batch(batch, catalog)

    by_pos = {c.position: c for c in resolved.cards}

    for i in range(1, 11):
        card = by_pos[f"p{i}"]
        assert card.match == "exact", f"p{i} should be exact, got {card.match}: {card.note}"
        assert card.resolved_scryfall_id is not None

    for i in range(1, 11):
        card = by_pos[f"w{i}"]
        assert card.match != "exact", f"Wrong read w{i} was falsely marked exact!"
        assert card.resolved_scryfall_id is None

    # Spot-check specific statuses
    assert by_pos["w1"].match == "ambiguous"
    assert by_pos["w2"].match == "name_only"
    assert by_pos["w4"].match == "name_only"
    assert len(by_pos["w4"].candidates) == 2
    assert by_pos["w6"].match == "not_found"
    assert by_pos["w8"].match == "ambiguous"


def test_apply_blocks_unapproved_non_exact_and_prevents_duplicate_photo(
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    store = CollectionStore(data_dir)

    batch = ScanBatch(
        batch_id="2026-12-28-abc123",
        photo="inbox/IMG_0001.jpg",
        photo_sha256="f" * 64,
        cards=[
            ScannedCard(
                position="row1-col1",
                name_read="Sol Ring",
                set_read="cmr",
                number_read="472",
                foil_guess=True,
                read_confidence=0.95,
            ),
            ScannedCard(
                position="row1-col2",
                name_read="Sol Ring",
                set_read="unreadable",
                number_read="unreadable",
                read_confidence=0.80,
            ),
        ],
    )

    with CardCatalog(sample_cards_db) as catalog:
        resolved = resolve_scan_batch(batch, catalog)
        # Attempt 1: unapproved name_only blocks the whole batch.
        blocked = apply_scan_batch(resolved, store, catalog, location="Shoebox")
        assert blocked.apply_result.applied is False
        assert len(blocked.flagged_unapproved) == 1
        assert store.read_rows() == []

        # User reviews row1-col2 and picks the c21 printing explicitly.
        resolved.cards[1].resolved_scryfall_id = "4cbc6901-6a4a-4d0a-83ea-7eefa3b35021"
        resolved.cards[1].approved = True

        applied = apply_scan_batch(resolved, store, catalog, location="Shoebox")
        assert applied.apply_result.applied is True
        assert applied.apply_result.cards_added == 2
        assert len(store.read_rows()) == 2
        finishes = {r.set: r.finish for r in store.read_rows()}
        assert finishes == {"cmr": "foil", "c21": "nonfoil"}

        # Applying the same photo twice (even with a different batch_id) does nothing!
        duplicate_batch = resolved.model_copy(update={"batch_id": "2026-12-28-retry"})
        second = apply_scan_batch(duplicate_batch, store, catalog, location="Shoebox")
        assert second.apply_result.applied is False
        assert second.apply_result.skipped_duplicate is True
        assert sum(r.quantity for r in store.read_rows()) == 2


def test_cli_scan_template_resolve_and_apply_journey(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    photo = tmp_path / "photo1.jpg"
    photo.write_bytes(b"fake-photo-bytes")

    scan_res = runner.invoke(
        app,
        ["scan", str(photo), "--template", "--data-dir", str(data_dir)],
    )
    assert scan_res.exit_code == 0, scan_res.output

    scans_dir = data_dir / "scans"
    batch_files = list(scans_dir.glob("*.json"))
    assert len(batch_files) == 1
    batch_path = batch_files[0]

    # Agent fills the batch JSON with 2 exact cards.
    batch = load_scan_batch(batch_path)
    batch.cards = [
        ScannedCard(
            position="row1-col1",
            name_read="Arcane Signet",
            set_read="cmr",
            number_read="297",
            read_confidence=0.96,
        ),
        ScannedCard(
            position="row1-col2",
            name_read="Rhystic Study",
            set_read="pcy",
            number_read="45",
            read_confidence=0.91,
        ),
    ]
    save_scan_batch(batch, batch_path)

    res_cmd = runner.invoke(
        app,
        ["resolve", str(batch_path), "--data-dir", str(data_dir)],
    )
    assert res_cmd.exit_code == 0, res_cmd.output
    assert "exact" in res_cmd.output

    apply_cmd = runner.invoke(
        app,
        ["apply", str(batch_path), "--location", "Scan Box", "--data-dir", str(data_dir)],
    )
    assert apply_cmd.exit_code == 0, apply_cmd.output
    assert "2 cards" in " ".join(apply_cmd.output.split())

    store = CollectionStore(data_dir)
    assert {r.name for r in store.read_rows()} == {"Arcane Signet", "Rhystic Study"}
