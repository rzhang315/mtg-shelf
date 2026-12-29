"""CLI entry point for the ``mtg`` command."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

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
from mtgshelf.config import get_cards_db_path, get_data_dir
from mtgshelf.io.archidekt import export_archidekt_csv, parse_archidekt_csv
from mtgshelf.io.common import resolve_import_rows
from mtgshelf.io.manabox import export_manabox_csv, parse_manabox_csv
from mtgshelf.io.moxfield import export_moxfield_csv, parse_moxfield_csv
from mtgshelf.io.text import export_moxfield_text, parse_deck_text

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
app.add_typer(cards_app, name="cards")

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
        Path | None,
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
        Path | None,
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
        Path | None,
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
        str | None,
        typer.Option("--set", "-s", help="Set code (e.g., cmr)."),
    ] = None,
    collector_number: Annotated[
        str | None,
        typer.Option("--number", "-n", help="Collector number (e.g., 472)."),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option("--name", help="Card name (full or front face of a DFC)."),
    ] = None,
    scryfall_id: Annotated[
        str | None,
        typer.Option("--scryfall-id", help="Exact Scryfall UUID."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Print machine-readable JSON output."),
    ] = False,
    data_dir: Annotated[
        Path | None,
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
        str | None,
        typer.Option("--location", help="Override location/binder label for imported cards."),
    ] = None,
    batch_id: Annotated[
        str | None,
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
        Path | None,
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
        Path | None,
        typer.Option("--output", "-o", help="Write export to a file instead of stdout."),
    ] = None,
    location: Annotated[
        str | None,
        typer.Option("--location", help="Export only cards in this location/binder."),
    ] = None,
    data_dir: Annotated[
        Path | None,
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
    catalog: CardCatalog | None = None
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
        console.print(
            f"[green]Exported {len(rows)} row(s)[/green] ({fmt}) -> {output}"
        )
    else:
        typer.echo(rendered, nl=False)


@app.command("undo")
def undo_batch(
    batch_id: Annotated[
        str,
        typer.Argument(help="Batch ID to reverse from ledger.jsonl."),
    ],
    data_dir: Annotated[
        Path | None,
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
        Path | None,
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
