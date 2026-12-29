"""Offline lookup against local cards.sqlite with strict no-guessing semantics."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mtgshelf.cards.db import open_readonly_connection, row_to_card
from mtgshelf.cards.models import (
    CardPrinting,
    normalize_card_name,
    normalize_collector_number,
    strip_leading_zeros,
)

MatchStatus = Literal["exact", "name_only", "ambiguous", "not_found"]
_UNREADABLE_TOKENS = {"", "unreadable", "unknown", "none", "null", "n/a", "?"}


class LookupResult(BaseModel):
    """Structured resolution outcome for a card printing lookup."""

    status: MatchStatus
    card: CardPrinting | None = None
    candidates: list[CardPrinting] = Field(default_factory=list)
    reason: str = ""


def _clean_input(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped.lower() in _UNREADABLE_TOKENS:
        return None
    return stripped


class CardCatalog:
    """Read-only query interface over ``cards.sqlite``."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = open_readonly_connection(self.db_path)
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> CardCatalog:
        self._connect()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def metadata(self) -> dict[str, str]:
        conn = self._connect()
        rows = conn.execute("SELECT key, value FROM meta").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def get_by_scryfall_id(self, scryfall_id: str) -> CardPrinting | None:
        conn = self._connect()
        row = conn.execute(
            "SELECT * FROM cards WHERE scryfall_id = ?",
            (scryfall_id.strip(),),
        ).fetchone()
        return row_to_card(row) if row is not None else None

    def find_by_set_number(
        self,
        set_code: str,
        collector_number: str,
    ) -> list[CardPrinting]:
        """Find printings by set code + collector number.

        Falls back to leading-zero normalization (e.g., ``0472`` -> ``472``)
        only if exact normalized collector number yields no rows.
        """
        conn = self._connect()
        set_norm = set_code.strip().lower()
        num_norm = normalize_collector_number(collector_number)
        rows = conn.execute(
            """
            SELECT * FROM cards
            WHERE set_code = ? AND collector_number_norm = ?
            ORDER BY released_at DESC, scryfall_id ASC
            """,
            (set_norm, num_norm),
        ).fetchall()

        if not rows:
            trimmed = strip_leading_zeros(num_norm)
            if trimmed != num_norm:
                rows = conn.execute(
                    """
                    SELECT * FROM cards
                    WHERE set_code = ? AND collector_number_norm = ?
                    ORDER BY released_at DESC, scryfall_id ASC
                    """,
                    (set_norm, trimmed),
                ).fetchall()

        return [row_to_card(row) for row in rows]

    def find_by_name(self, name: str) -> list[CardPrinting]:
        """Find all printings matching full card name or double-faced front face."""
        conn = self._connect()
        norm = normalize_card_name(name)
        rows = conn.execute(
            """
            SELECT * FROM cards
            WHERE name_norm = ? OR front_name_norm = ?
            ORDER BY released_at DESC, set_code ASC, collector_number_norm ASC
            """,
            (norm, norm),
        ).fetchall()
        return [row_to_card(row) for row in rows]

    def find_by_oracle_id(self, oracle_id: str) -> list[CardPrinting]:
        """Return every cached printing sharing an Oracle ID."""
        conn = self._connect()
        rows = conn.execute(
            """
            SELECT * FROM cards
            WHERE oracle_id = ?
            ORDER BY released_at DESC, set_code ASC, collector_number_norm ASC
            """,
            (oracle_id.strip(),),
        ).fetchall()
        return [row_to_card(row) for row in rows]

    def cheapest_price_usd(self, oracle_id: str) -> float | None:
        """Return the lowest non-null USD price across printings of an Oracle ID."""
        conn = self._connect()
        row = conn.execute(
            """
            SELECT MIN(price_usd) AS min_usd
            FROM cards
            WHERE oracle_id = ? AND price_usd IS NOT NULL
            """,
            (oracle_id.strip(),),
        ).fetchone()
        if row is None or row["min_usd"] is None:
            return None
        return float(row["min_usd"])

    def search_commanders(self, query: str, *, limit: int = 25) -> list[CardPrinting]:
        """Search Commander-legal legendary creatures / commanders in local cards.sqlite."""
        conn = self._connect()
        norm = normalize_card_name(query)
        like = f"%{norm}%" if norm else "%"
        rows = conn.execute(
            """
            SELECT * FROM cards
            WHERE commander_legality = 'legal'
              AND (
                (LOWER(type_line) LIKE '%legendary%' AND LOWER(type_line) LIKE '%creature%')
                OR LOWER(oracle_text) LIKE '%can be your commander%'
              )
              AND (name_norm LIKE ? OR front_name_norm LIKE ?)
            ORDER BY
              CASE WHEN name_norm = ? OR front_name_norm = ? THEN 0
                   WHEN name_norm LIKE ? OR front_name_norm LIKE ? THEN 1
                   ELSE 2 END,
              CASE WHEN edhrec_rank IS NULL THEN 999999 ELSE edhrec_rank END ASC,
              CASE WHEN price_usd IS NULL THEN 1 ELSE 0 END ASC,
              price_usd ASC,
              released_at DESC
            LIMIT ?
            """,
            (like, like, norm, norm, f"{norm}%", f"{norm}%", max(limit * 8, 80)),
        ).fetchall()

        deduped: list[CardPrinting] = []
        seen_oracle: set[str] = set()
        for row in rows:
            card = row_to_card(row)
            key = card.oracle_id or card.name_norm
            if key in seen_oracle:
                continue
            seen_oracle.add(key)
            deduped.append(card)
            if len(deduped) >= limit:
                break
        return deduped

    def resolve_printing(
        self,
        *,
        set_code: str | None = None,
        collector_number: str | None = None,
        name: str | None = None,
    ) -> LookupResult:
        """Resolve a printing without ever guessing.

        - If ``set_code`` + ``collector_number`` uniquely identify a printing:
          - If ``name`` is also supplied, it MUST agree with the printing's
            full name or front-face name, otherwise returns ``ambiguous``.
          - If ``name`` agrees (or is omitted), returns ``exact``.
        - Otherwise, if ``name`` matches cached printings, returns ``name_only``
          with candidate printings so the user can choose.
        - Otherwise returns ``not_found``.
        """
        clean_set = _clean_input(set_code)
        clean_num = _clean_input(collector_number)
        clean_name = _clean_input(name)

        if clean_set and clean_num:
            set_matches = self.find_by_set_number(clean_set, clean_num)
            if len(set_matches) == 1:
                match = set_matches[0]
                if clean_name is None:
                    return LookupResult(
                        status="exact",
                        card=match,
                        candidates=[match],
                        reason="Matched unique printing by set and collector number.",
                    )
                norm_query = normalize_card_name(clean_name)
                if norm_query in (match.name_norm, match.front_name_norm):
                    return LookupResult(
                        status="exact",
                        card=match,
                        candidates=[match],
                        reason="Matched set, collector number, and card name.",
                    )
                # Disagreement: never guess — flag as ambiguous with both sides shown.
                name_matches = self.find_by_name(clean_name)
                seen_ids = {match.scryfall_id}
                combined = [match]
                for candidate in name_matches:
                    if candidate.scryfall_id not in seen_ids:
                        combined.append(candidate)
                        seen_ids.add(candidate.scryfall_id)
                return LookupResult(
                    status="ambiguous",
                    card=None,
                    candidates=combined,
                    reason=(
                        f"Set/number ({clean_set} #{clean_num}) resolved to '{match.name}', "
                        f"which disagrees with '{clean_name}'."
                    ),
                )

            if len(set_matches) > 1:
                if clean_name is not None:
                    norm_query = normalize_card_name(clean_name)
                    agreed = [
                        c
                        for c in set_matches
                        if norm_query in (c.name_norm, c.front_name_norm)
                    ]
                    if len(agreed) == 1:
                        return LookupResult(
                            status="exact",
                            card=agreed[0],
                            candidates=agreed,
                            reason="Matched set, collector number, and card name.",
                        )
                return LookupResult(
                    status="ambiguous",
                    card=None,
                    candidates=set_matches,
                    reason=(
                        f"Multiple printings matched {clean_set} #{clean_num}; "
                        "cannot choose without confirmation."
                    ),
                )

        if clean_name:
            name_matches = self.find_by_name(clean_name)
            if name_matches:
                return LookupResult(
                    status="name_only",
                    card=None,
                    candidates=name_matches,
                    reason=(
                        f"Found {len(name_matches)} printing(s) matching '{clean_name}'; "
                        "set and collector number confirmation required."
                    ),
                )

        return LookupResult(
            status="not_found",
            card=None,
            candidates=[],
            reason="No matching printing found in local card cache.",
        )
