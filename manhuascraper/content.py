"""The content API: what ManhuaReader reads, with ManhuaScraper's API key.

ManhuaScraper indexes and downloads; it is not ManhuaReader's backend.
ManhuaReader has its own server with its own accounts, reading progress and
"My library", and asks this read-only API for the library's content.

Everything lives under ``/api/content`` and needs the API key
(``X-Api-Key``), like the rest of the API (the web UI's login works too):

* the series with downloaded chapters, and each series with everything known
  about it: artwork, cast, tags, related series, links, chapter names and
  volumes (see :mod:`manhuascraper.extras`). Pictures come from
  ``/series/{id}/art/{name}``, fetched once from AniList or MangaDex and
  then served from ManhuaScraper's own cache,
* ``/ids``: every series' ids on AniList, MyAnimeList, MangaDex and
  MangaUpdates, and its other titles, so ManhuaReader can match its readers'
  own lists (their AniList or MyAnimeList) to the library,
* the chapters downloaded most recently,
* each chapter's pages, streamed straight out of its CBZ file, and the CBZ,
* ``/reader-export``: the accounts, reading progress and shelves that
  ManhuaScraper 2.1.0 to 2.4.x kept for ManhuaReader, for it to import once.

Nothing here writes, and nothing is hidden: 18+ series, tags and relations
are flagged ``adult`` and ManhuaReader decides per account what to show.
Paths in the answers (covers, art, pages) are paths of this API.
"""

from __future__ import annotations

import mimetypes
import re
import sqlite3
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from PIL import Image
from sqlalchemy import func, select

from . import __version__
from .auth import Auth
from .db import Chapter, DownloadState, Event, Series, SeriesExtra
from .extras import anilist_url, art_version, mal_url, mangadex_url, number_key
from .matching import chapter_name
from .migrations import LEGACY_TABLES

PREFIX = "/api/content"
#: Bumped when an answer changes in a way ManhuaReader must know about.
API_VERSION = 1

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp"}
#: Pages and art are cached: their URL changes when the chapter is downloaded again or the picture changes.
PAGE_CACHE = "private, max-age=2592000, immutable"


# ---------------------------------------------------------------------- CBZ files


def _natural_key(name: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def _is_page(name: str) -> bool:
    if name.endswith("/") or name.startswith("__MACOSX/") or Path(name).name.startswith("."):
        return False
    return Path(name).suffix.lower() in IMAGE_TYPES


@lru_cache(maxsize=512)
def _pages(path: str, mtime_ns: int, size: int) -> tuple[tuple[str, int | None, int | None], ...]:
    """(name, width, height) of every page in a CBZ, in reading order. Cached per file version."""
    out = []
    with zipfile.ZipFile(path) as zf:
        for name in sorted((n for n in zf.namelist() if _is_page(n)), key=_natural_key):
            try:
                with zf.open(name) as fh, Image.open(fh) as im:
                    w, h = im.size
            except Exception:  # unreadable header: the reader just doesn't know the size in advance
                w = h = None
            out.append((name, w, h))
    return tuple(out)


def chapter_pages(path: Path) -> tuple[tuple[str, int | None, int | None], ...]:
    st = path.stat()
    return _pages(str(path), st.st_mtime_ns, st.st_size)


def file_version(path: Path) -> str:
    st = path.stat()
    return f"{st.st_mtime_ns:x}{st.st_size:x}"


# ---------------------------------------------------------------------- JSON


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def chapter_label(c: Chapter) -> str:
    return f"Chapter {c.number:g}"


def chapter_names(session, series_ids) -> dict[int, dict]:
    """MangaDex chapter names and volumes of these series, by series id."""
    ids = list(series_ids)
    if not ids:
        return {}
    return {sid: names or {} for sid, names in session.execute(
        select(SeriesExtra.series_id, SeriesExtra.chapter_names).where(SeriesExtra.series_id.in_(ids)))}


def chapter_title(c: Chapter, names: dict | None) -> str | None:
    """The chapter's name: from its sites, else from MangaDex. Never just "Chapter 12"."""
    entry = (names or {}).get(number_key(c.number)) or {}
    return chapter_name(c.title, c.number) or entry.get("title")


def chapter_volume(c: Chapter, names: dict | None) -> str | None:
    return ((names or {}).get(number_key(c.number)) or {}).get("volume")


def art_path(series_id: int, name: str, url: str | None) -> str | None:
    return f"{PREFIX}/series/{series_id}/art/{name}?v={art_version(url)}" if url else None


def chapter_json(c: Chapter, names: dict | None) -> dict:
    return {"id": c.id, "number": c.number, "title": chapter_title(c, names), "volume": chapter_volume(c, names),
            "label": chapter_label(c), "pages": c.page_count, "published_at": _iso(c.published_at)}


# ---------------------------------------------------------------------- reader export (2.1.0 to 2.4.x)


def reader_export(db_path: Path, guard: Auth) -> dict:
    """What ManhuaScraper 2.1.0 to 2.4.x kept for ManhuaReader: accounts, reading progress, shelves.

    Accounts carry their password hash (PBKDF2-SHA256, ``pbkdf2_sha256$iterations$salt$hash``), so
    everyone signs in to ManhuaReader with the password they had. Before 2.3.0 there was one account,
    the login (user 1), which owns every row; it is only exported when there are rows. An install that
    never had reader state exports nothing.
    """
    users = [{k: u.get(k) for k in ("id", "username", "password_hash", "role", "allow_adult", "show_adult",
                                    "created_at")} for u in guard.former_users]
    progress: list[dict] = []
    shelf: list[dict] = []
    if db_path.exists():
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            name = LEGACY_TABLES["read_progress"]
            if name in tables:
                cols = {r[1] for r in con.execute(f'PRAGMA table_info("{name}")')}
                uid = "user_id" if "user_id" in cols else "1 AS user_id"
                progress = [{**dict(r), "completed": bool(r["completed"])} for r in con.execute(
                    f'SELECT {uid}, chapter_id, series_id, page, pages, completed, updated_at FROM "{name}" '
                    "ORDER BY user_id, chapter_id")]
            name = LEGACY_TABLES["reader_shelf"]
            if name in tables:
                shelf = [dict(r) for r in con.execute(
                    f'SELECT user_id, series_id, added_at FROM "{name}" ORDER BY user_id, series_id')]
        finally:
            con.close()
    if not users and (progress or shelf) and guard.owner is not None:
        # 2.1.0 and 2.2.0 had one account, the login: its progress comes with it
        o = guard.owner
        users = [{"id": o.id, "username": o.username, "password_hash": o.password_hash, "role": "admin",
                  "allow_adult": True, "show_adult": None, "created_at": o.created_at}]
    if not users and (progress or shelf) and guard.owner is not None:
        # 2.1.0 and 2.2.0 had one account, the login: its progress comes with it
        o = guard.owner
        users = [{"id": o.id, "username": o.username, "password_hash": o.password_hash, "role": "admin",
                  "allow_adult": True, "show_adult": None, "created_at": o.created_at}]
    return {"app": "ManhuaScraper", "version": __version__, "exported_at": _iso(datetime.now(timezone.utc)),
            "users": users, "progress": progress, "shelf": shelf}


# ---------------------------------------------------------------------- the API


def _int_id(value) -> int | None:
    """A site's numeric id, or None ("none" marks a series the user said has no entry)."""
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None



def router(lib, guard: Auth) -> APIRouter:
    """The content endpoints, bound to one library."""
    api = APIRouter(prefix=PREFIX, tags=["content"])

    def series_or_404(session, series_id: int) -> Series:
        s = session.get(Series, series_id)
        if s is None:
            raise HTTPException(404, "Series not found")
        return s

    def chapter_file(session, chapter_id: int) -> tuple[Chapter, Path]:
        c = session.get(Chapter, chapter_id)
        if c is None:
            raise HTTPException(404, "Chapter not found")
        path = lib._library_file(c.file_path) if c.state == DownloadState.DOWNLOADED else None
        if path is None:
            raise HTTPException(404, "This chapter is not downloaded")
        return c, path

    def downloaded(session, *where):
        return session.scalars(select(Chapter).join(Series).where(
            Chapter.state == DownloadState.DOWNLOADED, Chapter.file_path.is_not(None), *where)
            .order_by(Chapter.series_id, Chapter.number))

    def posters(session, series_ids=None) -> dict[int, str]:
        q = select(SeriesExtra.series_id, SeriesExtra.poster_url).where(SeriesExtra.poster_url.is_not(None))
        if series_ids is not None:
            q = q.where(SeriesExtra.series_id.in_(list(series_ids)))
        return {sid: art_path(sid, "poster", url) for sid, url in session.execute(q)}

    def series_card(s: Series, chapters: list[Chapter], poster: str | None, names: dict | None) -> dict:
        return {
            "id": s.id, "title": s.title, "cover": f"{PREFIX}/series/{s.id}/cover", "poster": poster,
            "type": s.series_type, "status": s.status.value, "year": s.year, "genres": s.genres or [],
            "adult": bool(s.adult), "latest_chapter": chapters[-1].number if chapters else None,
            "chapter_list": [chapter_json(c, names) for c in chapters],
        }

    @api.get("/server")
    def server():
        """Which ManhuaScraper this is (ManhuaReader checks the address and the API key with it)."""
        return {"app": "ManhuaScraper", "version": __version__, "api": API_VERSION,
                "extra_metadata": bool(lib.app_settings.extra_metadata)}

    @api.get("/series")
    def library(all: bool = False):
        """Series with downloaded chapters (``all=true``: every series), A to Z, each with its downloaded
        chapters, oldest first."""
        with lib.Session() as session:
            by_series: dict[int, list[Chapter]] = {}
            for c in downloaded(session):
                by_series.setdefault(c.series_id, []).append(c)
            art = posters(session)
            names = chapter_names(session, by_series)
            q = select(Series).order_by(func.lower(Series.title))
            return [series_card(s, by_series.get(s.id, []), art.get(s.id), names.get(s.id))
                    for s in session.scalars(q) if all or s.id in by_series]

    @api.get("/ids")
    def ids():
        """Every series with its ids on the list sites and its other titles: ManhuaReader matches its
        readers' AniList and MyAnimeList entries with them. An id is ``null`` when unknown."""
        with lib.Session() as session:
            extras = {e.series_id: e for e in session.scalars(select(SeriesExtra))}
            out = []
            for s in session.scalars(select(Series).order_by(Series.id)):
                e = extras.get(s.id)
                out.append({
                    "id": s.id, "title": s.title, "alt_titles": s.alt_titles or [], "adult": bool(s.adult),
                    "ids": {
                        "anilist": _int_id(e.anilist_id if e else None),
                        "mal": _int_id(e.mal_id if e else None),
                        "mangadex": (e.mangadex_id if e else None) or None,
                        "mangaupdates": _int_id(s.indexer_id) if s.indexer == "mangaupdates" else None,
                    },
                })
            return out

    @api.get("/updates")
    def updates(limit: int = Query(50, ge=1, le=500), series: str | None = Query(None, pattern=r"^[\d,]*$")):
        """Chapters downloaded most recently, newest first (still downloaded, newest copy only).

        ``series=1,2,3``: only chapters of these series."""
        only = [int(x) for x in (series or "").split(",") if x] if series is not None else None
        with lib.Session() as session:
            where = [Chapter.series_id.in_(only)] if only is not None else []
            rows = session.execute(
                select(Event.chapter_id, func.max(Event.at)).join(Chapter, Chapter.id == Event.chapter_id)
                .where(Event.kind == "downloaded", Chapter.state == DownloadState.DOWNLOADED, *where)
                .group_by(Event.chapter_id).order_by(func.max(Event.at).desc()).limit(limit)).all()
            ids = [cid for cid, _ in rows]
            chapters = {c.id: c for c in session.scalars(select(Chapter).where(Chapter.id.in_(ids)))}
            sids = {c.series_id for c in chapters.values()}
            art = posters(session, sids)
            names = chapter_names(session, sids)
            out = []
            for cid, at in rows:
                c = chapters.get(cid)
                if c is None:
                    continue
                out.append({**chapter_json(c, names.get(c.series_id)), "series_id": c.series_id,
                            "series_title": c.series.title, "adult": bool(c.series.adult),
                            "cover": f"{PREFIX}/series/{c.series_id}/cover", "poster": art.get(c.series_id),
                            "downloaded_at": _iso(at)})
            return out

    @api.get("/series/{series_id}")
    def series(series_id: int):
        """A series, everything known about it, and its downloaded chapters (oldest first)."""
        with lib.Session() as session:
            s = series_or_404(session, series_id)
            chapters = list(downloaded(session, Chapter.series_id == series_id))
            extra = session.get(SeriesExtra, series_id)
            names = (extra.chapter_names if extra else None) or {}
            card = series_card(s, chapters, art_path(series_id, "poster", extra and extra.poster_url), names)
            if extra is None and lib.app_settings.extra_metadata:
                lib.extras.refresh_async(series_id)  # first visit: look it up now, not at the next check
            return {**card, "description": s.description, "authors": s.authors or [], "artists": s.artists or [],
                    "alt_titles": s.alt_titles or [], "url": s.url,
                    **details(session, s, extra),
                    "total_chapters": session.scalar(select(func.count()).select_from(Chapter)
                                                     .where(Chapter.series_id == series_id))}

    def details(session, s: Series, extra: SeriesExtra | None) -> dict:
        """The rich part of a series page: artwork, tags, cast, related series and links."""
        sid = s.id
        if extra and extra.tags:
            tags = [{**{k: t.get(k) for k in ("name", "rank", "category", "spoiler", "description")},
                     "adult": bool(t.get("adult"))} for t in extra.tags]
        else:
            tags = [{"name": t, "rank": None, "category": None, "spoiler": False, "description": None,
                     "adult": False} for t in s.tags or []]

        def people(kind: str, items: list[dict]) -> list[dict]:
            return [{"name": p.get("name"), "native": p.get("native"), "role": p.get("role"),
                     "image": art_path(sid, f"{kind}-{i}", p.get("image")), "url": p.get("url")}
                    for i, p in enumerate(items)]

        staff = people("staff", extra.staff) if extra and extra.staff else (
            [{"name": n, "native": None, "role": "Story", "image": None, "url": None} for n in s.authors or []]
            + [{"name": n, "native": None, "role": "Art", "image": None, "url": None} for n in s.artists or []])

        # Related series, pointing at the library when they are in it.
        relations: list[dict] = []
        if extra and extra.relations:
            ids = [r["anilist_id"] for r in extra.relations if r.get("anilist_id")]
            in_library = {a: b for a, b in session.execute(
                select(SeriesExtra.anilist_id, SeriesExtra.series_id).join(Series, Series.id == SeriesExtra.series_id)
                .where(SeriesExtra.anilist_id.in_(ids)))} if ids else {}
            for i, r in enumerate(extra.relations):
                relations.append({"relation": r.get("relation"), "title": r.get("title"), "type": r.get("type"),
                                  "format": r.get("format"), "image": art_path(sid, f"relation-{i}", r.get("image")),
                                  "url": r.get("url"), "series_id": in_library.get(r.get("anilist_id")),
                                  "adult": bool(r.get("adult"))})
        elif s.related:
            ids = [r["indexer_id"] for r in s.related if r.get("indexer_id")]
            in_library = {a: b for a, b in session.execute(select(Series.indexer_id, Series.id).where(
                Series.indexer == s.indexer, Series.indexer_id.in_(ids)))} if ids else {}
            relations = [{"relation": r.get("relation"), "title": r.get("title"), "type": None, "format": None,
                          "image": None, "url": r.get("url"), "series_id": in_library.get(r.get("indexer_id")),
                          "adult": False}
                         for r in s.related]

        links = [{"site": name, "url": url, "type": "info"} for name, url in (
            ("AniList", anilist_url(extra.anilist_id) if extra else None),
            ("MyAnimeList", mal_url(extra.mal_id) if extra else None),
            ("MangaDex", mangadex_url(extra.mangadex_id) if extra else None),
            ("MangaUpdates", s.url if s.indexer == "mangaupdates" else None),
        ) if url]
        links += [{"site": x.get("site"), "url": x.get("url"), "type": x.get("type")}
                  for x in (extra.links if extra else None) or []]
        return {
            "banner": art_path(sid, "banner", extra and extra.banner_url),
            "color": extra.color if extra else None,
            "score": extra.score if extra else None,
            "rating": s.rating,
            "popularity": extra.popularity if extra else None,
            "favourites": extra.favourites if extra else None,
            "start_date": extra.start_date if extra else None,
            "end_date": extra.end_date if extra else None,
            "volumes": extra.volumes if extra else None,
            "publishers": s.publishers or [],
            "tags": tags,
            "characters": people("character", extra.characters) if extra and extra.characters else [],
            "staff": staff,
            "relations": relations,
            "links": links,
            "metadata": "off" if not lib.app_settings.extra_metadata else (
                "pending" if extra is None or extra.checked_at is None else "ready"),
        }

    @api.get("/series/{series_id}/cover")
    def cover(series_id: int):
        with lib.Session() as session:
            s = series_or_404(session, series_id)
            path = lib.cover_path(s)
            if path:
                return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
        raise HTTPException(404, "No cover yet")

    @api.get("/series/{series_id}/art/{name}")
    def art(series_id: int, name: str):
        """A picture of a series: banner, poster, character-N, staff-N or relation-N (fetched once, then cached)."""
        if not re.fullmatch(r"banner|poster|(?:character|staff|relation)-\d{1,3}", name):
            raise HTTPException(404, "No such picture")
        with lib.Session() as session:
            series_or_404(session, series_id)
        try:
            path = lib.extras.image(series_id, name)
        except Exception as exc:
            raise HTTPException(502, f"Could not fetch the picture: {exc}") from exc
        if path is None:
            raise HTTPException(404, "No such picture")
        return FileResponse(path, headers={"Cache-Control": PAGE_CACHE})

    @api.get("/chapters/{chapter_id}")
    def chapter(chapter_id: int):
        """A chapter's pages (with sizes, so a reader can lay them out before they load) and its neighbours."""
        with lib.Session() as session:
            c, path = chapter_file(session, chapter_id)
            version = file_version(path)
            try:
                pages = chapter_pages(path)
            except zipfile.BadZipFile as exc:
                raise HTTPException(500, "The chapter file is damaged. Download it again in ManhuaScraper.") from exc
            siblings = list(downloaded(session, Chapter.series_id == c.series_id))
            i = next(k for k, x in enumerate(siblings) if x.id == c.id)
            names = chapter_names(session, [c.series_id]).get(c.series_id)
            return {
                **chapter_json(c, names), "series_id": c.series_id, "series_title": c.series.title,
                "adult": bool(c.series.adult), "version": version, "pages": len(pages),
                "page_list": [{"index": k, "width": w, "height": h,
                               "url": f"{PREFIX}/chapters/{c.id}/pages/{k}?v={version}"}
                              for k, (_, w, h) in enumerate(pages)],
                "prev": chapter_json(siblings[i - 1], names) if i > 0 else None,
                "next": chapter_json(siblings[i + 1], names) if i + 1 < len(siblings) else None,
            }

    @api.get("/chapters/{chapter_id}/pages/{index}")
    def page(chapter_id: int, index: int, request: Request):
        with lib.Session() as session:
            _c, path = chapter_file(session, chapter_id)
        pages = chapter_pages(path)
        if not 0 <= index < len(pages):
            raise HTTPException(404, "No such page")
        etag = f'"{file_version(path)}-{index}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": PAGE_CACHE})
        name = pages[index][0]
        with zipfile.ZipFile(path) as zf:
            data = zf.read(name)
        media = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return Response(data, media_type=media, headers={"ETag": etag, "Cache-Control": PAGE_CACHE})

    @api.get("/chapters/{chapter_id}/file")
    def chapter_cbz(chapter_id: int):
        """The CBZ file itself."""
        with lib.Session() as session:
            _c, path = chapter_file(session, chapter_id)
        return FileResponse(path, media_type="application/vnd.comicbook+zip", filename=path.name)

    @api.get("/reader-export")
    def export():
        """Accounts, reading progress and shelves of ManhuaScraper 2.1.0 to 2.4.x, for ManhuaReader to import."""
        return reader_export(lib.settings.db_path, guard)

    return api
