# mtg-shelf

Local-first Magic: The Gathering collection manager, photo-scan resolver, and Commander deck gap/swap recommender — built to pair cleanly with AI coding agents (like Antigravity) or run standalone from the terminal.

Your master collection lives in plain files (`collection.csv` + append-only `ledger.jsonl`) outside this repository (`~/mtg-data/` by default, overridable via `MTG_DATA_DIR`). Websites such as Moxfield, ManaBox, and Archidekt are treated as CSV/text import & export targets — no logins, no scraping, no unofficial write APIs.

```mermaid
flowchart LR
  A[Card photos] --> B[Gemini / Agent reads]
  B --> C[Batch JSON]
  C --> D[Scryfall SQLite check]
  D --> E[Your review]
  E --> F[collection.csv + ledger.jsonl]
  F --> G[Moxfield / ManaBox / Archidekt exports]
  F --> H[Commander deck ranking]
  H --> I[Owned legal swaps & 100-card build]
```

## Install

Requires Python 3.11+.

```bash
git clone https://github.com/rzhang315/mtg-shelf.git
cd mtg-shelf
uv sync --extra dev
# or: pip install -e ".[dev]"
```

## Try the 200-Card Offline Demo (60 Seconds)

Run the full workflow offline against the fake 200-card dataset in [`sample_data/`](./sample_data/README.md) without downloading bulk files or touching `~/mtg-data/`:

```bash
export MTG_DATA_DIR=/tmp/mtg-shelf-demo
mtg cards sync --from-file sample_data/cards_demo.jsonl
mtg import sample_data/collection_moxfield.csv --from moxfield
mtg decks import-precons --from-dir sample_data/precons
mtg decks rank
mtg decks gaps dm1-vault-of-shadows
mtg build "Veyran of the Vault"
```

## Real Collection Quickstart

```bash
# 1. Sync Scryfall's daily default_cards and oracle_tags bulk files (.jsonl.gz)
mtg cards sync
mtg cards sync-tags

# 2. Import an existing collection (Moxfield, ManaBox, Archidekt CSV, or Moxfield deck text)
mtg import my_collection.csv --from moxfield
mtg status

# 3. Scan new card photos (up to 9 cards per flat, glare-free photo)
#    - With an API key: export GEMINI_API_KEY=... && mtg scan inbox/IMG_0412.jpg
#    - Inside an agent (no API key needed): mtg scan inbox/IMG_0412.jpg --template
mtg resolve ~/mtg-data/scans/<batch_id>.json
mtg apply ~/mtg-data/scans/<batch_id>.json --location "Binder 1"

# 4. Reverse any batch cleanly via append-only ledger.jsonl
mtg undo <batch_id>

# 5. Load Commander precons from MTGJSON or paste any decklist, then rank & inspect swaps
mtg decks import-precons --limit 25
mtg decks add my_commander_deck.txt --name "My Brew"
mtg decks rank
mtg decks gaps my-brew

# 6. Draft a 100-card Commander-legal deck strictly from cards you own
mtg build "Atraxa, Praetors' Voice" --output drafted_deck.txt

# 7. Export back to Moxfield, ManaBox, Archidekt, or Moxfield text
mtg export --to moxfield --output moxfield_upload.csv
```

## Command Reference

| Command | What it does |
|---|---|
| `mtg cards sync` | Downloads Scryfall's `default_cards` `.jsonl.gz` bulk file and builds `cards.sqlite` atomically |
| `mtg cards sync-tags` | Downloads Scryfall's `oracle_tags` `.jsonl.gz` bulk file into `oracle_tags.sqlite` |
| `mtg cards info` | Shows metadata (printing count, updated timestamp) for `cards.sqlite` |
| `mtg cards lookup` | Resolves a printing by `--set`/`--number`, `--name`, or `--scryfall-id` without guessing |
| `mtg scan <photos>` | Reads card photos into batch JSON (`GEMINI_API_KEY` or `--template` for agent reading) |
| `mtg resolve <batch>` | Matches scanned rows to `cards.sqlite` and prints a review table (`exact`/`name_only`/`ambiguous`/`not_found`) |
| `mtg apply <batch>` | Adds confirmed rows to `collection.csv` + `ledger.jsonl` (idempotent on `photo_sha256`) |
| `mtg undo <batch>` | Reverses one applied batch cleanly while preserving append-only `ledger.jsonl` |
| `mtg import <file> --from <site>` | Imports `moxfield`, `manabox`, `archidekt`, or `text` (Moxfield deck export) |
| `mtg export --to <site>` | Exports `collection.csv` to `moxfield`, `manabox`, `archidekt`, or `text` |
| `mtg status` | Shows unique rows, total card count, and ledger entry count |
| `mtg decks add <file>` | Parses a pasted decklist into normalized deck JSON |
| `mtg decks import-precons` | Imports Commander precons from MTGJSON or a local directory (`--from-dir`) |
| `mtg decks rank` | Ranks decks by missing non-basic cards, missing cards after swaps, and cheapest missing cost |
| `mtg decks gaps <deck>` | Lists missing cards in a deck with up to 3 legal owned Commander swaps each |
| `mtg build <commander>` | Drafts a 100-card Commander-legal list from owned cards only using role quotas |
| `mtg ui` | Starts a local localhost web UI for Chrome (Collection, Deck Ranking, Owned Swaps, Builder) |
| `mtg report` | Generates a self-contained static `report.html` dashboard (no server required) |

## Private Data Layout (`~/mtg-data/` or `$MTG_DATA_DIR`)

Personal collection data and card photos live outside this repository:

```text
~/mtg-data/
  collection.csv        # Master collection (11 columns; sorted for clean git diffs)
  ledger.jsonl          # Append-only apply/undo audit log
  recommend.json        # Optional tuning overrides for swap weights & builder role quotas
  inbox/                # Photos to scan
  scans/                # One JSON file per scanned photo batch
  decks/                # Saved decklists and imported MTGJSON precons
  cache/
    cards.sqlite        # Local Scryfall printings cache
    oracle_tags.sqlite  # Local Scryfall Tagger oracle tags cache
```

## Tuning Swap Weights & Builder Quotas

Drop an optional `recommend.json` into `MTG_DATA_DIR` to tune the defaults:

```json
{
  "weights": {
    "role_tag_overlap": 0.5,
    "mana_value_closeness": 0.2,
    "same_card_type": 0.2,
    "popularity_closeness": 0.1
  },
  "quotas": {
    "lands": 37,
    "ramp": 10,
    "draw": 10,
    "removal": 8,
    "wipe": 3
  },
  "min_swap_score": 0.25
}
```

## Development & Offline Test Suite

Tests never make network calls — live sockets are blocked globally in [`tests/conftest.py`](./tests/conftest.py).

```bash
uv run --extra dev ruff check src tests
uv run --extra dev pytest -v
```

## Data Attribution & Legal Notices

- **Card Data & Oracle Tags:** Powered by [Scryfall](https://scryfall.com) bulk data files (`default_cards` and `oracle_tags`). Bulk price figures are daily estimates only; check stores for final prices.
- **Preconstructed Decklists:** Powered by [MTGJSON](https://mtgjson.com).
- **Wizards of the Coast Fan Content Policy:**
  > `mtg-shelf` is unofficial Fan Content permitted under the Fan Content Policy. Not approved/endorsed by Wizards. Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.

## License

MIT — see [`LICENSE`](./LICENSE).
