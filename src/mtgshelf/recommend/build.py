"""Draft a 100-card Commander deck from owned cards only using configurable role quotas."""

from __future__ import annotations

from pydantic import BaseModel, Field

from mtgshelf.cards.lookup import CardCatalog
from mtgshelf.cards.models import CardPrinting, normalize_card_name
from mtgshelf.collection.models import CollectionRow
from mtgshelf.recommend.roles import (
    BuildQuotas,
    RecommendConfig,
    RoleResolver,
    primary_card_types,
)
from mtgshelf.recommend.substitute import owned_unique_printings

_COLOR_TO_BASIC: dict[str, str] = {
    "W": "Plains",
    "U": "Island",
    "B": "Swamp",
    "R": "Mountain",
    "G": "Forest",
}


class BuiltDeckSlot(BaseModel):
    """One card slot inside a drafted owned-only Commander deck."""

    name: str
    set_code: str
    collector_number: str
    scryfall_id: str
    oracle_id: str | None = None
    quantity: int = 1
    role: str
    cmc: float = 0.0
    type_line: str = ""
    image_url: str = ""


class BuiltCommanderDeck(BaseModel):
    """Drafted Commander deck built strictly from owned cards."""

    commander: BuiltDeckSlot
    commander_owned: bool = True
    commander_price_usd: float | None = None
    color_identity: list[str] = Field(default_factory=list)
    cards: list[BuiltDeckSlot] = Field(default_factory=list)
    total_cards: int
    role_counts: dict[str, int] = Field(default_factory=dict)
    quotas: BuildQuotas
    notes: list[str] = Field(default_factory=list)

    def to_moxfield_text(self) -> str:
        """Render the drafted list in Moxfield text format."""
        lines = [
            f"1 {self.commander.name} ({self.commander.set_code.upper()}) "
            f"{self.commander.collector_number}"
        ]
        for slot in sorted(self.cards, key=lambda s: s.name.lower()):
            lines.append(
                f"{slot.quantity} {slot.name} ({slot.set_code.upper()}) {slot.collector_number}"
            )
        return "\n".join(lines) + "\n"


def _is_valid_commander(card: CardPrinting) -> bool:
    if card.commander_legality != "legal":
        return False
    tl = card.type_line.lower()
    if "legendary" in tl and "creature" in tl:
        return True
    if "can be your commander" in (card.oracle_text or "").lower():
        return True
    return False


def _rank_key(card: CardPrinting) -> tuple[int, float, str]:
    rank = card.edhrec_rank if card.edhrec_rank is not None else 999_999
    return (rank, card.cmc, card.name.lower())


def _slot_from_card(card: CardPrinting, *, role: str, quantity: int = 1) -> BuiltDeckSlot:
    img = card.image_uri or (
        f"https://api.scryfall.com/cards/{card.scryfall_id}?format=image&version=normal"
        if card.scryfall_id
        else ""
    )
    return BuiltDeckSlot(
        name=card.name,
        set_code=card.set_code,
        collector_number=card.collector_number,
        scryfall_id=card.scryfall_id,
        oracle_id=card.oracle_id,
        quantity=quantity,
        role=role,
        cmc=card.cmc,
        type_line=card.type_line,
        image_url=img,
    )


def build_commander_deck(
    commander_name: str,
    collection_rows: list[CollectionRow],
    catalog: CardCatalog,
    role_resolver: RoleResolver,
    *,
    config: RecommendConfig | None = None,
    allow_unowned_commander: bool = False,
) -> BuiltCommanderDeck:
    """Draft a Commander-legal 100-card deck using strictly owned cards."""
    cfg = config or RecommendConfig()
    quotas = cfg.quotas

    owned_by_oracle = owned_unique_printings(collection_rows, catalog)
    owned_quantities: dict[str, int] = {}
    for row in collection_rows:
        printing = catalog.get_by_scryfall_id(row.scryfall_id)
        if printing is None:
            continue
        key = printing.oracle_id or printing.scryfall_id
        owned_quantities[key] = owned_quantities.get(key, 0) + row.quantity

    query_norm = normalize_card_name(commander_name)
    commander: CardPrinting | None = None
    commander_owned = True
    for card in owned_by_oracle.values():
        if query_norm in (card.name_norm, card.front_name_norm):
            commander = card
            break

    if commander is None and allow_unowned_commander:
        candidates = [c for c in catalog.find_by_name(commander_name) if _is_valid_commander(c)]
        if candidates:
            candidates.sort(
                key=lambda c: (
                    0 if c.price_usd is not None else 1,
                    c.price_usd if c.price_usd is not None else 999_999.0,
                )
            )
            commander = candidates[0]
            commander_owned = False

    if commander is None:
        raise ValueError(f"Commander '{commander_name}' was not found in your owned collection.")
    if not _is_valid_commander(commander):
        raise ValueError(
            f"'{commander.name}' is not a legal Commander "
            f"(type='{commander.type_line}', legality='{commander.commander_legality}')."
        )

    commander_price = (
        catalog.cheapest_price_usd(commander.oracle_id)
        if commander.oracle_id
        else commander.price_usd
    )
    if commander_price is None:
        commander_price = commander.price_usd

    cmd_key = commander.oracle_id or commander.scryfall_id
    cmd_identity = set(commander.color_identity)

    # Filter owned pool to legal, in-color-identity cards other than the commander.
    legal_nonbasics: list[CardPrinting] = []
    owned_basics: list[tuple[CardPrinting, int]] = []
    for key, card in owned_by_oracle.items():
        if key == cmd_key:
            continue
        if card.commander_legality != "legal":
            continue
        if not set(card.color_identity).issubset(cmd_identity):
            continue
        if card.is_basic_land:
            owned_basics.append((card, owned_quantities.get(key, 1)))
        else:
            legal_nonbasics.append(card)

    legal_nonbasics.sort(key=_rank_key)
    tags_by_key = {
        (c.oracle_id or c.scryfall_id): role_resolver.tags_for_card(c) for c in legal_nonbasics
    }

    picked_keys: set[str] = set()
    slots: list[BuiltDeckSlot] = []
    role_counts: dict[str, int] = {
        "lands": 0,
        "wipe": 0,
        "removal": 0,
        "ramp": 0,
        "draw": 0,
        "theme": 0,
    }
    notes: list[str] = []
    if not commander_owned:
        price_str = f" (~${commander_price:.2f} cheapest)" if commander_price is not None else ""
        notes.append(
            f"Previewing unowned commander '{commander.name}'{price_str} — "
            "all 99 cards below are strictly from your owned collection."
        )

    def _pick_role(role_name: str, quota: int, *, allow_pure_land: bool = False) -> None:
        for card in legal_nonbasics:
            if role_counts[role_name] >= quota:
                break
            key = card.oracle_id or card.scryfall_id
            if key in picked_keys:
                continue
            types = primary_card_types(card.type_line)
            if not allow_pure_land and types == {"land"}:
                continue
            if role_name in tags_by_key[key]:
                picked_keys.add(key)
                slots.append(_slot_from_card(card, role=role_name))
                role_counts[role_name] += 1

    # 1. Fill non-land role quotas (most specific roles first: wipe -> removal -> ramp -> draw).
    _pick_role("wipe", quotas.wipe)
    _pick_role("removal", quotas.removal)
    _pick_role("ramp", quotas.ramp)
    _pick_role("draw", quotas.draw)

    # 2. Fill land quota: owned non-basic lands first, then owned basic lands inside identity.
    for card in legal_nonbasics:
        if role_counts["lands"] >= quotas.lands:
            break
        key = card.oracle_id or card.scryfall_id
        if key in picked_keys:
            continue
        if "land" in primary_card_types(card.type_line):
            picked_keys.add(key)
            slots.append(_slot_from_card(card, role="lands"))
            role_counts["lands"] += 1

    if role_counts["lands"] < quotas.lands and owned_basics:
        needed_basics = quotas.lands - role_counts["lands"]
        owned_basics.sort(key=lambda pair: pair[0].name.lower())
        # Distribute evenly across owned basic land types within color identity.
        basic_counts: dict[str, int] = {(c.oracle_id or c.scryfall_id): 0 for c, _ in owned_basics}
        basic_map = {(c.oracle_id or c.scryfall_id): (c, qty) for c, qty in owned_basics}
        made_progress = True
        while needed_basics > 0 and made_progress:
            made_progress = False
            for key, (_card, avail) in basic_map.items():
                if needed_basics <= 0:
                    break
                if basic_counts[key] < avail:
                    basic_counts[key] += 1
                    needed_basics -= 1
                    made_progress = True

        for key, qty in basic_counts.items():
            if qty > 0:
                card, _avail = basic_map[key]
                slots.append(_slot_from_card(card, role="lands", quantity=qty))
                role_counts["lands"] += qty

    # 3. Fill remaining slots up to 99 with highest-EDHREC-ranked owned theme spells.
    current_99 = sum(s.quantity for s in slots)
    for card in legal_nonbasics:
        if current_99 >= 99:
            break
        key = card.oracle_id or card.scryfall_id
        if key in picked_keys:
            continue
        if primary_card_types(card.type_line) == {"land"}:
            continue
        picked_keys.add(key)
        slots.append(_slot_from_card(card, role="theme"))
        role_counts["theme"] += 1
        current_99 += 1

    for role_name, target in (
        ("lands", quotas.lands),
        ("ramp", quotas.ramp),
        ("draw", quotas.draw),
        ("removal", quotas.removal),
        ("wipe", quotas.wipe),
    ):
        if role_counts[role_name] < target:
            notes.append(
                f"Role '{role_name}' filled {role_counts[role_name]}/{target} from owned cards."
            )

    total_cards = 1 + sum(s.quantity for s in slots)
    if total_cards < 100:
        basics_hint = ", ".join(
            _COLOR_TO_BASIC[c] for c in commander.color_identity if c in _COLOR_TO_BASIC
        )
        extra = f" (consider adding basic lands: {basics_hint})" if basics_hint else ""
        notes.append(f"Owned legal pool produced {total_cards}/100 cards{extra}.")

    return BuiltCommanderDeck(
        commander=_slot_from_card(commander, role="commander"),
        commander_owned=commander_owned,
        commander_price_usd=commander_price,
        color_identity=commander.color_identity,
        cards=slots,
        total_cards=total_cards,
        role_counts=role_counts,
        quotas=quotas,
        notes=notes,
    )
