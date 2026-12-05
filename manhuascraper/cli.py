"""Command-line interface, mainly for testing sources and the library."""

from __future__ import annotations

import json
from dataclasses import asdict

import typer
from sqlalchemy import select

from . import indexers, sources
from .config import Settings
from .db import Series, make_sessionmaker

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
def lookup(
    query: str,
    indexer: str | None = typer.Option(None, "--indexer", "-i", help="mangaupdates (default) or mangadex"),
) -> None:
    """Search a metadata indexer (MangaUpdates unless --indexer says otherwise)."""
    idx = indexers.get(indexer or Settings.from_env().indexer)
    for r in idx.search(query):
        latest = f"{r.latest_chapter:g} ch" if r.latest_chapter else ""
        typer.echo(f"{r.indexer_id:15} {(r.type or ''):8} {(r.year or ''):5} {latest:8} {r.title}")


@app.command()
def add(
    series: str = typer.Argument(..., help="Indexer id (see `lookup`), a site series id, or a URL"),
    source: str | None = typer.Option(None, "--source", "-s", help="Add from this site instead of the indexer"),
    monitor: str = typer.Option("none", help="all, future or none"),
    indexer: str | None = typer.Option(None, "--indexer", "-i", help="Indexer of the id: mangaupdates (default) or mangadex"),
) -> None:
    """Add a series to the library, find it on every site and index its chapters."""
    from .service import Library

    lib = Library()
    by_url = None
    if series.startswith(("http://", "https://")):
        by_url = next(((k, i) for k in lib.indexer_keys() if (i := lib.indexer_for(k).id_from_url(series))), None)
    if by_url:
        sid = lib.add_series(by_url[1], monitor, indexer_key=by_url[0])
    elif source or series.startswith(("http://", "https://")):
        src, ssid = _resolve(source, series)
        sid = lib.add_series(None, monitor, src.key, ssid)
    else:
        sid = lib.add_series(series, monitor, indexer_key=indexer)
    with lib.Session() as session:
        s = session.get(Series, sid)
        sites = ", ".join(lk.source for lk in s.links if lk.source_series_id) or "no site"
        typer.echo(f"Added '{s.title}' ({s.index_state.value}): {len(s.chapters)} chapters on {sites}")


@app.command("list")
def list_series() -> None:
    """List series in the library."""
    settings = Settings.from_env()
    Session = make_sessionmaker(str(settings.db_path))
    with Session() as session:
        for s in session.scalars(select(Series).order_by(Series.title)):
            sites = ",".join(lk.source for lk in s.links if lk.source_series_id)
            typer.echo(f"{s.id:4} {s.index_state.value:8} {sites:24} {len(s.chapters):5} ch  {s.title}")


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0", envvar="MANHUASCRAPER_HOST"),
    port: int = typer.Option(8787, envvar="MANHUASCRAPER_PORT"),
) -> None:
    """Run the web UI, download worker and monitor."""
    import logging

    import uvicorn

    from .web import create_app

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(), host=host, port=port, log_level="info")


@app.command()
def download(
    series: str = typer.Argument(..., help="Series id or a URL from the site"),
    chapters: str = typer.Argument(..., help="Chapter numbers: 1,2,5-10"),
    source: str | None = typer.Option(None, "--source", "-s"),
) -> None:
    """Add a series (index only) and download the given chapters right now."""
    from sqlalchemy import select as sa_select

    from .db import Chapter, Series as SeriesRow
    from .service import Library, MonitorMode

    src, sid = _resolve(source, series)
    lib = Library()
    series_id = lib.add_series(None, MonitorMode.NONE, src.key, sid)
    wanted: set[float] = set()
    for part in chapters.split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            wanted.update(x for x in range(int(float(a)), int(float(b)) + 1))
        elif part.strip():
            wanted.add(float(part))
    with lib.Session() as session:
        title = session.get(SeriesRow, series_id).title
        ids = session.scalars(sa_select(Chapter.id).where(Chapter.series_id == series_id, Chapter.number.in_(wanted))).all()
    lib.set_chapters_state(list(ids), True)
    typer.echo(f"{title}: downloading {len(ids)} chapter(s) to {lib.settings.library_dir}")
    while lib.process_one():
        pass
    with lib.Session() as session:
        for c in session.scalars(sa_select(Chapter).where(Chapter.id.in_(ids)).order_by(Chapter.number)):
            typer.echo(f"  {c.number:g}: {c.state.value} {c.file_path or c.error or ''}")


auth_app = typer.Typer(help="Users, the web UI login and the API key.", no_args_is_help=True)
app.add_typer(auth_app, name="auth")


def _auth():
    from .auth import Auth

    return Auth(Settings.from_env().data_dir / "auth.json")


@auth_app.command("reset")
def auth_reset(yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask first")) -> None:
    """Forget the admins' passwords. The next visit to the web UI asks for a new admin login.

    Other users, everyone's reading progress and the API key stay. To set one user's password
    instead, use ``manhuascraper auth passwd NAME``."""
    if not yes:
        typer.confirm("Forget the admin login? Until a new one is made, anyone who opens the web UI can make it",
                      abort=True)
    _auth().reset()
    typer.echo("Admin login removed. Open the web UI to create a new one (the API key did not change).")


@auth_app.command("users")
def auth_users() -> None:
    """List the users (admins run ManhuaScraper, readers only use ManhuaReader)."""
    users = _auth().users
    if not users:
        typer.echo("No users yet: the web UI asks for the first (admin) login.")
    for u in users:
        adult = "18+ allowed" if u.may_see_adult else "no 18+"
        typer.echo(f"{u.id:>3}  {u.username:<24} {u.role:<7} {adult}{'' if u.password_hash else '  (no password)'}")


@auth_app.command("passwd")
def auth_passwd(username: str = typer.Argument(..., help="Whose password to set"),
                password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True,
                                             help="The new password (asked for when left out)")) -> None:
    """Set a user's password (also when it was forgotten). Signs that user out everywhere."""
    from .auth import AuthError

    a = _auth()
    user = a.find(username)
    if user is None:
        typer.echo(f"No user called {username!r}. See: manhuascraper auth users", err=True)
        raise typer.Exit(1)
    try:
        a.update_user(user.id, password=password)
    except AuthError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"New password set for {user.username}.")


@auth_app.command("show")
def auth_show() -> None:
    """Show the user name, where a login is asked, and the API key."""
    a = _auth()
    c = a.config
    typer.echo(f"admin:     {c.username or '(none yet: the web UI asks for one)'}")
    typer.echo(f"users:     {len(a.users)} (manhuascraper auth users)")
    typer.echo(f"login:     {'always' if c.required == 'enabled' else 'not on the home network'}")
    typer.echo(f"API key:   {c.api_key}")


@auth_app.command("new-api-key")
def auth_new_key() -> None:
    """Replace the API key. Scripts and calendar subscriptions need the new one."""
    typer.echo(_auth().regenerate_api_key())


if __name__ == "__main__":
    app()
