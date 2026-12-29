"""CLI entry point for the ``mtg`` command."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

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
from mtgshelf.config import get_cards_db_path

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

console = Console()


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
