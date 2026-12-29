"""Step 1 tests: offline SQLite lookup and CLI verification."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cli import app

runner = CliRunner()


@pytest.mark.parametrize(
    ("set_code", "collector_number", "expected_name", "expected_id"),
    [
        ("cmr", "472", "Sol Ring", "58b26011-e25f-4be6-b159-5501a18dc672"),
        ("cmr", "297", "Arcane Signet", "e18db414-3434-4301-8301-937016e4a08d"),
        ("mkc", "88", "Swords to Plowshares", "9bb9b4c4-0b7f-4a47-9357-7fd5f8f9b7d1"),
        ("pcy", "45", "Rhystic Study", "d6914dba-0d27-4055-ac34-b3ebf5802221"),
        (
            "znr",
            "180",
            "Bala Ged Recovery // Bala Ged Sanctuary",
            "c5cb3052-358d-44a7-8cfd-cd31b236494a",
        ),
        ("all", "114", "Lim-Dûl's Vault", "c2c2b2f5-f3f6-44db-a169-67eb01297704"),
        ("cmr", "350a", "Command Tower", "7e68c4ed-e61b-460d-9b1f-3442a1675803"),
    ],
)
def test_step1_fixture_cards_resolve_by_set_and_number(
    sample_cards_db: Path,
    set_code: str,
    collector_number: str,
    expected_name: str,
    expected_id: str,
) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        result = catalog.resolve_printing(
            set_code=set_code,
            collector_number=collector_number,
        )
    assert result.status == "exact"
    assert result.card is not None
    assert result.card.name == expected_name
    assert result.card.scryfall_id == expected_id


def test_case_insensitive_and_leading_zero_collector_number(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        sol_ring = catalog.resolve_printing(
            set_code="CMR",
            collector_number="0472",
            name="sol ring",
        )
        tower = catalog.resolve_printing(
            set_code="CMR",
            collector_number="350A",
            name="Command Tower",
        )
    assert sol_ring.status == "exact"
    assert sol_ring.card is not None
    assert sol_ring.card.collector_number == "472"
    assert tower.status == "exact"
    assert tower.card is not None
    assert tower.card.collector_number == "350a"


def test_dfc_front_face_and_diacritic_matching(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        dfc = catalog.resolve_printing(
            set_code="znr",
            collector_number="180",
            name="Bala Ged Recovery",
        )
        vault = catalog.resolve_printing(
            set_code="all",
            collector_number="114",
            name="Lim-Dul's Vault",
        )
    assert dfc.status == "exact"
    assert dfc.card is not None
    assert "graveyard" in dfc.card.oracle_text
    assert dfc.card.mana_cost == "{2}{G}"
    assert dfc.card.colors == ["G"]

    assert vault.status == "exact"
    assert vault.card is not None
    assert vault.card.name == "Lim-Dûl's Vault"


def test_name_disagreement_marks_ambiguous_never_guesses(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        result = catalog.resolve_printing(
            set_code="cmr",
            collector_number="472",
            name="Rhystic Study",
        )
    assert result.status == "ambiguous"
    assert result.card is None
    candidate_names = {c.name for c in result.candidates}
    assert candidate_names == {"Sol Ring", "Rhystic Study"}


def test_name_only_returns_all_candidate_printings(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        result = catalog.resolve_printing(
            set_code="unreadable",
            collector_number="unreadable",
            name="Sol Ring",
        )
    assert result.status == "name_only"
    assert result.card is None
    assert [(c.set_code, c.collector_number) for c in result.candidates] == [
        ("c21", "263"),
        ("cmr", "472"),
    ]


def test_not_found_and_oracle_helpers(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        missing = catalog.resolve_printing(set_code="xyz", collector_number="999", name="Nope")
        assert missing.status == "not_found"
        assert missing.candidates == []

        cheapest = catalog.cheapest_price_usd("6ad8011d-3471-4369-9d68-b264cc027487")
        assert cheapest == pytest.approx(1.10)

        forest = catalog.resolve_printing(set_code="znr", collector_number="278").card
        tower = catalog.resolve_printing(set_code="cmr", collector_number="350a").card
        assert forest is not None and forest.is_basic_land is True
        assert tower is not None and tower.is_basic_land is False


def test_cli_sync_info_and_lookup_offline(tmp_path: Path, sample_jsonl_path: Path) -> None:
    data_dir = tmp_path / "mtg-data"

    sync_res = runner.invoke(
        app,
        ["cards", "sync", "--from-file", str(sample_jsonl_path), "--data-dir", str(data_dir)],
    )
    assert sync_res.exit_code == 0, sync_res.output
    assert "9 printings" in sync_res.output

    info_res = runner.invoke(app, ["cards", "info", "--data-dir", str(data_dir)])
    assert info_res.exit_code == 0, info_res.output
    assert "default_cards" in info_res.output

    lookup_res = runner.invoke(
        app,
        [
            "cards",
            "lookup",
            "--set",
            "cmr",
            "--number",
            "472",
            "--name",
            "Sol Ring",
            "--json",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert lookup_res.exit_code == 0, lookup_res.output
    payload = json.loads(lookup_res.output)
    assert payload["status"] == "exact"
    assert payload["card"]["scryfall_id"] == "58b26011-e25f-4be6-b159-5501a18dc672"

    miss_res = runner.invoke(
        app,
        ["cards", "lookup", "--name", "Nonexistent Card", "--data-dir", str(data_dir)],
    )
    assert miss_res.exit_code == 1
