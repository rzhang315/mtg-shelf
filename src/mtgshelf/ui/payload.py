"""Assemble enriched collection, deck ranking, swaps, and builder data for the UI."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting
from mtgshelf.collection.models import CollectionRow
from mtgshelf.collection.store import CollectionStore
from mtgshelf.config import (
    get_card_tags_path,
    get_cards_db_path,
    get_data_dir,
    get_decks_dir,
    get_oracle_tags_db_path,
)
from mtgshelf.decks.models import load_all_decks
from mtgshelf.io.manabox import export_manabox_csv
from mtgshelf.io.moxfield import export_moxfield_csv
from mtgshelf.io.text import export_moxfield_text
from mtgshelf.recommend.build import BuiltCommanderDeck, _is_valid_commander, build_commander_deck
from mtgshelf.recommend.roles import RoleResolver, load_recommend_config
from mtgshelf.recommend.substitute import (
    DeckGapsReport,
    find_swaps_for_deck,
    owned_unique_printings,
)

UTC = timezone.utc


def _load_card_tags(path: Path) -> dict[str, set[str]]:
    """Load persistent card tags (`tag -> {lowercase card names}`) from `card_tags.json`."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    out: dict[str, set[str]] = {}
    for tag, names in raw.items():
        if isinstance(tag, str) and isinstance(names, list):
            out[tag] = {str(n).strip().lower() for n in names if str(n).strip()}
    return out


def scryfall_image_url(card: CardPrinting | None, scryfall_id: str) -> str:
    """Return direct Scryfall image URI or canonical API redirect fallback."""
    if card is not None and card.image_uri:
        return card.image_uri
    if scryfall_id:
        return f"https://api.scryfall.com/cards/{scryfall_id}?format=image&version=normal"
    return ""


def _effective_unit_price(card: CardPrinting | None, finish: str) -> float | None:
    if card is None:
        return None
    if finish == "foil" and card.price_usd_foil is not None:
        return card.price_usd_foil
    if finish == "etched" and card.price_usd_etched is not None:
        return card.price_usd_etched
    return card.price_usd


class UICollectionItem(BaseModel):
    scryfall_id: str
    oracle_id: str | None = None
    name: str
    set_code: str
    set_name: str = ""
    collector_number: str
    finish: str
    quantity: int
    condition: str
    language: str
    location: str
    cmc: float = 0.0
    mana_cost: str = ""
    type_line: str = ""
    colors: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    rarity: str = ""
    roles: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    commander_worthy: bool = False
    unit_usd: float | None = None
    line_usd: float = 0.0
    edhrec_rank: int | None = None
    image_url: str = ""
    is_commander_eligible: bool = False


class UISwapItem(BaseModel):
    scryfall_id: str
    name: str
    set_code: str
    collector_number: str
    cmc: float
    type_line: str
    score: float
    shared_tags: list[str] = Field(default_factory=list)
    price_usd: float | None = None
    image_url: str = ""


class UIMissingCard(BaseModel):
    name: str
    oracle_id: str | None = None
    quantity_missing: int
    cheapest_usd: float | None = None
    is_commander: bool = False
    roles: list[str] = Field(default_factory=list)
    image_url: str = ""
    swaps: list[UISwapItem] = Field(default_factory=list)


class UIDeckCardItem(BaseModel):
    quantity: int = 1
    name: str
    set_code: str = ""
    collector_number: str = ""
    cmc: float = 0.0
    type_line: str = ""
    colors: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    is_commander: bool = False
    is_basic_land: bool = False
    owned: bool = True
    price_usd: float | None = None
    note: str = ""
    image_url: str = ""


_WUBRG_ORDER: dict[str, int] = {"W": 0, "U": 1, "B": 2, "R": 3, "G": 4}


def _deck_card_color_sort_key(item: UIDeckCardItem) -> tuple[int, float, int, str, str]:
    if item.is_commander:
        return (0, item.cmc, 0, "", item.name.lower())
    front_type = item.type_line.split("//", 1)[0].lower()
    if item.is_basic_land or "land" in front_type:
        return (9, 1.0 if item.is_basic_land else 0.0, 0, "", item.name.lower())
    cols = sorted(
        {c for c in item.colors if c in _WUBRG_ORDER},
        key=lambda c: _WUBRG_ORDER[c],
    )
    if len(cols) == 1:
        return (1 + _WUBRG_ORDER[cols[0]], item.cmc, 0, cols[0], item.name.lower())
    if len(cols) == 2:
        return (6, item.cmc, 2, "".join(cols), item.name.lower())
    if len(cols) >= 3:
        return (7, item.cmc, len(cols), "".join(cols), item.name.lower())
    return (8, item.cmc, 0, "", item.name.lower())


class UIDeckEntry(BaseModel):
    deck_id: str
    deck_name: str
    source: str
    created_at: str = ""
    summary: str = ""
    style_tags: list[str] = Field(default_factory=list)
    commanders: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    total_nonbasic_cards: int
    owned_count: int
    missing_count: int
    missing_after_swaps: int
    missing_cost_usd: float
    missing_items: list[UIMissingCard] = Field(default_factory=list)
    cards: list[UIDeckCardItem] = Field(default_factory=list)


class UICommanderOption(BaseModel):
    name: str
    color_identity: list[str] = Field(default_factory=list)
    owned: bool = True
    location: str = ""
    edhrec_rank: int | None = None
    price_usd: float | None = None
    type_line: str = ""
    image_url: str = ""


class UIUpgradeSuggestion(BaseModel):
    scryfall_id: str
    name: str
    set_code: str
    collector_number: str
    location: str = ""
    color_identity: list[str] = Field(default_factory=list)
    cmc: float = 0.0
    type_line: str = ""
    roles: list[str] = Field(default_factory=list)
    unit_usd: float | None = None
    edhrec_rank: int | None = None
    image_url: str = ""
    score: float = 0.0


class DashboardPayload(BaseModel):
    generated_at: str
    data_dir: str
    total_cards: int
    unique_rows: int
    estimated_value_usd: float
    deck_count: int
    locations: list[str] = Field(default_factory=list)
    collection: list[UICollectionItem] = Field(default_factory=list)
    decks: list[UIDeckEntry] = Field(default_factory=list)
    owned_commanders: list[str] = Field(default_factory=list)
    commander_options: list[UICommanderOption] = Field(default_factory=list)
    prebuilt_decks: dict[str, BuiltCommanderDeck] = Field(default_factory=dict)
    deck_upgrades: dict[str, list[UIUpgradeSuggestion]] = Field(default_factory=dict)
    exports: dict[str, str] = Field(default_factory=dict)


def _enrich_deck_report(
    report: DeckGapsReport,
    catalog: CardCatalog,
    *,
    include_items: bool,
) -> UIDeckEntry:
    s = report.summary
    ui_items: list[UIMissingCard] = []
    if include_items:
        for item in report.items:
            m_card: CardPrinting | None = None
            if item.missing.oracle_id:
                found = catalog.find_by_oracle_id(item.missing.oracle_id)
                if found:
                    m_card = found[0]
            if m_card is None:
                found_name = catalog.find_by_name(item.missing.name)
                if found_name:
                    m_card = found_name[0]
            m_img = scryfall_image_url(m_card, m_card.scryfall_id if m_card else "")

            ui_swaps: list[UISwapItem] = []
            for sw in item.swaps:
                sw_card = catalog.get_by_scryfall_id(sw.scryfall_id)
                ui_swaps.append(
                    UISwapItem(
                        scryfall_id=sw.scryfall_id,
                        name=sw.name,
                        set_code=sw.set_code,
                        collector_number=sw.collector_number,
                        cmc=sw.cmc,
                        type_line=sw.type_line,
                        score=sw.score,
                        shared_tags=sw.shared_tags,
                        price_usd=sw.price_usd,
                        image_url=scryfall_image_url(sw_card, sw.scryfall_id),
                    )
                )

            ui_items.append(
                UIMissingCard(
                    name=item.missing.name,
                    oracle_id=item.missing.oracle_id,
                    quantity_missing=item.missing.quantity_missing,
                    cheapest_usd=item.missing.cheapest_usd,
                    is_commander=item.missing.is_commander,
                    roles=item.roles,
                    image_url=m_img,
                    swaps=ui_swaps,
                )
            )

    return UIDeckEntry(
        deck_id=s.deck_id,
        deck_name=s.deck_name,
        source=s.source,
        commanders=s.commanders,
        color_identity=s.color_identity,
        total_nonbasic_cards=s.total_nonbasic_cards,
        owned_count=s.owned_count,
        missing_count=s.missing_count,
        missing_after_swaps=s.missing_after_swaps,
        missing_cost_usd=s.missing_cost_usd,
        missing_items=ui_items,
    )


def build_dashboard_payload(
    data_dir: Path | str | None = None,
    *,
    top_decks: int = 50,
    swaps_per_card: int = 3,
    prebuild_commanders: int = 5,
    include_exports: bool = True,
) -> DashboardPayload:
    """Build the complete JSON payload backing ``mtg ui`` and ``mtg report``."""
    root = get_data_dir(data_dir)
    db_path = get_cards_db_path(root)
    if not db_path.exists():
        raise FileNotFoundError(f"Card cache not found at {db_path}. Run `mtg cards sync` first.")

    store = CollectionStore(root)
    rows: list[CollectionRow] = store.read_rows()
    decks = load_all_decks(get_decks_dir(root))
    cfg = load_recommend_config(root)
    card_tags_map = _load_card_tags(get_card_tags_path(root))
    has_explicit_worthy = "commander_worthy" in card_tags_map

    collection_items: list[UICollectionItem] = []
    locations_set: set[str] = set()
    est_value = 0.0

    with (
        CardCatalog(db_path) as catalog,
        RoleResolver(get_oracle_tags_db_path(root)) as roles,
    ):
        for row in rows:
            card = catalog.get_by_scryfall_id(row.scryfall_id)
            unit = _effective_unit_price(card, row.finish)
            line_val = round((unit or 0.0) * row.quantity, 2)
            est_value += line_val
            if row.location:
                locations_set.add(row.location)

            card_roles = sorted(roles.tags_for_card(card)) if card is not None else []
            name_low = row.name.strip().lower()
            item_tags = sorted(
                tag for tag, name_set in card_tags_map.items() if name_low in name_set
            )
            if has_explicit_worthy:
                is_worthy = "commander_worthy" in item_tags
            else:
                is_basic = card.is_basic_land if card else False
                is_worthy = not is_basic and (
                    (unit is not None and unit >= 0.75)
                    or (
                        card is not None
                        and card.edhrec_rank is not None
                        and card.edhrec_rank <= 3500
                    )
                )
            collection_items.append(
                UICollectionItem(
                    scryfall_id=row.scryfall_id,
                    oracle_id=card.oracle_id if card else None,
                    name=row.name,
                    set_code=row.set,
                    set_name=card.set_name if card else "",
                    collector_number=row.collector_number,
                    finish=row.finish,
                    quantity=row.quantity,
                    condition=row.condition,
                    language=row.language,
                    location=row.location,
                    cmc=card.cmc if card else 0.0,
                    mana_cost=card.mana_cost if card else "",
                    type_line=card.type_line if card else "",
                    colors=list(card.colors) if card else [],
                    color_identity=card.color_identity if card else [],
                    rarity=card.rarity if card else "",
                    roles=card_roles,
                    tags=item_tags,
                    commander_worthy=is_worthy,
                    unit_usd=unit,
                    line_usd=line_val,
                    edhrec_rank=card.edhrec_rank if card else None,
                    image_url=scryfall_image_url(card, row.scryfall_id),
                    is_commander_eligible=_is_valid_commander(card) if card else False,
                )
            )

        # Rank decks and attach gap + owned swap details for the top N decks.
        reports = [
            find_swaps_for_deck(
                deck,
                rows,
                catalog,
                roles,
                config=cfg,
                top_k=swaps_per_card,
            )
            for deck in decks
        ]
        reports.sort(
            key=lambda r: (
                r.summary.missing_count,
                r.summary.missing_after_swaps,
                r.summary.missing_cost_usd,
                r.summary.deck_name.lower(),
            )
        )
        limited_reports = reports[:top_decks] if top_decks > 0 else reports
        ui_decks = [
            _enrich_deck_report(rep, catalog, include_items=True) for rep in limited_reports
        ]

        # Attach created_at, summary, style_tags, and full decklist cards for ALL decks
        # (both owned and unowned) so the inner page UI stays 100% consistent.
        deck_by_id = {d.deck_id: d for d in decks}
        for ui_deck in ui_decks:
            raw_deck = deck_by_id.get(ui_deck.deck_id)
            if raw_deck is None:
                continue
            ui_deck.created_at = raw_deck.created_at
            ui_deck.summary = raw_deck.summary
            ui_deck.style_tags = list(raw_deck.style_tags)

            missing_by_oracle: dict[str, UIMissingCard] = {}
            missing_by_name: dict[str, UIMissingCard] = {}
            for m_item in ui_deck.missing_items:
                if m_item.oracle_id:
                    missing_by_oracle[m_item.oracle_id] = m_item
                missing_by_name[m_item.name.strip().lower()] = m_item

            deck_cards: list[UIDeckCardItem] = []
            for dc in raw_deck.all_cards():
                c_obj: CardPrinting | None = None
                if dc.scryfall_id:
                    c_obj = catalog.get_by_scryfall_id(dc.scryfall_id)
                if c_obj is None and dc.oracle_id:
                    found = catalog.find_by_oracle_id(dc.oracle_id)
                    if found:
                        c_obj = found[0]
                if c_obj is None:
                    found_n = catalog.find_by_name(dc.name)
                    if found_n:
                        c_obj = found_n[0]

                oid = (c_obj.oracle_id if c_obj else None) or dc.oracle_id
                m_match = (
                    (missing_by_oracle.get(oid) if oid else None)
                    or missing_by_name.get(dc.name.strip().lower())
                )
                is_owned = dc.is_basic_land or m_match is None
                unit_price = (
                    m_match.cheapest_usd
                    if (m_match is not None and m_match.cheapest_usd is not None)
                    else (c_obj.price_usd if c_obj else None)
                )
                deck_cards.append(
                    UIDeckCardItem(
                        quantity=dc.quantity,
                        name=dc.name,
                        set_code=c_obj.set_code if c_obj else "",
                        collector_number=c_obj.collector_number if c_obj else "",
                        cmc=c_obj.cmc if c_obj else 0.0,
                        type_line=c_obj.type_line if c_obj else "",
                        colors=list(c_obj.colors) if c_obj else [],
                        color_identity=list(c_obj.color_identity) if c_obj else [],
                        is_commander=dc.is_commander,
                        is_basic_land=dc.is_basic_land,
                        owned=is_owned,
                        price_usd=unit_price,
                        note=dc.note,
                        image_url=scryfall_image_url(c_obj, c_obj.scryfall_id if c_obj else ""),
                    )
                )

            deck_cards.sort(key=_deck_card_color_sort_key)
            ui_deck.cards = deck_cards

        # Owned Commander-legal legends for the Build from Owned tab.
        owned_unique = owned_unique_printings(rows, catalog)
        loc_by_oracle: dict[str, str] = {}
        for row in rows:
            c = catalog.get_by_scryfall_id(row.scryfall_id)
            if c is not None and row.location:
                key = c.oracle_id or c.scryfall_id
                loc_by_oracle.setdefault(key, row.location)

        commanders = [c for c in owned_unique.values() if _is_valid_commander(c)]
        commanders.sort(
            key=lambda c: (c.edhrec_rank if c.edhrec_rank is not None else 999_999, c.name.lower())
        )
        owned_commander_names = [c.name for c in commanders]
        commander_options = [
            UICommanderOption(
                name=c.name,
                color_identity=c.color_identity,
                owned=True,
                location=loc_by_oracle.get(c.oracle_id or c.scryfall_id, ""),
                edhrec_rank=c.edhrec_rank,
                price_usd=c.price_usd,
                type_line=c.type_line,
                image_url=scryfall_image_url(c, c.scryfall_id),
            )
            for c in commanders
        ]

        # Loose-card upgrade suggestions for owned / close decks.
        core_roles = {
            "ramp", "draw", "removal", "wipe", "counterspell", "tutor", "protection",
            "card advantage",
        }
        deck_by_id = {d.deck_id: d for d in decks}
        loose_candidates: list[UICollectionItem] = []
        seen_loose_oracle: set[str] = set()
        for item in collection_items:
            if not item.location.lower().startswith("loose"):
                continue
            if "basic land" in item.type_line.lower():
                continue
            key = item.oracle_id or item.name.lower()
            if key in seen_loose_oracle:
                continue
            seen_loose_oracle.add(key)
            loose_candidates.append(item)

        deck_upgrades: dict[str, list[UIUpgradeSuggestion]] = {}
        for ui_deck in ui_decks:
            if ui_deck.missing_count > 0 and ui_deck.missing_after_swaps > 10:
                continue
            raw_deck = deck_by_id.get(ui_deck.deck_id)
            if raw_deck is None:
                continue
            deck_ci = set(ui_deck.color_identity)
            in_deck_names = {c.name.strip().lower() for c in raw_deck.all_cards()}
            in_deck_oracles = {c.oracle_id for c in raw_deck.all_cards() if c.oracle_id}
            scored: list[UIUpgradeSuggestion] = []
            for item in loose_candidates:
                if item.name.strip().lower() in in_deck_names:
                    continue
                if item.oracle_id and item.oracle_id in in_deck_oracles:
                    continue
                if not set(item.color_identity).issubset(deck_ci):
                    continue
                has_core = bool(set(item.roles) & core_roles)
                price_pts = min(item.unit_usd or 0.0, 25.0) * 3.0
                role_pts = 25.0 if has_core else 0.0
                rank_pts = max(0.0, 40.0 - (item.edhrec_rank or 30_000) / 750.0)
                score = round(price_pts + role_pts + rank_pts, 1)
                scored.append(
                    UIUpgradeSuggestion(
                        scryfall_id=item.scryfall_id,
                        name=item.name,
                        set_code=item.set_code,
                        collector_number=item.collector_number,
                        location=item.location,
                        color_identity=item.color_identity,
                        cmc=item.cmc,
                        type_line=item.type_line,
                        roles=item.roles[:4],
                        unit_usd=item.unit_usd,
                        edhrec_rank=item.edhrec_rank,
                        image_url=item.image_url,
                        score=score,
                    )
                )
            scored.sort(key=lambda u: (-u.score, -(u.unit_usd or 0.0), u.name.lower()))
            deck_upgrades[ui_deck.deck_id] = scored[:25]

        prebuilt: dict[str, BuiltCommanderDeck] = {}
        for cmd_name in owned_commander_names[:prebuild_commanders]:
            prebuilt[cmd_name] = build_commander_deck(
                cmd_name,
                rows,
                catalog,
                roles,
                config=cfg,
            )

        exports: dict[str, str] = {}
        if include_exports:
            exports = {
                "moxfield": export_moxfield_csv(rows),
                "manabox": export_manabox_csv(rows, catalog=catalog),
                "text": export_moxfield_text(rows),
            }

    return DashboardPayload(
        generated_at=datetime.now(UTC).isoformat(),
        data_dir=str(root),
        total_cards=sum(r.quantity for r in rows),
        unique_rows=len(rows),
        estimated_value_usd=round(est_value, 2),
        deck_count=len(decks),
        locations=sorted(locations_set),
        collection=collection_items,
        decks=ui_decks,
        owned_commanders=owned_commander_names,
        commander_options=commander_options,
        prebuilt_decks=prebuilt,
        deck_upgrades=deck_upgrades,
        exports=exports,
    )
