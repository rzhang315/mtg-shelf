# Agent Instructions (`AGENTS.md`)

Rules for coding agents working in `rzhang315/mtg-shelf`:

## Hard Invariants
- Change `collection.csv` only through `CollectionStore.apply` (and `CollectionStore.undo`) so `ledger.jsonl` stays true.
- Never guess a printing. If set + collector number cannot be uniquely matched with an agreeing card name (watch out for same-character variants like different *Saheeli* cards), mark it `ambiguous` (or `name_only` / `not_found`) and ask the user.
- For missing-only card/deck imports, always filter out `layout == "art_series"` (e.g., `Negate // Negate`, `Island // Island`) and deduplicate against `collection.csv` by exact `oracle_id`.
- `save_deck(deck, decks_dir)` takes the **directory** `Path`, never a `.json` file path (passing a `.json` path creates `<id>.json/<id>.json` and breaks `load_all_decks()`).
- No network calls in tests. Use local fixtures under `tests/fixtures/` and `sample_data/` (`tests/conftest.py` blocks live sockets).
- Keep personal data (`collection.csv`, `ledger.jsonl`, `card_tags.json`, `scans/`, `decks/`, `cache/*.sqlite`) and personal card photos strictly out of this repo. Default data directory is `~/mtg-data/` (override with `MTG_DATA_DIR`).
- Finish one build step and pass its acceptance check before starting the next.

## External Data Etiquette
- **Scryfall API:** Always send a descriptive `User-Agent` and `Accept: application/json` header. Prefer daily bulk `.jsonl.gz` files (`default_cards`, `oracle_tags`) via `https://api.scryfall.com/bulk-data` (`jsonl_download_uri`) over per-card API calls. Respect Scryfall rate limits (`2 req/s` on `/cards/search`, `/cards/named`, `/cards/random`, `/cards/collection` [max 75 cards/POST]; `10 req/s` on other `api.scryfall.com` methods).
- **MTGJSON:** Use `DeckList.json` / `https://mtgjson.com/api/v5/decks/<fileName>.json` for Commander precons.

## Module Layout
- `src/mtgshelf/cards/`: `models.py`, `db.py`, `sync.py`, `lookup.py` — Scryfall `.jsonl.gz` sync and offline SQLite lookup.
- `src/mtgshelf/collection/`: `models.py`, `ledger.py`, `store.py` — transactional `collection.csv` + append-only `ledger.jsonl`.
- `src/mtgshelf/io/`: `common.py`, `moxfield.py`, `manabox.py`, `archidekt.py`, `text.py` — CSV & Moxfield deck text import/export.
- `src/mtgshelf/scan/`: `prompt.md`, `schema.py`, `gemini.py`, `resolve.py` — photo batch JSON, Gemini REST API, and strict Scryfall review/apply.
- `src/mtgshelf/decks/`: `models.py` (`Deck.summary`, `Deck.style_tags`, `DeckCard.note`, `all_cards()`), `ingest.py`, `precons.py` — decklist ingestion and MTGJSON precon loader.
- `src/mtgshelf/recommend/`: `missing.py`, `roles.py`, `substitute.py`, `build.py` — Oracle-ID gap analysis, Scryfall Oracle Tags + keyword fallback, legal owned swaps, and 100-card Commander builder (`allow_unowned_commander=True`). For high-signal deck brews/upgrades, use **2-stage hybrid curation + red-team audit**: (1) SQLite owned/color-identity filter → LLM reading full oracle text, (2) when upgrading a precon, diff directly against the precon JSON so core precon bombs aren't dropped, (3) purge parasitic tribal/off-color/anti-synergy filler (e.g., lone Giants, off-color cost reducers, combat-damage triggers under damage-preventing commanders, small creatures in Polymorph lists, Aura-dropping sac spells in Enchantress) and annotate unavoidable filler with `DeckCard.note`, (4) materialize upgrades as new named deck versions (thematic name, never `v2`) with `summary` + `style_tags`.
- `src/mtgshelf/ui/`: `payload.py`, `server.py`, `template.py`, `dashboard.html` — minimal **2-tab** master-detail localhost UI with **zero extra buttons**: `Decks` keyed by commander (newest-first versions, ranked by fewest missing cards, style-tag filter, synergy summaries, opt-in unowned precons toggle, inline Scryfall commander drafting, inner list sorted strictly **Commander → Color [`W/U/B/R/G/2-Color/3+ Color/Colorless/Lands`] → Mana Value** with subtle `DeckCard.note`); `Collection` sorted **Color → Mana Value** with direct Scryfall links and `<data_dir>/card_tags.json` (`★ Commander Worthy` / `Bulk / Box Away`) + `All Loose Piles` inside existing dropdowns. Keep `src/` compatible with Apple's signed Python 3.9 (`timezone.utc`, `Optional[...]` in Typer signatures). Note: `dashboard.html` reloads per request, but `models.py`/`payload.py` edits require restarting `mtg ui`.
- `src/mtgshelf/cli.py`: Typer entry point for `mtg`.

## Build Status (Steps 1–6 Complete)
1. **Step 1 — Card cache and lookup:** Verified in `tests/test_cards_sync.py` & `tests/test_cards_lookup.py`.
2. **Step 2 — Collection, ledger, import, export:** Verified in `tests/test_collection_store.py` & `tests/test_io_roundtrip.py`.
3. **Step 3 — Photo scan and review:** Verified in `tests/test_scan_step3.py` (20-card wrong-read flagging gate).
4. **Step 4 — Deck ingest and ranking:** Verified in `tests/test_decks_step4.py`.
5. **Step 5 — Roles, owned swaps, and 100-card builder:** Verified in `tests/test_recommend_step5.py`.
6. **Step 6 — Public release & 200-card demo:** Verified in `tests/test_demo_e2e_step6.py` against `sample_data/`.

## Local Verification Command
```bash
uv run --extra dev ruff check src tests
uv run --extra dev pytest -v
```
