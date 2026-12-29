"""CLI entry point for the ``mtg`` command."""

import hashlib
import json
from datetime import datetime, timezone

UTC = timezone.utc
from pathlib import Path
from typing import Annotated, List, Literal, Optional

import typer
from rich.console import Console
from rich.table import Table

from mtgshelf import __version__
from mtgshelf.cards.db import read_db_metadata
from mtgshelf.cards.lookup import CardCatalog, LookupResult
from mtgshelf.cards.sync import (
    DEFAULT_BULK_TYPE,
    build_cards_db_from_file,
    sync_cards,
)
from mtgshelf.collection.store import CollectionStore
from mtgshelf.config import (
    get_cards_db_path,
    get_data_dir,
    get_decks_dir,
    get_oracle_tags_db_path,
    get_scans_dir,
)
from mtgshelf.decks.ingest import ingest_deck_text
from mtgshelf.decks.models import find_deck_by_id_or_name, load_all_decks, save_deck
from mtgshelf.decks.precons import import_precons_from_dir, sync_mtgjson_precons
from mtgshelf.io.archidekt import export_archidekt_csv, parse_archidekt_csv
from mtgshelf.io.common import resolve_import_rows
from mtgshelf.io.manabox import export_manabox_csv, parse_manabox_csv
from mtgshelf.io.moxfield import export_moxfield_csv, parse_moxfield_csv
from mtgshelf.io.text import export_moxfield_text, parse_deck_text
from mtgshelf.recommend.build import build_commander_deck
from mtgshelf.recommend.roles import (
    RoleResolver,
    build_oracle_tags_db_from_file,
    load_recommend_config,
    sync_oracle_tags,
)
from mtgshelf.recommend.substitute import find_swaps_for_deck, rank_decks_with_swaps
from mtgshelf.scan.gemini import (
    DEFAULT_GEMINI_MODEL,
    create_template_batch,
    scan_photo_with_gemini,
)
from mtgshelf.scan.resolve import (
    DEFAULT_MIN_EXACT_CONFIDENCE,
    apply_scan_batch,
    resolve_scan_batch,
)
from mtgshelf.scan.schema import load_scan_batch, save_scan_batch
from mtgshelf.ui.server import serve_ui
from mtgshelf.ui.template import write_html_report

SiteFormat = Literal["moxfield", "manabox", "archidekt", "text"]

app = typer.Typer(
    name="mtg",
    help="Local-first Magic: The Gathering collection and Commander deck CLI.",
    no_args_is_help=True,
)
cards_app = typer.Typer(
    help="Sync and query the local Scryfall SQLite card cache.",
    no_args_is_help=True,
)
decks_app = typer.Typer(
    help="Manage Commander decklists, precons, ranking, and owned swaps.",
    no_args_is_help=True,
)
app.add_typer(cards_app, name="cards")
app.add_typer(decks_app, name="decks")

console = Console(soft_wrap=True)


@app.callback(invoke_without_command=True)
def main(
    version: Annotated[
        bool,
        typer.Option("--version", "-v", help="Show mtg-shelf version and exit."),
    ] = False,
) -> None:
    if version:
        console.print(f"mtg-shelf {__version__}")
        raise typer.Exit()


@cards_app.command("sync")
def cards_sync(
    bulk_type: Annotated[
        str,
        typer.Option(help="Scryfall bulk data type (default: default_cards)."),
    ] = DEFAULT_BULK_TYPE,
    from_file: Annotated[
        Optional[Path],
        typer.Option(
            "--from-file",
            help="Build cards.sqlite from a local Scryfall .jsonl.gz/.jsonl/.json file.",
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Rebuild even if the local cache is already up to date."),
    ] = False,
    keep_archive: Annotated[
        bool,
        typer.Option(
            "--keep-archive",
            help="Keep the downloaded bulk archive alongside cards.sqlite.",
        ),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Download Scryfall bulk data and rebuild local cards.sqlite."""
    db_path = get_cards_db_path(data_dir)
    if from_file is not None:
        if not from_file.exists():
            console.print(f"[red]File not found:[/red] {from_file}")
            raise typer.Exit(code=1)
        result = build_cards_db_from_file(from_file, db_path, bulk_type=bulk_type)
        console.print(
            f"[green]Built card cache[/green] ({result.card_count:,} printings) -> {result.db_path}"
        )
        return

    result = sync_cards(
        db_path,
        bulk_type=bulk_type,
        force=force,
        keep_archive=keep_archive,
    )
    if result.skipped_download:
        console.print(
            f"[cyan]Card cache already up to date[/cyan] "
            f"({result.card_count:,} printings, updated {result.updated_at}) -> {result.db_path}"
        )
    else:
        console.print(
            f"[green]Synced {result.bulk_type}[/green] "
            f"({result.card_count:,} printings, updated {result.updated_at}) -> {result.db_path}"
        )


@cards_app.command("info")
def cards_info(
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Show metadata about the local cards.sqlite cache."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[yellow]No card cache found at {db_path}.[/yellow] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    meta = read_db_metadata(db_path)
    table = Table(title=f"Card Cache: {db_path}")
    table.add_column("Field", style="bold")
    table.add_column("Value")
    for key in ("bulk_type", "card_count", "bulk_updated_at", "synced_at", "schema_version"):
        if key in meta:
            table.add_row(key, meta[key])
    console.print(table)


@cards_app.command("lookup")
def cards_lookup(
    set_code: Annotated[
        Optional[str],
        typer.Option("--set", "-s", help="Set code (e.g., cmr)."),
    ] = None,
    collector_number: Annotated[
        Optional[str],
        typer.Option("--number", "-n", help="Collector number (e.g., 472)."),
    ] = None,
    name: Annotated[
        Optional[str],
        typer.Option("--name", help="Card name (full or front face of a DFC)."),
    ] = None,
    scryfall_id: Annotated[
        Optional[str],
        typer.Option("--scryfall-id", help="Exact Scryfall UUID."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print machine-readable JSON output."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Look up a printing in the local SQLite card cache."""
    if not any([set_code, collector_number, name, scryfall_id]):
        console.print("[red]Provide --scryfall-id, --set + --number, or --name.[/red]")
        raise typer.Exit(code=2)

    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    with CardCatalog(db_path) as catalog:
        if scryfall_id:
            card = catalog.get_by_scryfall_id(scryfall_id)
            result = (
                LookupResult(
                    status="exact",
                    card=card,
                    candidates=[card],
                    reason="Matched by Scryfall ID.",
                )
                if card is not None
                else LookupResult(
                    status="not_found",
                    reason=f"Scryfall ID '{scryfall_id}' not found.",
                )
            )
        else:
            result = catalog.resolve_printing(
                set_code=set_code,
                collector_number=collector_number,
                name=name,
            )

    if as_json:
        typer.echo(json.dumps(result.model_dump(mode="json"), indent=2))
    else:
        console.print(f"[bold]Match:[/bold] {result.status} — {result.reason}")
        if result.candidates:
            table = Table()
            table.add_column("Set", style="cyan")
            table.add_column("#", style="cyan")
            table.add_column("Name", style="bold")
            table.add_column("Type")
            table.add_column("USD", justify="right")
            table.add_column("Scryfall ID")
            for card in result.candidates:
                usd = f"${card.price_usd:.2f}" if card.price_usd is not None else "-"
                table.add_row(
                    card.set_code.upper(),
                    card.collector_number,
                    card.name,
                    card.type_line,
                    usd,
                    card.scryfall_id,
                )
            console.print(table)

    if result.status == "not_found":
        raise typer.Exit(code=1)


@app.command("import")
def import_collection(
    file: Annotated[
        Path,
        typer.Argument(help="Path to the CSV or text file to import."),
    ],
    from_site: Annotated[
        str,
        typer.Option(
            "--from",
            help="Source format: moxfield, manabox, archidekt, or text.",
        ),
    ],
    location: Annotated[
        Optional[str],
        typer.Option("--location", help="Override location/binder label for imported cards."),
    ] = None,
    batch_id: Annotated[
        Optional[str],
        typer.Option("--batch-id", help="Explicit batch ID (defaults to date + file hash)."),
    ] = None,
    include_non_binders: Annotated[
        bool,
        typer.Option(
            "--include-non-binders",
            help="For ManaBox exports, also import non-binder rows (decks/lists).",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Resolve rows and preview without writing collection.csv."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Import a Moxfield, ManaBox, Archidekt CSV, or Moxfield text list into collection.csv."""
    fmt = from_site.strip().lower()
    if fmt not in ("moxfield", "manabox", "archidekt", "text"):
        console.print(
            f"[red]Unsupported format '{from_site}'.[/red] "
            "Use one of: moxfield, manabox, archidekt, text."
        )
        raise typer.Exit(code=2)

    if not file.exists():
        console.print(f"[red]File not found:[/red] {file}")
        raise typer.Exit(code=1)

    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    raw_bytes = file.read_bytes()
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    raw_text = raw_bytes.decode("utf-8")

    skipped_rows = 0
    if fmt == "moxfield":
        parsed = parse_moxfield_csv(raw_text)
    elif fmt == "manabox":
        parsed, skipped_rows = parse_manabox_csv(
            raw_text,
            include_non_binders=include_non_binders,
        )
    elif fmt == "archidekt":
        parsed = parse_archidekt_csv(raw_text)
    else:
        parsed = parse_deck_text(raw_text, location=location or "")

    with CardCatalog(db_path) as catalog:
        plan = resolve_import_rows(
            parsed,
            catalog,
            location_override=location,
            skipped_rows=skipped_rows,
        )

    if plan.unresolved:
        table = Table(title=f"Unresolved Rows ({len(plan.unresolved)}) — Nothing Applied")
        table.add_column("Line", justify="right")
        table.add_column("Status", style="yellow")
        table.add_column("Input")
        table.add_column("Reason")
        for item in plan.unresolved:
            loc_str = f"{item.row.name}"
            if item.row.set_code or item.row.collector_number:
                loc_str += f" ({item.row.set_code or '?'} #{item.row.collector_number or '?'})"
            table.add_row(str(item.row.line_number), item.status, loc_str, item.reason)
        console.print(table)
        raise typer.Exit(code=1)

    total_cards = sum(item.quantity for item in plan.resolved)
    if dry_run:
        console.print(
            f"[cyan]Dry run OK:[/cyan] {len(plan.resolved)} rows ({total_cards} cards) resolved"
            + (f", {plan.skipped_rows} non-binder rows skipped." if plan.skipped_rows else ".")
        )
        return

    effective_batch_id = (
        batch_id.strip()
        if batch_id
        else f"{datetime.now(UTC).strftime('%Y-%m-%d')}-{fmt}-{file_hash[:6]}"
    )

    store = CollectionStore(data_dir)
    result = store.apply(
        effective_batch_id,
        plan.resolved,
        source=f"import:{fmt}:{file.name}",
        source_hash=file_hash,
    )

    if result.skipped_duplicate:
        console.print(f"[yellow]Skipped duplicate import:[/yellow] {result.reason}")
        return

    console.print(
        f"[green]Imported batch {result.batch_id}[/green]: "
        f"{result.cards_added} cards across {result.rows_changed} row(s) -> {store.collection_path}"
        + (f" ({plan.skipped_rows} non-binder rows skipped)" if plan.skipped_rows else "")
    )


@app.command("export")
def export_collection(
    to_site: Annotated[
        str,
        typer.Option(
            "--to",
            help="Export format: moxfield, manabox, archidekt, or text.",
        ),
    ],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Write export to a file instead of stdout."),
    ] = None,
    location: Annotated[
        Optional[str],
        typer.Option("--location", help="Export only cards in this location/binder."),
    ] = None,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Export collection.csv to Moxfield, ManaBox, Archidekt CSV, or Moxfield text."""
    fmt = to_site.strip().lower()
    if fmt not in ("moxfield", "manabox", "archidekt", "text"):
        console.print(
            f"[red]Unsupported format '{to_site}'.[/red] "
            "Use one of: moxfield, manabox, archidekt, text."
        )
        raise typer.Exit(code=2)

    store = CollectionStore(data_dir)
    rows = store.read_rows()
    if location is not None:
        loc_norm = location.strip().lower()
        rows = [r for r in rows if r.location.strip().lower() == loc_norm]

    db_path = get_cards_db_path(data_dir)
    catalog: Optional[CardCatalog] = None
    try:
        if db_path.exists() and fmt in ("manabox", "archidekt"):
            catalog = CardCatalog(db_path)

        if fmt == "moxfield":
            rendered = export_moxfield_csv(rows)
        elif fmt == "manabox":
            rendered = export_manabox_csv(rows, catalog=catalog)
        elif fmt == "archidekt":
            rendered = export_archidekt_csv(rows, catalog=catalog)
        else:
            rendered = export_moxfield_text(rows)
    finally:
        if catalog is not None:
            catalog.close()

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
        console.print(f"[green]Exported {len(rows)} row(s)[/green] ({fmt}) -> {output}")
    else:
        typer.echo(rendered, nl=False)


@app.command("undo")
def undo_batch(
    batch_id: Annotated[
        str,
        typer.Argument(help="Batch ID to reverse from ledger.jsonl."),
    ],
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Reverse one applied batch in collection.csv and log the undo in ledger.jsonl."""
    store = CollectionStore(data_dir)
    try:
        result = store.undo(batch_id)
    except (KeyError, ValueError) as exc:
        console.print(f"[red]Undo failed:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Undid batch {result.target_batch_id}[/green]: "
        f"removed {result.cards_removed} card(s) across {result.rows_changed} row(s)."
    )


@app.command("status")
def collection_status(
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Show a summary of collection.csv and recent ledger batches."""
    root = get_data_dir(data_dir)
    store = CollectionStore(root)
    rows = store.read_rows()
    ledger = store.read_ledger()

    total_cards = sum(r.quantity for r in rows)
    table = Table(title=f"Collection Status: {root}")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row("Collection file", str(store.collection_path))
    table.add_row("Unique rows", str(len(rows)))
    table.add_row("Total cards", str(total_cards))
    table.add_row("Ledger entries", str(len(ledger)))
    console.print(table)


@app.command("scan")
def scan_photos(
    photos: Annotated[
        List[Path],
        typer.Argument(help="One or more card photo paths to scan."),
    ],
    template: Annotated[
        bool,
        typer.Option(
            "--template",
            help="Create skeleton batch JSON (with photo_sha256) for agent/manual reading.",
        ),
    ] = False,
    model: Annotated[
        str,
        typer.Option("--model", help="Gemini model name when using GEMINI_API_KEY."),
    ] = DEFAULT_GEMINI_MODEL,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Read card photos into scan batch JSON files under <data_dir>/scans/."""
    scans_dir = get_scans_dir(data_dir)
    for photo in photos:
        if not photo.exists():
            console.print(f"[red]Photo not found:[/red] {photo}")
            raise typer.Exit(code=1)
        if template:
            batch = create_template_batch(photo)
        else:
            try:
                batch = scan_photo_with_gemini(photo, model=model)
            except RuntimeError as exc:
                console.print(f"[red]{exc}[/red]")
                raise typer.Exit(code=1) from exc
        out_path = save_scan_batch(batch, scans_dir / f"{batch.batch_id}.json")
        console.print(
            f"[green]Wrote batch {batch.batch_id}[/green] "
            f"({len(batch.cards)} card(s)) -> {out_path}"
        )


@app.command("resolve")
def resolve_batch_cmd(
    batch_file: Annotated[
        Path,
        typer.Argument(help="Path to a scan batch JSON file."),
    ],
    min_confidence: Annotated[
        float,
        typer.Option(
            "--min-confidence",
            help="Minimum read_confidence required for automatic 'exact' status.",
        ),
    ] = DEFAULT_MIN_EXACT_CONFIDENCE,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Match scanned card rows to local cards.sqlite and print a review table."""
    if not batch_file.exists():
        console.print(f"[red]Batch file not found:[/red] {batch_file}")
        raise typer.Exit(code=1)

    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    batch = load_scan_batch(batch_file)
    with CardCatalog(db_path) as catalog:
        resolved = resolve_scan_batch(
            batch,
            catalog,
            min_exact_confidence=min_confidence,
        )
    save_scan_batch(resolved, batch_file)

    table = Table(title=f"Scan Review: {resolved.batch_id} ({resolved.photo})")
    table.add_column("Pos")
    table.add_column("Read")
    table.add_column("Set #")
    table.add_column("Conf", justify="right")
    table.add_column("Match")
    table.add_column("Candidates / Note")

    needs_review = 0
    for card in resolved.cards:
        if card.match != "exact" and card.approved is not True:
            needs_review += 1
        style = "green" if card.match == "exact" else "yellow"
        cand_summary = card.note
        if card.match != "exact" and card.candidates:
            preview = ", ".join(
                f"{c.set_code.upper()} #{c.collector_number} ({c.name})"
                for c in card.candidates[:3]
            )
            cand_summary = f"{card.note} | Options: {preview}"
        table.add_row(
            card.position,
            card.name_read,
            f"{card.set_read} #{card.number_read}",
            f"{card.read_confidence:.2f}",
            f"[{style}]{card.match}[/{style}]",
            cand_summary,
        )
    console.print(table)
    if needs_review:
        console.print(
            f"[yellow]{needs_review} row(s) need review[/yellow] before running `mtg apply`."
        )


@app.command("apply")
def apply_batch_cmd(
    batch_file: Annotated[
        Path,
        typer.Argument(help="Path to a resolved scan batch JSON file."),
    ],
    location: Annotated[
        str,
        typer.Option("--location", help="Default location/binder for cards in this batch."),
    ] = "",
    allow_partial: Annotated[
        bool,
        typer.Option(
            "--allow-partial",
            help="Apply confirmed exact/approved rows even if other rows remain unapproved.",
        ),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Apply confirmed scan rows to collection.csv and append to ledger.jsonl."""
    if not batch_file.exists():
        console.print(f"[red]Batch file not found:[/red] {batch_file}")
        raise typer.Exit(code=1)

    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    batch = load_scan_batch(batch_file)
    store = CollectionStore(data_dir)
    with CardCatalog(db_path) as catalog:
        summary = apply_scan_batch(
            batch,
            store,
            catalog,
            location=location,
            allow_partial=allow_partial,
        )

    if summary.apply_result.skipped_duplicate:
        console.print(f"[yellow]Skipped duplicate photo:[/yellow] {summary.apply_result.reason}")
        return

    if not summary.apply_result.applied:
        console.print(f"[red]Apply blocked:[/red] {summary.apply_result.reason}")
        for flagged in summary.flagged_unapproved:
            console.print(
                f"  - {flagged.position}: {flagged.name_read} [{flagged.match}] — {flagged.note}"
            )
        raise typer.Exit(code=1)

    console.print(
        f"[green]Applied scan batch {summary.batch_id}[/green]: "
        f"{summary.apply_result.cards_added} cards across "
        f"{summary.apply_result.rows_changed} row(s) -> {store.collection_path}"
    )


@decks_app.command("add")
def decks_add(
    file: Annotated[
        Path,
        typer.Argument(help="Path to a pasted decklist text file."),
    ],
    name: Annotated[
        Optional[str],
        typer.Option("--name", help="Display name for the saved deck (defaults to file stem)."),
    ] = None,
    commander: Annotated[
        Optional[List[str]],
        typer.Option("--commander", "-c", help="Explicit commander card name (repeatable)."),
    ] = None,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Parse a pasted decklist and save it under <data_dir>/decks/."""
    if not file.exists():
        console.print(f"[red]Deck file not found:[/red] {file}")
        raise typer.Exit(code=1)

    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    deck_name = name.strip() if name else file.stem.replace("_", " ").replace("-", " ").title()
    with CardCatalog(db_path) as catalog:
        deck = ingest_deck_text(
            file.read_text(encoding="utf-8"),
            name=deck_name,
            catalog=catalog,
            commander_names=commander,
        )

    out_path = save_deck(deck, get_decks_dir(data_dir))
    total_cards = sum(c.quantity for c in deck.all_cards())
    console.print(
        f"[green]Saved deck '{deck.name}'[/green] ({deck.deck_id}, {total_cards} cards, "
        f"identity={''.join(deck.color_identity) or 'C'}) -> {out_path}"
    )


@decks_app.command("import-precons")
def decks_import_precons(
    from_dir: Annotated[
        Optional[Path],
        typer.Option("--from-dir", help="Load local MTGJSON precon .json files from a folder."),
    ] = None,
    limit: Annotated[
        Optional[int],
        typer.Option("--limit", help="Maximum number of MTGJSON precons to download."),
    ] = None,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Import Commander preconstructed decks from a local folder or MTGJSON."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    decks_dir = get_decks_dir(data_dir)
    with CardCatalog(db_path) as catalog:
        if from_dir is not None:
            if not from_dir.exists():
                console.print(f"[red]Directory not found:[/red] {from_dir}")
                raise typer.Exit(code=1)
            imported = import_precons_from_dir(from_dir, decks_dir, catalog)
        else:
            imported = sync_mtgjson_precons(decks_dir, catalog, limit=limit)

    console.print(f"[green]Imported {len(imported)} Commander precon(s)[/green] -> {decks_dir}")


@decks_app.command("rank")
def decks_rank(
    top: Annotated[
        Optional[int],
        typer.Option("--top", help="Show only the top N ranked decks."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print machine-readable JSON output."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Rank saved decks and precons by missing non-basic cards and cheapest missing cost."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    decks = load_all_decks(get_decks_dir(data_dir))
    if not decks:
        console.print("[yellow]No saved decks found.[/yellow] Run `mtg decks add` first.")
        raise typer.Exit(code=1)

    store = CollectionStore(data_dir)
    rows = store.read_rows()
    cfg = load_recommend_config(get_data_dir(data_dir))
    with (
        CardCatalog(db_path) as catalog,
        RoleResolver(get_oracle_tags_db_path(data_dir)) as roles,
    ):
        ranked = rank_decks_with_swaps(decks, rows, catalog, roles, config=cfg)

    if top is not None:
        ranked = ranked[:top]

    if as_json:
        typer.echo(json.dumps([item.model_dump(mode="json") for item in ranked], indent=2))
        return

    table = Table(title="Commander Deck Ranking (Fewest Missing Non-Basic Cards)")
    table.add_column("#", justify="right")
    table.add_column("Deck", style="bold")
    table.add_column("ID", style="cyan")
    table.add_column("Colors")
    table.add_column("Owned", justify="right")
    table.add_column("Missing", justify="right")
    table.add_column("After Swaps", justify="right")
    table.add_column("Missing $", justify="right")

    for idx, summary in enumerate(ranked, start=1):
        table.add_row(
            str(idx),
            summary.deck_name,
            summary.deck_id,
            "".join(summary.color_identity) or "C",
            f"{summary.owned_count}/{summary.total_nonbasic_cards}",
            str(summary.missing_count),
            str(summary.missing_after_swaps),
            f"${summary.missing_cost_usd:.2f}",
        )
    console.print(table)


@cards_app.command("sync-tags")
def cards_sync_tags(
    from_file: Annotated[
        Optional[Path],
        typer.Option(
            "--from-file",
            help="Build oracle_tags.sqlite from a local Scryfall oracle_tags file.",
        ),
    ] = None,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Download Scryfall's oracle_tags bulk file into local oracle_tags.sqlite."""
    tags_db = get_oracle_tags_db_path(data_dir)
    if from_file is not None:
        if not from_file.exists():
            console.print(f"[red]File not found:[/red] {from_file}")
            raise typer.Exit(code=1)
        count = build_oracle_tags_db_from_file(from_file, tags_db)
        console.print(f"[green]Built Oracle Tags cache[/green] ({count:,} tag links) -> {tags_db}")
        return

    count = sync_oracle_tags(tags_db)
    console.print(f"[green]Synced Oracle Tags[/green] ({count:,} tag links) -> {tags_db}")


@decks_app.command("gaps")
def decks_gaps(
    deck_query: Annotated[
        str,
        typer.Argument(help="Deck ID, deck name, or path to a saved deck JSON."),
    ],
    limit: Annotated[
        int,
        typer.Option("--limit", "-k", help="Maximum owned swaps shown per missing card."),
    ] = 3,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print machine-readable JSON output."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """List missing cards in a deck with up to 3 legal owned Commander swaps each."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    try:
        deck = find_deck_by_id_or_name(get_decks_dir(data_dir), deck_query)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    store = CollectionStore(data_dir)
    rows = store.read_rows()
    cfg = load_recommend_config(get_data_dir(data_dir))
    with (
        CardCatalog(db_path) as catalog,
        RoleResolver(get_oracle_tags_db_path(data_dir)) as roles,
    ):
        report = find_swaps_for_deck(
            deck,
            rows,
            catalog,
            roles,
            config=cfg,
            top_k=limit,
        )

    if as_json:
        typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
        return

    s = report.summary
    console.print(
        f"[bold]{s.deck_name}[/bold] ({''.join(s.color_identity) or 'C'}) — "
        f"Owned: {s.owned_count}/{s.total_nonbasic_cards}, "
        f"Missing: {s.missing_count} (${s.missing_cost_usd:.2f}), "
        f"After swaps: {s.missing_after_swaps}"
    )
    if not report.items:
        console.print("[green]You already own every non-basic card in this deck![/green]")
        return

    table = Table(title=f"Missing Cards & Owned Swaps: {s.deck_name}")
    table.add_column("Missing Card", style="bold")
    table.add_column("USD", justify="right")
    table.add_column("Roles")
    table.add_column("Top Owned Swaps (Score)")

    for item in report.items:
        usd = f"${item.missing.cheapest_usd:.2f}" if item.missing.cheapest_usd is not None else "-"
        roles_str = ", ".join(item.roles[:4]) if item.roles else "-"
        if item.missing.is_commander:
            swaps_str = "[yellow]Commander (no auto-swap)[/yellow]"
        elif item.swaps:
            swaps_str = "; ".join(f"{sw.name} ({sw.score:.2f})" for sw in item.swaps)
        else:
            swaps_str = "-"
        table.add_row(item.missing.name, usd, roles_str, swaps_str)
    console.print(table)


@app.command("build")
def build_deck_cmd(
    commander: Annotated[
        str,
        typer.Argument(help="Commander card name (must be owned in collection.csv)."),
    ],
    output: Annotated[
        Optional[Path],
        typer.Option("--output", "-o", help="Write drafted decklist in Moxfield text format."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print machine-readable JSON output."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Draft a 100-card Commander-legal list from owned cards only."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    store = CollectionStore(data_dir)
    rows = store.read_rows()
    cfg = load_recommend_config(get_data_dir(data_dir))
    with (
        CardCatalog(db_path) as catalog,
        RoleResolver(get_oracle_tags_db_path(data_dir)) as roles,
    ):
        try:
            built = build_commander_deck(
                commander,
                rows,
                catalog,
                roles,
                config=cfg,
            )
        except ValueError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc

    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(built.to_moxfield_text(), encoding="utf-8")
        console.print(
            f"[green]Wrote {built.total_cards}-card list for {built.commander.name}[/green] "
            f"-> {output}"
        )
        return

    if as_json:
        typer.echo(json.dumps(built.model_dump(mode="json"), indent=2))
        return

    console.print(
        f"[bold]{built.commander.name}[/bold] ({''.join(built.color_identity) or 'C'}) — "
        f"{built.total_cards}/100 owned cards"
    )
    table = Table(title="Role Breakdown")
    table.add_column("Role", style="bold")
    table.add_column("Count", justify="right")
    for role_name in ("lands", "ramp", "draw", "removal", "wipe", "theme"):
        table.add_row(role_name, str(built.role_counts.get(role_name, 0)))
    console.print(table)
    for note in built.notes:
        console.print(f"[yellow]Note:[/yellow] {note}")


@app.command("ui")
def ui_cmd(
    host: Annotated[
        str,
        typer.Option("--host", help="Bind address (default: 127.0.0.1, localhost only)."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", "-p", help="Local port for the web UI server."),
    ] = 8765,
    top_decks: Annotated[
        int,
        typer.Option("--top-decks", help="Maximum ranked decks included in the UI."),
    ] = 50,
    no_browser: Annotated[
        bool,
        typer.Option("--no-browser", help="Do not automatically open the default browser."),
    ] = False,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Start a lightweight local web UI for Chrome (Collection, Rank, Swaps, Builder)."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    console.print(
        f"[green]Serving mtg-shelf UI[/green] at http://{host}:{port} "
        f"(data: {get_data_dir(data_dir)}). Press Ctrl+C to stop."
    )
    serve_ui(
        data_dir,
        host=host,
        port=port,
        top_decks=top_decks,
        open_browser=not no_browser,
    )


@app.command("report")
def report_cmd(
    output: Annotated[
        Optional[Path],
        typer.Option(
            "--output",
            "-o",
            help="Path for the static HTML dashboard (defaults to <data_dir>/report.html).",
        ),
    ] = None,
    top_decks: Annotated[
        int,
        typer.Option("--top-decks", help="Maximum ranked decks embedded in the report."),
    ] = 50,
    data_dir: Annotated[
        Optional[Path],
        typer.Option("--data-dir", help="Override MTG_DATA_DIR for this command."),
    ] = None,
) -> None:
    """Generate a self-contained static HTML dashboard file (no server required)."""
    db_path = get_cards_db_path(data_dir)
    if not db_path.exists():
        console.print(f"[red]Card cache not found at {db_path}.[/red] Run `mtg cards sync`.")
        raise typer.Exit(code=1)

    target = output or (get_data_dir(data_dir) / "report.html")
    written = write_html_report(target, data_dir=data_dir, top_decks=top_decks)
    console.print(f"[green]Wrote static HTML dashboard[/green] -> {written}")
