# Agent Instructions (`AGENTS.md`)

Rules for coding agents working in `rzhang315/mtg-shelf`:

## Hard Invariants
- Change `collection.csv` only through `store.apply` (and `store.undo`) so `ledger.jsonl` stays true.
- Never guess a printing. If set + collector number cannot be uniquely matched with an agreeing card name, mark it `ambiguous` (or `name_only` / `not_found`) and ask the user.
- No network calls in tests. Use local fixtures under `tests/fixtures/` (`tests/conftest.py` blocks live sockets).
- Keep personal data (`collection.csv`, `ledger.jsonl`, `scans/`, `decks/`, `cache/cards.sqlite`) and personal card photos strictly out of this repo. Default data directory is `~/mtg-data/` (override with `MTG_DATA_DIR`).
- Finish one build step and pass its acceptance check before starting the next.

## External Data Etiquette
- **Scryfall API:** Always send a descriptive `User-Agent` and `Accept: application/json` header. Prefer daily bulk `.jsonl.gz` files (`default_cards`, `oracle_tags`) via `https://api.scryfall.com/bulk-data` (`jsonl_download_uri`) over per-card API calls. Respect Scryfall rate limits (`2 req/s` on `/cards/search`, `/cards/named`, `/cards/random`, `/cards/collection` [max 75 cards/POST]; `10 req/s` on other `api.scryfall.com` methods).
- **MTGJSON:** Use `DeckList.json` / `https://mtgjson.com/api/v5/decks/<fileName>.json` for Commander precons.

## Build Order & Verification
1. **Step 1 — Card cache and lookup:** Five+ fixture cards resolve by set + collector number (`ruff check src tests && pytest -v`).
2. **Step 2 — Collection file, ledger, import, export:** Moxfield and ManaBox exports round-trip cleanly (verify against 1-card real exports before finalizing).
3. **Step 3 — Photo scan and review:** Every wrong or ambiguous read is flagged; idempotent batch apply by `photo_sha256`.
4. **Step 4 — Deck ingest and ranking:** Precons and pasted decklists rank against the collection by missing count & cheapest printing cost.
5. **Step 5 — Swaps and build:** Missing cards suggest legal owned Commander swaps using Scryfall Oracle Tags + fallback keyword rules.
6. **Step 6 — Public release polish:** README walkthrough, fake 200-card `sample_data/`, MIT license, green CI.

## Local Verification Command
```bash
uv run --extra dev ruff check src tests
uv run --extra dev pytest -v
```
