"""Command-line interface, mainly for testing sources and the library."""

from __future__ import annotations

import json
from dataclasses import asdict

import typer
from sqlalchemy import select

from . import sources
from .config import Settings
from .db import Series, make_sessionmaker, upsert_series

app = typer.Typer(help="ManhuaScraper: index and scrape manhua.", no_args_is_help=True)


def _resolve(source: str | None, series: str) -> tuple[sources.Source, str]:
    if series.startswith(("http://", "https://")):
        found = sources.find_for_url(series)
        if not found:
            raise typer.BadParameter("No source recognises that URL")
        return found
    if not source:
        raise typer.BadParameter("Give --source, or pass a full URL")
    return sources.get(source), series


@app.command("sources")
def list_sources() -> None:
    """List available site sources."""
    for key, cls in sorted(sources.available().items()):
        typer.echo(f"{key:15} {cls.name:20} {cls.base_url}")


@app.command()
def search(source: str, query: str = typer.Argument(""), page: int = 1) -> None:
    """Search a source. Leave QUERY empty for popular series."""
    src = sources.get(source)
    for r in src.search(query, page):
        typer.echo(f"{r.series_id:45} {r.title}")


@app.command()
def info(
    series: str = typer.Argument(..., help="Series id or a URL from the site"),
    source: str | None = typer.Option(None, "--source", "-s"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show metadata and chapter list of a series."""
    src, sid = _resolve(source, series)
    d = src.get_series(sid)
    if as_json:
        typer.echo(json.dumps(asdict(d), default=str, indent=2))
        return
    typer.echo(f"{d.title}  [{d.status.value}]")
    typer.echo(f"  url:     {d.url}")
    typer.echo(f"  cover:   {d.cover_url}")
    typer.echo(f"  authors: {', '.join(d.authors) or '-'}   artists: {', '.join(d.artists) or '-'}")
    typer.echo(f"  genres:  {', '.join(d.genres) or '-'}")
    typer.echo(f"  chapters: {len(d.chapters)}")
    for c in d.chapters[-10:]:
        lock = " (locked)" if c.locked else ""
        typer.echo(f"    {c.display_name}{lock}  {c.published_at or ''}")


@app.command()
def pages(
    series: str,
    chapter: str = typer.Argument(..., help="Chapter number"),
    source: str | None = typer.Option(None, "--source", "-s"),
) -> None:
    """List the page image URLs of one chapter."""
    src, sid = _resolve(source, series)
    d = src.get_series(sid)
    match = [c for c in d.chapters if c.number_str == chapter or c.chapter_id == chapter]
    if not match:
        raise typer.BadParameter(f"Chapter {chapter} not found")
    for p in src.get_pages(match[0]):
        tiles = f"  (tiles {p.tiles.cols}x{p.tiles.rows})" if p.tiles else ""
        typer.echo(f"{p.index:3} {p.url}{tiles}")


@app.command()
def add(
    series: str = typer.Argument(..., help="Series id or a URL from the site"),
    source: str | None = typer.Option(None, "--source", "-s"),
) -> None:
    """Add a series to the library and index all its chapters."""
    settings = Settings.from_env()
    Session = make_sessionmaker(str(settings.db_path))
    src, sid = _resolve(source, series)
    details = src.get_series(sid)
    with Session.begin() as session:
        s, new = upsert_series(session, details)
        typer.echo(f"Added '{s.title}' from {src.name}: {len(s.chapters)} chapters ({len(new)} new)")


@app.command("list")
def list_series() -> None:
    """List series in the library."""
    settings = Settings.from_env()
    Session = make_sessionmaker(str(settings.db_path))
    with Session() as session:
        for s in session.scalars(select(Series).order_by(Series.title)):
            typer.echo(f"{s.id:4} {s.source:12} {len(s.chapters):5} ch  {s.title}")


if __name__ == "__main__":
    app()
