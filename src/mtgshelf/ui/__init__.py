"""Local localhost Chrome UI server (`mtg ui`) and static HTML report (`mtg report`)."""

from mtgshelf.ui.payload import DashboardPayload, build_dashboard_payload
from mtgshelf.ui.server import create_ui_server, serve_ui
from mtgshelf.ui.template import render_dashboard_html, write_html_report

__all__ = [
    "DashboardPayload",
    "build_dashboard_payload",
    "create_ui_server",
    "render_dashboard_html",
    "serve_ui",
    "write_html_report",
]
