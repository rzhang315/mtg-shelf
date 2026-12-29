"""Step 2 tests: Moxfield/ManaBox/Archidekt/text import, export, round-trips, and CLI."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from typer.testing import CliRunner

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cli import app
from mtgshelf.collection.store import CollectionStore
from mtgshelf.io.moxfield import MOXFIELD_HEADERS, export_moxfield_csv, parse_moxfield_csv
from mtgshelf.io.text import export_moxfield_text, parse_deck_text

FIXTURES_DIR = Path(__file__).parent / "fixtures"
runner = CliRunner()


def _normalize_moxfield_csv_for_compare(csv_text: str) -> list[dict[str, str]]:
    """Compare all semantic Moxfield CSV columns (ignoring dynamic Last Modified timestamp)."""
    reader = csv.DictReader(io.StringIO(csv_text))
    assert tuple(reader.fieldnames or ()) == MOXFIELD_HEADERS
    rows = []
    for row in reader:
        cleaned = dict(row)
        cleaned["Last Modified"] = ""
        rows.append(cleaned)
    rows.sort(key=lambda r: (r["Name"], r["Edition"], r["Collector Number"], r["Foil"]))
    return rows


def test_step2_moxfield_export_round_trips_unchanged(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    fixture_csv = FIXTURES_DIR / "moxfield_sample.csv"
    original_text = fixture_csv.read_text(encoding="utf-8")

    imp = runner.invoke(
        app,
        ["import", str(fixture_csv), "--from", "moxfield", "--data-dir", str(data_dir)],
    )
    assert imp.exit_code == 0, imp.output
    assert "5 cards across 4 row(s)" in imp.output

    exported_path = tmp_path / "moxfield_out.csv"
    exp = runner.invoke(
        app,
        [
            "export",
            "--to",
            "moxfield",
            "--output",
            str(exported_path),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert exp.exit_code == 0, exp.output

    exported_text = exported_path.read_text(encoding="utf-8")
    exported_norm = _normalize_moxfield_csv_for_compare(exported_text)
    original_norm = _normalize_moxfield_csv_for_compare(original_text)
    assert exported_norm == original_norm
    # Re-parsing the exported CSV produces the exact same ImportRows.
    assert parse_moxfield_csv(exported_text) == parse_moxfield_csv(original_text)


def test_moxfield_deck_text_import_and_exact_round_trip(sample_cards_db: Path) -> None:
    data_dir = sample_cards_db.parent.parent
    fixture_txt = FIXTURES_DIR / "moxfield_deck_text_sample.txt"
    original_text = fixture_txt.read_text(encoding="utf-8")

    imp = runner.invoke(
        app,
        [
            "import",
            str(fixture_txt),
            "--from",
            "text",
            "--location",
            "Starter Deck",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert imp.exit_code == 0, imp.output
    assert "7 cards across 5 row(s)" in imp.output

    exp = runner.invoke(
        app,
        ["export", "--to", "text", "--data-dir", str(data_dir)],
    )
    assert exp.exit_code == 0, exp.output
    assert exp.output == original_text


def test_manabox_skips_wishlists_by_default_and_round_trips(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    fixture_csv = FIXTURES_DIR / "manabox_sample.csv"

    imp = runner.invoke(
        app,
        ["import", str(fixture_csv), "--from", "manabox", "--data-dir", str(data_dir)],
    )
    assert imp.exit_code == 0, imp.output
    normalized_out = " ".join(imp.output.split())
    assert "3 cards across 2 row(s)" in normalized_out
    assert "1 non-binder rows skipped" in normalized_out

    store = CollectionStore(data_dir)
    rows = store.read_rows()
    assert {r.name for r in rows} == {"Sol Ring", "Swords to Plowshares"}
    assert {r.location for r in rows} == {"Trade Binder"}

    out_path = tmp_path / "manabox_out.csv"
    exp = runner.invoke(
        app,
        ["export", "--to", "manabox", "--output", str(out_path), "--data-dir", str(data_dir)],
    )
    assert exp.exit_code == 0, exp.output
    exported_rows = list(csv.DictReader(io.StringIO(out_path.read_text(encoding="utf-8"))))
    assert len(exported_rows) == 2
    by_name = {r["Name"]: r for r in exported_rows}
    assert by_name["Sol Ring"]["Foil"] == "foil"
    assert by_name["Sol Ring"]["Set name"] == "Commander Legends"
    assert by_name["Swords to Plowshares"]["Condition"] == "lightly_played"


def test_archidekt_import_export_and_cli_undo_status(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    fixture_csv = FIXTURES_DIR / "archidekt_sample.csv"

    imp = runner.invoke(
        app,
        [
            "import",
            str(fixture_csv),
            "--from",
            "archidekt",
            "--batch-id",
            "arch-batch-1",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert imp.exit_code == 0, imp.output

    status = runner.invoke(app, ["status", "--data-dir", str(data_dir)])
    assert status.exit_code == 0, status.output
    assert "2" in status.output

    exp = runner.invoke(app, ["export", "--to", "archidekt", "--data-dir", str(data_dir)])
    assert exp.exit_code == 0, exp.output
    assert "Lim-Dûl's Vault" in exp.output
    assert "Rhystic Study" in exp.output

    undo = runner.invoke(app, ["undo", "arch-batch-1", "--data-dir", str(data_dir)])
    assert undo.exit_code == 0, undo.output
    assert "removed 2 card(s)" in undo.output

    store = CollectionStore(data_dir)
    assert store.read_rows() == []


def test_import_fails_closed_on_ambiguous_or_unknown_row(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    bad_txt = tmp_path / "ambiguous.txt"
    bad_txt.write_text(
        "1 Sol Ring (CMR) 472\n1 Rhystic Study (CMR) 472\n",
        encoding="utf-8",
    )

    res = runner.invoke(
        app,
        ["import", str(bad_txt), "--from", "text", "--data-dir", str(data_dir)],
    )
    assert res.exit_code == 1
    assert "ambiguous" in res.output

    # Nothing may reach collection.csv or ledger.jsonl when any row is unresolved.
    store = CollectionStore(data_dir)
    assert store.read_rows() == []
    assert store.read_ledger() == []


def test_parse_deck_text_handles_real_moxfield_set_codes_and_sections() -> None:
    sample = """
    // Sample Commander list
    Commander
    1 Obeka, Brute Chronologist (CMR) 289

    Deck
    1 Abrade (VOW) 139 *F*
    1 Brainstorm (2XM) 44
    1 Identity Thief (PEMN) 64 *F*
    9 Island (TLA) 283
    1 Izzet Charm (2X2) 230
    """
    rows = parse_deck_text(sample)
    assert len(rows) == 6
    assert sum(r.quantity for r in rows) == 14
    assert rows[1].set_code == "vow" and rows[1].finish == "foil"
    assert rows[2].set_code == "2xm" and rows[2].collector_number == "44"
    assert rows[3].set_code == "pemn" and rows[3].finish == "foil"
    assert rows[4].quantity == 9 and rows[4].set_code == "tla"

    # Also verify export_moxfield_csv / export_moxfield_text handle empty input cleanly.
    assert export_moxfield_text([]) == ""
    assert export_moxfield_csv([]).strip().startswith('"Count"')


def test_catalog_used_during_direct_text_roundtrip(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        assert catalog.get_by_scryfall_id("58b26011-e25f-4be6-b159-5501a18dc672") is not None
