"""Render the self-contained HTML dashboard for `mtg ui` and `mtg report`."""

from __future__ import annotations

import json
from pathlib import Path

from mtgshelf.ui.payload import DashboardPayload, build_dashboard_payload

_TEMPLATE_PATH = Path(__file__).with_name("dashboard.html")


def render_dashboard_html(
    payload: DashboardPayload,
    *,
    is_live_server: bool = False,
) -> str:
    """Render the self-contained HTML dashboard with embedded JSON data."""
    html_shell = _TEMPLATE_PATH.read_text(encoding="utf-8")
    payload_json = json.dumps(payload.model_dump(mode="json"), ensure_ascii=False).replace(
        "</", "<\\/"
    )
    return html_shell.replace("__PAYLOAD_JSON__", payload_json).replace(
        "__IS_LIVE_SERVER__", "true" if is_live_server else "false"
    )


def write_html_report(
    output_path: Path,
    *,
    data_dir: Path | str | None = None,
    top_decks: int = 50,
    swaps_per_card: int = 3,
) -> Path:
    """Generate a self-contained static HTML dashboard file (`mtg report`)."""
    payload = build_dashboard_payload(
        data_dir,
        top_decks=top_decks,
        swaps_per_card=swaps_per_card,
    )
    html = render_dashboard_html(payload, is_live_server=False)
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path
