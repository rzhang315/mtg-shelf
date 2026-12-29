"""Step 4 tests: decklist ingest, MTGJSON precons, Oracle-ID matching, and deck ranking."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cli import app
from mtgshelf.collection.store import CollectionStore, PendingAddition
from mtgshelf.decks.precons import (
    MTGJSON_DECK_BASE_URL,
    MTGJSON_DECK_LIST_URL,
    sync_mtgjson_precons,
)

runner = CliRunner()


def _write_precon_fixtures(precon_dir: Path) -> None:
    precon_dir.mkdir(parents=True, exist_ok=True)
    # Precon A: mostly owned (needs Sol Ring [any printing!], Arcane Signet, Command Tower,
    # Swords to Plowshares, plus 20 basic Forests which MUST be skipped!)
    precon_a = {
        "data": {
            "code": "TST",
            "name": "Budget Staples",
            "type": "Commander Deck",
            "releaseDate": "2026-01-15",
            "commander": [
                {
                    "name": "Bala Ged Recovery // Bala Ged Sanctuary",
                    "count": 1,
                    "identifiers": {
                        "scryfallId": "c5cb3052-358d-44a7-8cfd-cd31b236494a",
                        "scryfallOracleId": "18f2b165-1f90-49f1-8d35-f3dc088db75b",
                    },
                }
            ],
            "mainBoard": [
                {"name": "Sol Ring", "count": 1},  # owned as c21 printing -> counts via Oracle ID!
                {"name": "Arcane Signet", "count": 1},  # owned
                {"name": "Command Tower", "count": 1},  # owned
                {"name": "Swords to Plowshares", "count": 1},  # missing ($1.20)
                {"name": "Forest", "count": 20},  # basic land -> skipped!
            ],
        }
    }
    # Precon B: missing expensive Rhystic Study ($42.50) + Lim-Dul's Vault ($6.25)
    precon_b = {
        "data": {
            "code": "TST",
            "name": "Dimir Control",
            "type": "Commander Deck",
            "releaseDate": "2026-02-20",
            "commander": [{"name": "Lim-Dûl's Vault", "count": 1}],
            "mainBoard": [
                {"name": "Sol Ring", "count": 1},  # owned
                {"name": "Rhystic Study", "count": 1},  # missing ($42.50)
                {"name": "Swords to Plowshares", "count": 1},  # missing ($1.20)
            ],
        }
    }
    # Non-commander precon (should be skipped when commander_only=True)
    non_cmd = {
        "data": {
            "code": "TST",
            "name": "Starter Standard",
            "type": "Standard Deck",
            "mainBoard": [{"name": "Sol Ring", "count": 4}],
        }
    }
    (precon_dir / "BudgetStaples.json").write_text(json.dumps(precon_a), encoding="utf-8")
    (precon_dir / "DimirControl.json").write_text(json.dumps(precon_b), encoding="utf-8")
    (precon_dir / "StandardDeck.json").write_text(json.dumps(non_cmd), encoding="utf-8")


def test_step4_precons_and_pasted_deck_rank_against_collection(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    data_dir = sample_cards_db.parent.parent
    store = CollectionStore(data_dir)
    # Own c21 Sol Ring (NOT cmr), cmr Arcane Signet, cmr Command Tower, znr Bala Ged Recovery.
    store.apply(
        "seed-1",
        [
            PendingAddition(
                scryfall_id="4cbc6901-6a4a-4d0a-83ea-7eefa3b35021",
                name="Sol Ring",
                set="c21",
                collector_number="263",
            ),
            PendingAddition(
                scryfall_id="e18db414-3434-4301-8301-937016e4a08d",
                name="Arcane Signet",
                set="cmr",
                collector_number="297",
            ),
            PendingAddition(
                scryfall_id="7e68c4ed-e61b-460d-9b1f-3442a1675803",
                name="Command Tower",
                set="cmr",
                collector_number="350a",
            ),
            PendingAddition(
                scryfall_id="c5cb3052-358d-44a7-8cfd-cd31b236494a",
                name="Bala Ged Recovery // Bala Ged Sanctuary",
                set="znr",
                collector_number="180",
            ),
        ],
        source="fixture",
    )

    precon_dir = tmp_path / "precons"
    _write_precon_fixtures(precon_dir)

    imp = runner.invoke(
        app,
        ["decks", "import-precons", "--from-dir", str(precon_dir), "--data-dir", str(data_dir)],
    )
    assert imp.exit_code == 0, imp.output
    assert "Imported 2 Commander precon" in " ".join(imp.output.split())

    # Also add a pasted decklist where we own 100% of non-basic cards!
    pasted = tmp_path / "owned_list.txt"
    pasted.write_text(
        "Commander\n"
        "1 Bala Ged Recovery (ZNR) 180\n\n"
        "Deck\n"
        "1 Sol Ring (CMR) 472\n"  # different printing than owned c21 -> MUST count as owned!
        "1 Arcane Signet (CMR) 297\n"
        "15 Forest (ZNR) 278\n",  # basic land -> MUST be skipped!
        encoding="utf-8",
    )
    add_res = runner.invoke(
        app,
        [
            "decks",
            "add",
            str(pasted),
            "--name",
            "Ready To Play",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert add_res.exit_code == 0, add_res.output

    rank_res = runner.invoke(
        app,
        ["decks", "rank", "--json", "--data-dir", str(data_dir)],
    )
    assert rank_res.exit_code == 0, rank_res.output
    ranked = json.loads(rank_res.output)
    assert [d["deck_name"] for d in ranked] == [
        "Ready To Play",
        "Budget Staples",
        "Dimir Control",
    ]

    # Ready To Play: 0 missing (Oracle ID matched c21 Sol Ring; 15 Forests skipped)
    assert ranked[0]["missing_count"] == 0
    assert ranked[0]["missing_cost_usd"] == pytest.approx(0.0)
    assert ranked[0]["total_nonbasic_cards"] == 3

    # Budget Staples: 1 missing (Swords to Plowshares $1.20; 20 Forests skipped)
    assert ranked[1]["missing_count"] == 1
    assert ranked[1]["missing_cost_usd"] == pytest.approx(1.20)

    # Dimir Control: 3 missing (Lim-Dul's Vault $6.25 + Rhystic Study $42.50 + Swords $1.20)
    assert ranked[2]["missing_count"] == 3
    assert ranked[2]["missing_cost_usd"] == pytest.approx(49.95)


def test_sync_mtgjson_precons_with_mock_transport(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    decks_dir = tmp_path / "decks"

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == MTGJSON_DECK_LIST_URL:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "name": "Mock Precon",
                            "code": "MOC",
                            "type": "Commander Deck",
                            "releaseDate": "2026-06-01",
                            "fileName": "MockPrecon_MOC",
                        },
                        {
                            "name": "Ignored Standard",
                            "code": "STX",
                            "type": "Challenger Deck",
                            "releaseDate": "2026-07-01",
                            "fileName": "IgnoredStandard",
                        },
                    ]
                },
            )
        if str(request.url) == f"{MTGJSON_DECK_BASE_URL}/MockPrecon_MOC.json":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "name": "Mock Precon",
                        "code": "MOC",
                        "type": "Commander Deck",
                        "releaseDate": "2026-06-01",
                        "commander": [{"name": "Sol Ring", "count": 1}],
                        "mainBoard": [{"name": "Arcane Signet", "count": 1}],
                    }
                },
            )
        return httpx.Response(404)

    with (
        CardCatalog(sample_cards_db) as catalog,
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
    ):
        synced = sync_mtgjson_precons(decks_dir, catalog, client=client)

    assert len(synced) == 1
    assert synced[0].deck_id == "moc-mock-precon"
    assert (decks_dir / "moc-mock-precon.json").exists()
