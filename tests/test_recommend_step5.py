"""Step 5 tests: oracle tags, keyword fallback, legal owned swaps, and 100-card builder."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.sync import build_cards_db_from_file
from mtgshelf.cli import app
from mtgshelf.collection.store import CollectionStore, PendingAddition
from mtgshelf.recommend.roles import (
    RoleResolver,
    build_oracle_tags_db_from_file,
    infer_roles_from_text,
)
from mtgshelf.recommend.substitute import score_swap

runner = CliRunner()


def _make_card(
    idx: int,
    name: str,
    *,
    set_code: str = "tst",
    cmc: float = 2.0,
    type_line: str = "Instant",
    oracle_text: str = "",
    color_identity: list[str] | None = None,
    commander_legality: str = "legal",
    edhrec_rank: int | None = 100,
    price_usd: str = "1.00",
) -> dict[str, object]:
    colors = color_identity or []
    return {
        "object": "card",
        "id": f"00000000-0000-4000-8000-{idx:012d}",
        "oracle_id": f"11111111-1111-4000-8000-{idx:012d}",
        "name": name,
        "lang": "en",
        "released_at": "2026-01-01",
        "layout": "normal",
        "mana_cost": f"{{{int(cmc)}}}",
        "cmc": cmc,
        "type_line": type_line,
        "oracle_text": oracle_text,
        "colors": colors,
        "color_identity": colors,
        "legalities": {"commander": commander_legality},
        "finishes": ["nonfoil"],
        "set": set_code,
        "set_name": "Test Set",
        "collector_number": str(idx),
        "rarity": "uncommon",
        "edhrec_rank": edhrec_rank,
        "prices": {"usd": price_usd},
    }


def _build_rich_fixture_env(tmp_path: Path) -> tuple[Path, Path]:
    """Create a synthetic 120-card Scryfall DB + owned collection for Step 5 tests."""
    data_dir = tmp_path / "mtg-data"
    cards_raw: list[dict[str, object]] = []
    idx = 1

    # Commander (Blue-Black): Talion-style Dimir Legendary Creature
    cards_raw.append(
        _make_card(
            idx,
            "Obeka, Test Chronologist",
            cmc=4.0,
            type_line="Legendary Creature — Ogre Wizard",
            oracle_text="{T}: The player whose turn it is may end the turn.",
            color_identity=["U", "B"],
            edhrec_rank=150,
            price_usd="2.00",
        )
    )
    idx += 1

    # Missing target cards in a Dimir deck (NOT owned)
    missing_targets = [
        ("Path to Exile", 1.0, "Instant", "Exile target creature.", ["W"], "legal", 15, "2.50"),
        (
            "Go for the Throat",
            2.0,
            "Instant",
            "Destroy target nonartifact creature.",
            ["B"],
            "legal",
            40,
            "1.50",
        ),
        (
            "Toxic Deluge",
            3.0,
            "Sorcery",
            "All creatures get -X/-X until end of turn.",
            ["B"],
            "legal",
            35,
            "9.00",
        ),
        (
            "Rhystic Study",
            3.0,
            "Enchantment",
            "Whenever an opponent casts a spell, you may draw a card.",
            ["U"],
            "legal",
            18,
            "42.00",
        ),
        (
            "Talisman of Dominance",
            2.0,
            "Artifact",
            "{T}: Add {U} or {B}.",
            ["U", "B"],
            "legal",
            30,
            "2.25",
        ),
    ]
    missing_start = idx
    for name, cmc, tl, txt, ci, leg, rank, usd in missing_targets:
        cards_raw.append(
            _make_card(
                idx,
                name,
                cmc=cmc,
                type_line=tl,
                oracle_text=txt,
                color_identity=ci,
                commander_legality=leg,
                edhrec_rank=rank,
                price_usd=usd,
            )
        )
        idx += 1
    missing_end = idx

    # Disqualified owned cards (MUST NEVER be suggested for UB deck):
    # - Off-color removal (Green)
    # - Banned card (Black Lotus / Paradox Engine)
    cards_raw.append(
        _make_card(
            idx,
            "Beast Within",
            cmc=3.0,
            type_line="Instant",
            oracle_text="Destroy target permanent.",
            color_identity=["G"],
            commander_legality="legal",
            edhrec_rank=20,
        )
    )
    idx += 1
    cards_raw.append(
        _make_card(
            idx,
            "Banned Tutor",
            cmc=2.0,
            type_line="Instant",
            oracle_text="Destroy target creature. Draw two cards.",
            color_identity=["B"],
            commander_legality="banned",
            edhrec_rank=10,
        )
    )
    idx += 1

    # Owned role pools for Dimir (U/B/Colorless):
    # 12 ramp, 12 draw, 10 removal, 4 wipes, 15 non-basic lands, 30 theme spells, 2 basics
    for i in range(12):
        cards_raw.append(
            _make_card(
                idx,
                f"Dimir Mana Rock {i + 1}",
                cmc=2.0 if i < 8 else 3.0,
                type_line="Artifact",
                oracle_text="{T}: Add {U} or {B}.",
                color_identity=[] if i < 6 else ["U", "B"],
                edhrec_rank=50 + i * 10,
            )
        )
        idx += 1

    for i in range(12):
        cards_raw.append(
            _make_card(
                idx,
                f"Blue Card Draw {i + 1}",
                cmc=2.0 if i < 6 else 3.0,
                type_line="Instant" if i % 2 == 0 else "Enchantment",
                oracle_text="Draw two cards.",
                color_identity=["U"],
                edhrec_rank=60 + i * 15,
            )
        )
        idx += 1

    for i in range(10):
        cards_raw.append(
            _make_card(
                idx,
                f"Black Spot Removal {i + 1}",
                cmc=2.0 if i < 7 else 3.0,
                type_line="Instant",
                oracle_text="Destroy target creature.",
                color_identity=["B"],
                edhrec_rank=45 + i * 12,
            )
        )
        idx += 1

    for i in range(4):
        cards_raw.append(
            _make_card(
                idx,
                f"Black Board Wipe {i + 1}",
                cmc=4.0,
                type_line="Sorcery",
                oracle_text="Destroy all creatures.",
                color_identity=["B"],
                edhrec_rank=80 + i * 20,
            )
        )
        idx += 1

    for i in range(15):
        cards_raw.append(
            _make_card(
                idx,
                f"Dimir Dual Land {i + 1}",
                cmc=0.0,
                type_line="Land",
                oracle_text="{T}: Add {U} or {B}.",
                color_identity=["U", "B"],
                edhrec_rank=70 + i * 10,
            )
        )
        idx += 1

    for i in range(35):
        cards_raw.append(
            _make_card(
                idx,
                f"Dimir Synergy Creature {i + 1}",
                cmc=3.0,
                type_line="Creature — Rogue",
                oracle_text="Flying.",
                color_identity=["U", "B"] if i % 2 == 0 else ["U"],
                edhrec_rank=200 + i * 10,
            )
        )
        idx += 1

    # Basic lands (Island & Swamp — owned in bulk!)
    island_idx = idx
    cards_raw.append(
        _make_card(
            idx,
            "Island",
            cmc=0.0,
            type_line="Basic Land — Island",
            oracle_text="({T}: Add {U}.)",
            color_identity=["U"],
            edhrec_rank=None,
            price_usd="0.10",
        )
    )
    idx += 1
    swamp_idx = idx
    cards_raw.append(
        _make_card(
            idx,
            "Swamp",
            cmc=0.0,
            type_line="Basic Land — Swamp",
            oracle_text="({T}: Add {B}.)",
            color_identity=["B"],
            edhrec_rank=None,
            price_usd="0.10",
        )
    )
    idx += 1

    jsonl_path = tmp_path / "rich_cards.jsonl"
    jsonl_path.write_text(
        "\n".join(json.dumps(c) for c in cards_raw) + "\n",
        encoding="utf-8",
    )
    db_path = data_dir / "cache" / "cards.sqlite"
    build_cards_db_from_file(jsonl_path, db_path)

    # Populate owned collection: everything EXCEPT missing_targets!
    store = CollectionStore(data_dir)
    additions: list[PendingAddition] = []
    for raw in cards_raw:
        card_num = int(str(raw["collector_number"]))
        if missing_start <= card_num < missing_end:
            continue
        qty = 20 if card_num in (island_idx, swamp_idx) else 1
        additions.append(
            PendingAddition(
                scryfall_id=str(raw["id"]),
                name=str(raw["name"]),
                set="tst",
                collector_number=str(raw["collector_number"]),
                quantity=qty,
            )
        )
    store.apply("seed-rich", additions, source="fixture")
    return data_dir, db_path


def test_oracle_tags_bulk_hierarchy_and_keyword_fallback(
    tmp_path: Path,
    sample_cards_db: Path,
) -> None:
    tags_jsonl = tmp_path / "oracle_tags.jsonl"
    # Parent tag "removal" has child_id "spot-removal" which tags Swords to Plowshares.
    tags_data = [
        {
            "id": "tag-removal",
            "label": "removal",
            "type": "oracle",
            "child_ids": ["tag-spot"],
            "oracle_ids": [],
        },
        {
            "id": "tag-spot",
            "label": "spot-removal",
            "type": "oracle",
            "child_ids": [],
            "oracle_ids": ["b1544f21-7e98-461b-aed5-e748b0168c52"],
        },
    ]
    tags_jsonl.write_text(
        "\n".join(json.dumps(t) for t in tags_data) + "\n",
        encoding="utf-8",
    )

    tags_db = tmp_path / "oracle_tags.sqlite"
    row_count = build_oracle_tags_db_from_file(tags_jsonl, tags_db)
    assert row_count >= 2

    with CardCatalog(sample_cards_db) as catalog, RoleResolver(tags_db) as resolver:
        swords = catalog.find_by_name("Swords to Plowshares")[0]
        sol_ring = catalog.find_by_name("Sol Ring")[0]
        rhystic = catalog.find_by_name("Rhystic Study")[0]

        # Swords gets inherited parent tag "removal" + direct tag "spot-removal".
        swords_tags = resolver.tags_for_card(swords)
        assert "removal" in swords_tags
        assert "spot-removal" in swords_tags

        # Untagged cards fall back cleanly to keyword rules.
        assert "ramp" in resolver.tags_for_card(sol_ring)
        assert "draw" in resolver.tags_for_card(rhystic)
        assert "ramp" in infer_roles_from_text(sol_ring)


def test_swap_scoring_formula_matches_spec_weights(sample_cards_db: Path) -> None:
    with CardCatalog(sample_cards_db) as catalog:
        sol_ring = catalog.find_by_name("Sol Ring")[0]
        signet = catalog.find_by_name("Arcane Signet")[0]

    # Exact formula: 0.5*1.0 (tags) + 0.2*(1 - 1/3) (cmc 1 vs 2) + 0.2*1.0 (Artifact) + 0.1*pop
    score = score_swap(
        sol_ring,
        signet,
        missing_tags={"ramp"},
        candidate_tags={"ramp"},
    )
    assert 0.90 < score <= 1.0


def test_step5_swaps_respect_legality_color_identity_and_update_rank(tmp_path: Path) -> None:
    data_dir, _db_path = _build_rich_fixture_env(tmp_path)

    # Save a Dimir deck missing Go for the Throat, Toxic Deluge, Rhystic Study, Talisman.
    deck_txt = tmp_path / "dimir_deck.txt"
    deck_txt.write_text(
        "Commander\n"
        "1 Obeka, Test Chronologist\n\n"
        "Deck\n"
        "1 Go for the Throat\n"
        "1 Toxic Deluge\n"
        "1 Rhystic Study\n"
        "1 Talisman of Dominance\n"
        "1 Dimir Mana Rock 1\n",
        encoding="utf-8",
    )
    add_res = runner.invoke(
        app,
        ["decks", "add", str(deck_txt), "--name", "Dimir Test", "--data-dir", str(data_dir)],
    )
    assert add_res.exit_code == 0, add_res.output

    gaps_res = runner.invoke(
        app,
        ["decks", "gaps", "dimir-test", "--json", "--data-dir", str(data_dir)],
    )
    assert gaps_res.exit_code == 0, gaps_res.output
    report = json.loads(gaps_res.output)

    assert report["summary"]["missing_count"] == 4
    # All 4 missing cards have strong legal owned Dimir swaps -> missing_after_swaps drops to 0!
    assert report["summary"]["missing_after_swaps"] == 0

    by_missing = {item["missing"]["name"]: item for item in report["items"]}
    # Each missing card shows up to 3 legal owned swaps matching its role.
    for name, expected_prefix in (
        ("Go for the Throat", "Black Spot Removal"),
        ("Toxic Deluge", "Black Board Wipe"),
        ("Rhystic Study", "Blue Card Draw"),
        ("Talisman of Dominance", "Dimir Mana Rock"),
    ):
        swaps = by_missing[name]["swaps"]
        assert 1 <= len(swaps) <= 3
        assert swaps[0]["name"].startswith(expected_prefix)
        swap_names = {s["name"] for s in swaps}
        # Never suggest banned cards, off-color green cards, or cards already in the deck!
        assert "Banned Tutor" not in swap_names
        assert "Beast Within" not in swap_names
        assert "Dimir Mana Rock 1" not in swap_names

    # Verify `mtg decks rank` also reports missing_after_swaps == 0!
    rank_res = runner.invoke(app, ["decks", "rank", "--json", "--data-dir", str(data_dir)])
    assert rank_res.exit_code == 0, rank_res.output
    ranked = json.loads(rank_res.output)
    assert ranked[0]["missing_count"] == 4
    assert ranked[0]["missing_after_swaps"] == 0


def test_step5_build_100_card_commander_deck_from_owned_only(tmp_path: Path) -> None:
    data_dir, _db_path = _build_rich_fixture_env(tmp_path)

    build_res = runner.invoke(
        app,
        ["build", "Obeka, Test Chronologist", "--json", "--data-dir", str(data_dir)],
    )
    assert build_res.exit_code == 0, build_res.output
    built = json.loads(build_res.output)

    assert built["commander"]["name"] == "Obeka, Test Chronologist"
    assert built["total_cards"] == 100
    assert built["role_counts"]["lands"] == 37
    assert built["role_counts"]["ramp"] == 10
    assert built["role_counts"]["draw"] == 10
    assert built["role_counts"]["removal"] == 8
    assert built["role_counts"]["wipe"] == 3
    assert built["role_counts"]["theme"] == 31  # 1 + 37 + 10 + 10 + 8 + 3 + 31 = 100

    names = [c["name"] for c in built["cards"]]
    assert "Banned Tutor" not in names
    assert "Beast Within" not in names
    # Non-basic cards must be strictly singleton (quantity == 1)
    for slot in built["cards"]:
        if slot["name"] not in ("Island", "Swamp"):
            assert slot["quantity"] == 1

    # Also test text export option
    out_deck = tmp_path / "built_obeka.txt"
    txt_res = runner.invoke(
        app,
        [
            "build",
            "Obeka, Test Chronologist",
            "--output",
            str(out_deck),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert txt_res.exit_code == 0, txt_res.output
    assert "1 Obeka, Test Chronologist" in out_deck.read_text(encoding="utf-8")


def test_build_rejects_unowned_commander(tmp_path: Path) -> None:
    data_dir, _db_path = _build_rich_fixture_env(tmp_path)
    res = runner.invoke(
        app,
        ["build", "Nonexistent Legend", "--data-dir", str(data_dir)],
    )
    assert res.exit_code == 1
    assert "not found" in res.output.lower()
