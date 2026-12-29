"""Step 6 end-to-end smoke test exercising the entire CLI against sample_data/."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from typer.testing import CliRunner

from mtgshelf.cli import app
from mtgshelf.collection.store import CollectionStore

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DATA = REPO_ROOT / "sample_data"
runner = CliRunner()


def test_step6_full_offline_demo_walkthrough(tmp_path: Path) -> None:
    data_dir = tmp_path / "mtg-demo"

    # 1. Build cards.sqlite from demo JSONL
    r1 = runner.invoke(
        app,
        [
            "cards",
            "sync",
            "--from-file",
            str(SAMPLE_DATA / "cards_demo.jsonl"),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert r1.exit_code == 0, r1.output

    # 2. Import the fake 200-card Moxfield collection
    r2 = runner.invoke(
        app,
        [
            "import",
            str(SAMPLE_DATA / "collection_moxfield.csv"),
            "--from",
            "moxfield",
            "--data-dir",
            str(data_dir),
        ],
    )
    assert r2.exit_code == 0, r2.output
    store = CollectionStore(data_dir)
    assert sum(row.quantity for row in store.read_rows()) == 200

    # 3. Resolve, apply, and undo the sample scan batch
    batch_copy = data_dir / "demo_batch.json"
    shutil.copyfile(SAMPLE_DATA / "sample_scan_batch.json", batch_copy)

    r3_res = runner.invoke(app, ["resolve", str(batch_copy), "--data-dir", str(data_dir)])
    assert r3_res.exit_code == 0, r3_res.output

    r3_app = runner.invoke(
        app,
        ["apply", str(batch_copy), "--location", "Scan Demo", "--data-dir", str(data_dir)],
    )
    assert r3_app.exit_code == 0, r3_app.output
    assert sum(row.quantity for row in store.read_rows()) == 202

    r3_undo = runner.invoke(app, ["undo", "2026-12-28-demo01", "--data-dir", str(data_dir)])
    assert r3_undo.exit_code == 0, r3_undo.output
    assert sum(row.quantity for row in store.read_rows()) == 200

    # 4. Import sample MTGJSON Commander precons and rank them
    r4_imp = runner.invoke(
        app,
        [
            "decks",
            "import-precons",
            "--from-dir",
            str(SAMPLE_DATA / "precons"),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert r4_imp.exit_code == 0, r4_imp.output

    r4_rank = runner.invoke(app, ["decks", "rank", "--json", "--data-dir", str(data_dir)])
    assert r4_rank.exit_code == 0, r4_rank.output
    ranked = json.loads(r4_rank.output)
    assert [d["deck_name"] for d in ranked] == ["Vault of Shadows", "Tides of the Glade"]
    assert ranked[0]["missing_count"] == 3
    assert ranked[0]["missing_after_swaps"] < ranked[0]["missing_count"]

    # 5. Inspect missing cards & top 3 legal owned swaps
    r5_gaps = runner.invoke(
        app,
        ["decks", "gaps", "dm1-vault-of-shadows", "--json", "--data-dir", str(data_dir)],
    )
    assert r5_gaps.exit_code == 0, r5_gaps.output
    gaps = json.loads(r5_gaps.output)
    assert len(gaps["items"]) == 3
    for item in gaps["items"]:
        assert 1 <= len(item["swaps"]) <= 3

    # 6. Build a 100-card Commander deck strictly from owned cards
    r6_build = runner.invoke(
        app,
        ["build", "Veyran of the Vault", "--json", "--data-dir", str(data_dir)],
    )
    assert r6_build.exit_code == 0, r6_build.output
    built = json.loads(r6_build.output)
    assert built["total_cards"] == 100
    assert built["commander"]["name"] == "Veyran of the Vault"

    # 7. Export back to Moxfield CSV & verify valid output
    out_csv = data_dir / "export_moxfield.csv"
    r7_exp = runner.invoke(
        app,
        ["export", "--to", "moxfield", "--output", str(out_csv), "--data-dir", str(data_dir)],
    )
    assert r7_exp.exit_code == 0, r7_exp.output
    assert out_csv.exists() and "Veyran of the Vault" in out_csv.read_text(encoding="utf-8")
