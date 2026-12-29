"""Lightweight localhost HTTP server powering `mtg ui` in Chrome (stdlib only)."""

from __future__ import annotations

import json
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.collection.store import CollectionStore
from mtgshelf.config import get_cards_db_path, get_data_dir, get_oracle_tags_db_path
from mtgshelf.io.archidekt import export_archidekt_csv
from mtgshelf.io.manabox import export_manabox_csv
from mtgshelf.io.moxfield import export_moxfield_csv
from mtgshelf.io.text import export_moxfield_text
from mtgshelf.recommend.build import build_commander_deck
from mtgshelf.recommend.roles import RoleResolver, load_recommend_config
from mtgshelf.recommend.substitute import owned_unique_printings
from mtgshelf.ui.payload import build_dashboard_payload, scryfall_image_url
from mtgshelf.ui.template import render_dashboard_html


def create_ui_server(
    data_dir: Path | str | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    top_decks: int = 50,
) -> ThreadingHTTPServer:
    """Create a localhost ``ThreadingHTTPServer`` serving the mtg-shelf web UI."""
    root = get_data_dir(data_dir)

    class MtgShelfHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            # Keep terminal output quiet unless debugging.
            return

        def _send_bytes(
            self,
            body: bytes,
            *,
            content_type: str,
            status: HTTPStatus = HTTPStatus.OK,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            params = parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    payload = build_dashboard_payload(
                        root,
                        top_decks=top_decks,
                        include_exports=False,
                    )
                    html = render_dashboard_html(payload, is_live_server=True)
                    self._send_bytes(html.encode("utf-8"), content_type="text/html; charset=utf-8")
                    return

                if path == "/api/data":
                    payload = build_dashboard_payload(
                        root,
                        top_decks=top_decks,
                        include_exports=False,
                    )
                    body = json.dumps(payload.model_dump(mode="json"), ensure_ascii=False).encode(
                        "utf-8"
                    )
                    self._send_bytes(body, content_type="application/json; charset=utf-8")
                    return

                if path == "/api/commanders":
                    query = (params.get("q") or [""])[0].strip()
                    limit_raw = (params.get("limit") or ["20"])[0].strip()
                    limit = max(1, min(50, int(limit_raw) if limit_raw.isdigit() else 20))
                    store = CollectionStore(root)
                    rows = store.read_rows()
                    with CardCatalog(get_cards_db_path(root)) as catalog:
                        owned_oracles = set(owned_unique_printings(rows, catalog).keys())
                        matches = catalog.search_commanders(query, limit=limit)
                        results = [
                            {
                                "name": c.name,
                                "color_identity": c.color_identity,
                                "owned": (c.oracle_id or c.scryfall_id) in owned_oracles,
                                "price_usd": (
                                    catalog.cheapest_price_usd(c.oracle_id)
                                    if c.oracle_id
                                    else c.price_usd
                                )
                                or c.price_usd,
                                "edhrec_rank": c.edhrec_rank,
                                "type_line": c.type_line,
                                "image_url": scryfall_image_url(c, c.scryfall_id),
                            }
                            for c in matches
                        ]
                    body = json.dumps({"results": results}, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(body, content_type="application/json; charset=utf-8")
                    return

                if path == "/api/build":
                    commander = (params.get("commander") or [""])[0].strip()
                    allow_unowned = (params.get("allow_unowned") or ["0"])[0].strip().lower() in (
                        "1",
                        "true",
                        "yes",
                    )
                    if not commander:
                        self._send_bytes(
                            b'{"error":"Missing commander query parameter"}',
                            content_type="application/json; charset=utf-8",
                            status=HTTPStatus.BAD_REQUEST,
                        )
                        return
                    store = CollectionStore(root)
                    rows = store.read_rows()
                    cfg = load_recommend_config(root)
                    with (
                        CardCatalog(get_cards_db_path(root)) as catalog,
                        RoleResolver(get_oracle_tags_db_path(root)) as roles,
                    ):
                        built = build_commander_deck(
                            commander,
                            rows,
                            catalog,
                            roles,
                            config=cfg,
                            allow_unowned_commander=allow_unowned,
                        )
                    body = json.dumps(built.model_dump(mode="json"), ensure_ascii=False).encode(
                        "utf-8"
                    )
                    self._send_bytes(body, content_type="application/json; charset=utf-8")
                    return

                if path == "/api/export":
                    fmt = (params.get("to") or ["moxfield"])[0].strip().lower()
                    store = CollectionStore(root)
                    rows = store.read_rows()
                    if fmt == "moxfield":
                        out = export_moxfield_csv(rows)
                        ext, mime = "csv", "text/csv; charset=utf-8"
                    elif fmt == "manabox":
                        with CardCatalog(get_cards_db_path(root)) as catalog:
                            out = export_manabox_csv(rows, catalog=catalog)
                        ext, mime = "csv", "text/csv; charset=utf-8"
                    elif fmt == "archidekt":
                        with CardCatalog(get_cards_db_path(root)) as catalog:
                            out = export_archidekt_csv(rows, catalog=catalog)
                        ext, mime = "csv", "text/csv; charset=utf-8"
                    elif fmt == "text":
                        out = export_moxfield_text(rows)
                        ext, mime = "txt", "text/plain; charset=utf-8"
                    else:
                        self._send_bytes(
                            b'{"error":"Unsupported export format"}',
                            content_type="application/json; charset=utf-8",
                            status=HTTPStatus.BAD_REQUEST,
                        )
                        return
                    headers = (
                        {"Content-Disposition": f'attachment; filename="mtg-shelf-{fmt}.{ext}"'}
                        if fmt != "text"
                        else {}
                    )
                    self._send_bytes(out.encode("utf-8"), content_type=mime, extra_headers=headers)
                    return

                self._send_bytes(
                    b'{"error":"Not found"}',
                    content_type="application/json; charset=utf-8",
                    status=HTTPStatus.NOT_FOUND,
                )
            except Exception as exc:
                err = json.dumps({"error": str(exc)}).encode("utf-8")
                self._send_bytes(
                    err,
                    content_type="application/json; charset=utf-8",
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )

    return ThreadingHTTPServer((host, port), MtgShelfHandler)


def serve_ui(
    data_dir: Path | str | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    top_decks: int = 50,
    open_browser: bool = True,
) -> None:
    """Start the local web UI server and optionally open Chrome/default browser."""
    server = create_ui_server(data_dir, host=host, port=port, top_decks=top_decks)
    url = f"http://{host}:{server.server_port}"
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
