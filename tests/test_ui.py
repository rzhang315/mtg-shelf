"""Tests for `mtg report` static HTML dashboard and `mtg ui` localhost HTTP server."""

from __future__ import annotations

import threading
from pathlib import Path

import httpx
from typer.testing import CliRunner

from mtgshelf.cli import app
from mtgshelf.ui.server import create_ui_server

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DATA = REPO_ROOT / "sample_data"
runner = CliRunner()


def _seed_demo_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "mtg-ui-test"
    for args in (
        [
            "cards",
            "sync",
            "--from-file",
            str(SAMPLE_DATA / "cards_demo.jsonl"),
            "--data-dir",
            str(data_dir),
        ],
        [
            "import",
            str(SAMPLE_DATA / "collection_moxfield.csv"),
            "--from",
            "moxfield",
            "--data-dir",
            str(data_dir),
        ],
        [
            "decks",
            "import-precons",
            "--from-dir",
            str(SAMPLE_DATA / "precons"),
            "--data-dir",
            str(data_dir),
        ],
    ):
        res = runner.invoke(app, args)
        assert res.exit_code == 0, res.output
    return data_dir


def test_mtg_report_generates_self_contained_html(tmp_path: Path) -> None:
    data_dir = _seed_demo_data_dir(tmp_path)
    out_html = tmp_path / "dashboard.html"

    res = runner.invoke(
        app,
        ["report", "--output", str(out_html), "--data-dir", str(data_dir)],
    )
    assert res.exit_code == 0, res.output
    assert out_html.exists()

    html = out_html.read_text(encoding="utf-8")
    assert "Veyran of the Vault" in html
    assert "Vault of Shadows" in html
    assert "Rhystic Study" in html
    assert "const IS_LIVE_SERVER = false;" in html


def test_mtg_ui_localhost_server_endpoints(tmp_path: Path) -> None:
    data_dir = _seed_demo_data_dir(tmp_path)
    server = create_ui_server(data_dir, host="127.0.0.1", port=0)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with httpx.Client(timeout=5.0) as client:
            home = client.get(f"{base}/")
            assert home.status_code == 200
            assert "text/html" in home.headers["content-type"]
            assert "const IS_LIVE_SERVER = true;" in home.text

            data_resp = client.get(f"{base}/api/data")
            assert data_resp.status_code == 200
            payload = data_resp.json()
            assert payload["total_cards"] == 200
            assert payload["deck_count"] == 2
            assert payload["decks"][0]["deck_name"] == "Vault of Shadows"
            # Both owned and unowned decks must populate full cards list for unified inner UI.
            deck_cards = payload["decks"][0]["cards"]
            assert len(deck_cards) > 0
            assert deck_cards[0]["is_commander"] is True
            assert "colors" in deck_cards[0] and "note" in deck_cards[0]
            assert any(c["owned"] is False for c in deck_cards)

            build_resp = client.get(
                f"{base}/api/build",
                params={"commander": "Veyran of the Vault"},
            )
            assert build_resp.status_code == 200
            built_json = build_resp.json()
            assert built_json["total_cards"] == 100
            assert built_json["commander_owned"] is True
            assert built_json["commander"]["image_url"]

            cmd_resp = client.get(f"{base}/api/commanders", params={"q": "veyran"})
            assert cmd_resp.status_code == 200
            cmd_results = cmd_resp.json()["results"]
            assert any(
                c["name"] == "Veyran of the Vault" and c["owned"] is True
                for c in cmd_results
            )

            exp_resp = client.get(f"{base}/api/export", params={"to": "moxfield"})
            assert exp_resp.status_code == 200
            assert '"Count","Tradelist Count","Name"' in exp_resp.text
            assert "Veyran of the Vault" in exp_resp.text

            missing = client.get(f"{base}/api/nope")
            assert missing.status_code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3.0)


def test_card_tags_ssot_propagates_commander_worthy(tmp_path: Path) -> None:
    data_dir = _seed_demo_data_dir(tmp_path)
    (data_dir / "card_tags.json").write_text(
        '{"commander_worthy": ["Sol Ring", "Veyran of the Vault"]}\n',
        encoding="utf-8",
    )
    from mtgshelf.ui.payload import build_dashboard_payload

    payload = build_dashboard_payload(data_dir, include_exports=False)
    worthy_names = {c.name for c in payload.collection if c.commander_worthy}
    assert worthy_names == {"Sol Ring", "Veyran of the Vault"}
    assert all(
        "commander_worthy" in c.tags
        for c in payload.collection
        if c.commander_worthy
    )
