# mtg-shelf

Local-first command-line tool and agent workflow for managing a Magic: The Gathering collection, scanning card photos into a versioned collection file, ranking Commander decks by missing cards, and suggesting owned replacements.

Your collection lives in plain files (`collection.csv` + append-only `ledger.jsonl`) outside this repository (`~/mtg-data/` by default, overridable via `MTG_DATA_DIR`). Websites like Moxfield, ManaBox, and Archidekt are treated as CSV import/export targets — no logins, no scraping, no vendor lock-in.

```mermaid
flowchart LR
  A[Card photos] --> B[Gemini / Agent reads]
  B --> C[Batch JSON]
  C --> D[Scryfall SQLite check]
  D --> E[Your review]
  E --> F[collection.csv + ledger.jsonl]
  F --> G[Moxfield / ManaBox CSV export]
  F --> H[Commander deck ranking]
  H --> I[Owned swaps]
```

## Quickstart (Step 1: Local Scryfall Card Cache & Lookup)

Requires Python 3.11+.

```bash
# Install in editable mode (with uv or pip)
uv sync --extra dev
# or: pip install -e ".[dev]"

# Download Scryfall's default_cards bulk file (.jsonl.gz) and build ~/mtg-data/cache/cards.sqlite
mtg cards sync

# Inspect cache metadata
mtg cards info

# Resolve a specific printing by set + collector number
mtg cards lookup --set cmr --number 472

# Verify a set + collector number against an expected card name
mtg cards lookup --set cmr --number 472 --name "Sol Ring"

# List known printings by card name (also matches front face of double-faced cards)
mtg cards lookup --name "Bala Ged Recovery"
```

Override the private data folder with `MTG_DATA_DIR`:

```bash
export MTG_DATA_DIR=~/my-mtg-data
```

## Build Status

| Step | Scope | Status |
|---|---|---|
| 1 | Card cache (`cards.sqlite` from Scryfall `.jsonl.gz` bulk data) and lookup | Complete |
| 2 | `collection.csv`, `ledger.jsonl`, `apply`/`undo`, Moxfield/ManaBox/Archidekt CSV import & export | Planned |
| 3 | Photo scan batch JSON, Scryfall resolver, interactive review | Planned |
| 4 | Deck ingest, MTGJSON Commander precons, missing-card ranking | Planned |
| 5 | Role tags (`oracle_tags` bulk + fallback), owned Commander swaps, 100-card builder | Planned |
| 6 | Sample 200-card demo collection & v0.1 release polish | Planned |

## Development & Tests

Tests never make network calls — outbound sockets are blocked in `tests/conftest.py`, and all tests run against local fixtures in `tests/fixtures/`.

```bash
uv run --extra dev ruff check src tests
uv run --extra dev pytest -v
```

## Data Attribution & Legal Notices

- **Card Data & Oracle Tags:** Powered by [Scryfall](https://scryfall.com) bulk data files (`default_cards` and `oracle_tags`). Prices in Scryfall bulk data are daily estimates only; check stores for final prices.
- **Preconstructed Decklists:** Powered by [MTGJSON](https://mtgjson.com).
- **Wizards of the Coast Fan Content Policy:**
  > `mtg-shelf` is unofficial Fan Content permitted under the Fan Content Policy. Not approved/endorsed by Wizards. Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.

## License

MIT — see [`LICENSE`](./LICENSE).
