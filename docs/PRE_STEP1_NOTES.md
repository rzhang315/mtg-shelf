# Pre-Step-1 Verification Notes (Checked 2026-12-28)

This file records the external API and format checks performed before writing Step 1 code.

## 1. Scryfall Bulk Data, Rate Limits & Tagger Tags

- **Bulk Data Endpoint:** `GET https://api.scryfall.com/bulk-data`
- **Format Change (2026):** Scryfall bulk files are distributed as **gzipped JSON Lines (`.jsonl.gz`)** exposed via the `jsonl_download_uri` field on each `bulk_data` object (not a single monolithic `.json` array). Streaming `gzip.open(...)` line-by-line keeps memory usage flat.
  - `default_cards` (~53.7 MB compressed `.jsonl.gz`): every printing in English (or printed language if non-English-only).
  - `oracle_tags` (~5.91 MB compressed `.jsonl.gz`): community Tagger functional role tags (`ramp`, `draw`, `removal`, etc.), joined to cards by `oracle_id` with tag hierarchy via `parent_ids` / `child_ids` (so Step 5 can load tags offline from bulk data instead of issuing paginated `/cards/search?q=otag:...` calls).
- **Required HTTP Headers:** Every request to `api.scryfall.com` must include a descriptive `User-Agent` and `Accept: application/json`.
- **Hard Rate Limits (`api.scryfall.com`):**
  - `/cards/search`, `/cards/named`, `/cards/random`, `/cards/collection`: `2 req/s` (`500 ms` spacing).
  - `/cards/collection` POST accepts at most **75 card references** per request.
  - `/cards/manifest`: `10 req/min`.
  - All other `api.scryfall.com` endpoints: `10 req/s` (`100 ms` spacing).
  - Bulk downloads from `*.scryfall.io` are not rate-limited.

## 2. MTGJSON Precon Decks

- Confirmed MTGJSON v5 exposes `DeckList.json`, individual deck JSON files at `https://mtgjson.com/api/v5/decks/<fileName>.json`, and `AllDeckFiles.tar.gz`, covering 186+ Commander precons (Commander 2011 through late 2026 releases) with `commander` and `mainBoard` fields.

## 3. Moxfield & ManaBox CSV Headers (To Lock With Real 1-Card Exports Before Step 2)

- **Moxfield collection export headers (verified Oct 2026):**
  `Count,Tradelist Count,Name,Edition,Condition,Language,Foil,Tags,Last Modified,Collector Number,Alter,Proxy,Purchase Price`
  - `Edition` is the lowercase Scryfall set code (e.g., `cmr`, `ltr`).
  - `Foil` is blank (nonfoil), `foil`, or `etched`.
- **ManaBox collection export headers (verified Oct 2026):**
  `Binder Name,Binder Type,Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID,Purchase price,Misprint,Altered,Condition,Language,Purchase price currency`
  - `Foil` is `normal`, `foil`, or `etched`.
  - Only `Binder Type == binder` rows represent owned storage (skip `list` / `deck` rows if exporting whole collection to avoid double-counting).
- **Live Moxfield Deck Export (verified 2026-12-28):**
  - Moxfield deck pages (`More -> Download / Export`) do **not** offer CSV export — they export **Moxfield Text format**:
    `<qty> <Card Name> (<SET>) <collector_number>[ *F*]` (e.g., `1 Abrade (VOW) 139 *F*`, `9 Island (TLA) 283`, `1 Identity Thief (PEMN) 64 *F*`), supporting 3–4 character alphanumeric set codes (`2XM`, `2X2`, `PEMN`, `TLA`) and foil (`*F*`) / etched (`*E*`) markers.
  - `mtg import <file> --from text` and `mtg export --to text` match this live format directly, while `moxfield` CSV handles the 13-column Collection export from Moxfield's Collection screen.
- **Action before Step 2:** Export 1 real card from your own Moxfield Collection and ManaBox accounts if you want to lock additional live edge cases (custom tags, non-English rows, purchase prices) against your personal exports.

## 4. Attribution & Legal

- Scryfall attribution and exact Wizards of the Coast Fan Content Policy notice are included in `README.md`.
