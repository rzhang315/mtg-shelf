# Offline 200-Card Demo Dataset (`sample_data/`)

Try every `mtg-shelf` command offline in under a minute without downloading Scryfall bulk files or touching your personal `~/mtg-data/` folder:

```bash
export MTG_DATA_DIR=/tmp/mtg-shelf-demo
rm -rf "$MTG_DATA_DIR"

# 1. Build cards.sqlite from the demo catalog
mtg cards sync --from-file sample_data/cards_demo.jsonl

# 2. Import the fake 200-card Moxfield CSV collection
mtg import sample_data/collection_moxfield.csv --from moxfield
mtg status

# 3. Resolve & apply a sample photo scan batch, then undo it cleanly
cp sample_data/sample_scan_batch.json "$MTG_DATA_DIR/demo_batch.json"
mtg resolve "$MTG_DATA_DIR/demo_batch.json"
mtg apply "$MTG_DATA_DIR/demo_batch.json" --location "Scan Demo"
mtg undo 2026-12-28-demo01

# 4. Import sample MTGJSON Commander precons and rank by missing cards + swaps
mtg decks import-precons --from-dir sample_data/precons
mtg decks rank

# 5. Inspect missing cards & top 3 legal owned Commander swaps
mtg decks gaps dm1-vault-of-shadows

# 6. Draft a 100-card Commander-legal deck from owned cards only
mtg build "Veyran of the Vault"

# 7. Export your collection back to Moxfield CSV or text
mtg export --to moxfield --output "$MTG_DATA_DIR/export_moxfield.csv"
```
