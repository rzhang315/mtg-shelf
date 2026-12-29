"""Assemble enriched collection, deck ranking, swaps, and builder data for the UI."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting
from mtgshelf.collection.models import CollectionRow
from mtgshelf.collection.store import CollectionStore
from mtgshelf.config import (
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
    color_identity: list[str] = Field(default_factory=list)
    rarity: str = ""
    roles: list[str] = Field(default_factory=list)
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


class UIDeckEntry(BaseModel):
    deck_id: str
    deck_name: str
    source: str
    commanders: list[str] = Field(default_factory=list)
    color_identity: list[str] = Field(default_factory=list)
    total_nonbasic_cards: int
    owned_count: int
    missing_count: int
    missing_after_swaps: int
    missing_cost_usd: float
    missing_items: list[UIMissingCard] = Field(default_factory=list)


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
    prebuilt_decks: dict[str, BuiltCommanderDeck] = Field(default_factory=dict)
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
                    color_identity=card.color_identity if card else [],
                    rarity=card.rarity if card else "",
                    roles=card_roles,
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

        # Owned Commander-legal legends for the Build from Owned tab.
        owned_unique = owned_unique_printings(rows, catalog)
        commanders = [c for c in owned_unique.values() if _is_valid_commander(c)]
        commanders.sort(
            key=lambda c: (c.edhrec_rank if c.edhrec_rank is not None else 999_999, c.name.lower())
        )
        owned_commander_names = [c.name for c in commanders]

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
        prebuilt_decks=prebuilt,
        exports=exports,
    )
