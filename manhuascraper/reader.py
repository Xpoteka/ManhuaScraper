"""The reader API, for ManhuaReader (web, Android and iOS apps).

Everything lives under ``/api/reader``:

* ``POST /login`` turns the ManhuaScraper user name and password into a
  device token, sent back as ``Authorization: Bearer <token>`` (or
  ``?token=`` on image URLs, which ``<img>`` tags cannot add headers to).
  The token is a signed session that lasts a year; a new password or "Log
  out everywhere" ends it. The API key works as a token too.
* The library, a series' downloaded chapters, and each chapter's pages,
  streamed straight out of its CBZ file.
* Reading progress per chapter and per user (2.3.0), shared by that
  user's devices. Each user signs in with their own name and password;
  ``/me`` tells the app who that is, and lets them choose whether to see
  18+ series (when an admin allows it) and change their password.
* The user's own library (their "shelf", 2.4.0): the series they added, as
  opposed to the server library, which is every series ManhuaScraper has.
* Rich metadata (2.2.0): a sharp poster, a banner, characters and staff with
  pictures, ranked tags, related series, links, chapter names and volumes
  (see :mod:`manhuascraper.extras`). Pictures come from
  ``/series/{id}/art/{name}``, fetched once from AniList or MangaDex and then
  served from ManhuaScraper's own cache.

The reader's web app runs on its own address, so these paths answer CORS
requests from any origin. That is safe because a request from another web
site only gets in with a token or the API key: the browser's ManhuaScraper
cookie and the "no login on the home network" bypass are ignored for it
(see ``web.require_login``). 18+ series are hidden here whenever "Show 18+
content" is off, like everywhere else.
"""

from __future__ import annotations

import mimetypes
import re
import zipfile
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from PIL import Image
from pydantic import BaseModel
from sqlalchemy import func, select

from . import __version__
from . import auth as authmod
from .auth import DEVICE_SECONDS, Auth, AuthError
from .db import Chapter, DownloadState, Event, ReadProgress, Series, SeriesExtra, ShelfEntry
from .extras import anilist_url, art_version, mal_url, mangadex_url, number_key
from .matching import chapter_name

PREFIX = "/api/reader/"
OPEN_PATHS = {"/api/reader/server", "/api/reader/login"}

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp"}
#: Pages are cached by the browser and the apps: their URL changes when the chapter is downloaded again.
PAGE_CACHE = "private, max-age=2592000, immutable"


# ---------------------------------------------------------------------- requests and CORS


def request_token(request: Request) -> str | None:
    """The bearer token of a request: the Authorization header, or ``?token=`` on GET (images)."""
    header = request.headers.get("authorization", "")
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    if request.method in ("GET", "HEAD"):
        return request.query_params.get("token") or None
    return None


def is_cross_origin(request: Request) -> bool:
    """Sent by a page on another address (the reader's web app, or any other site)."""
    origin = request.headers.get("origin")
    if not origin:
        return request.headers.get("sec-fetch-site") == "cross-site"
    return origin.split("://", 1)[-1].rstrip("/").lower() != (request.headers.get("host") or "").lower()


def cors_headers(request: Request) -> dict[str, str]:
    if not request.headers.get("origin"):
        return {}
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, POST, PUT, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Api-Key",
        "Access-Control-Max-Age": "86400",
    }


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


# ---------------------------------------------------------------------- request bodies


class LoginIn(BaseModel):
    username: str = ""
    password: str = ""
    device: str | None = None  # "Pixel 8", "Safari on Mac" ... (logged only)


class MeIn(BaseModel):
    #: True/False: the user's own choice; None: follow ManhuaScraper's "Show 18+ content". Omit to keep.
    show_adult: bool | None = None
    reset_show_adult: bool = False
    username: str | None = None
    password: str | None = None
    current_password: str | None = None


class ProgressIn(BaseModel):
    page: int = 0
    pages: int | None = None
    completed: bool | None = None


class MarkIn(BaseModel):
    chapter_ids: list[int] = []
    #: Every downloaded chapter of this series up to ``up_to`` (a chapter number), or all of them.
    series_id: int | None = None
    up_to: float | None = None
    read: bool = True


# ---------------------------------------------------------------------- JSON


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def progress_json(p: ReadProgress | None) -> dict | None:
    if p is None:
        return None
    return {"page": p.page, "pages": p.pages, "completed": p.completed, "updated_at": _iso(p.updated_at)}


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
    return f"/api/reader/series/{series_id}/art/{name}?v={art_version(url)}" if url else None


def router(lib, guard: Auth, *, enforce: bool, hide_adult: Callable[[], bool]) -> APIRouter:
    """The reader endpoints, bound to one library."""
    api = APIRouter(prefix="/api/reader", tags=["reader"])

    def current():
        """The signed-in user (the owner with the API key or on the home network; None with logins off)."""
        return authmod.current_user.get()

    def user_id() -> int:
        """Whose reading progress this request reads and writes."""
        u = current()
        return u.id if u else guard.default_user_id()

    def me_json(request: Request) -> dict:
        u = current() or (guard.owner if not enforce else None)
        return {"id": u.id if u else None, "username": u.username if u else None,
                "role": u.role if u else authmod.ADMIN, "admin": u.is_admin if u else True,
                "version": __version__, "via": getattr(request.state, "auth_via", None),
                "show_adult": not hide_adult(),
                # may this user choose to see 18+ series, and what did they choose (None: ManhuaScraper's setting)
                "allow_adult": u.may_see_adult if u else True, "show_adult_choice": u.show_adult if u else None,
                "can_change_password": bool(u and u.password_hash and enforce)}

    def visible():
        return [Series.adult.is_not(True)] if hide_adult() else []

    def shelf_ids(session) -> set[int]:
        return set(session.scalars(select(ShelfEntry.series_id).where(ShelfEntry.user_id == user_id())))

    def series_or_404(session, series_id: int) -> Series:
        s = session.get(Series, series_id)
        if s is None or (s.adult and hide_adult()):
            raise HTTPException(404, "Series not found")
        return s

    def chapter_file(session, chapter_id: int) -> tuple[Chapter, Path]:
        c = session.get(Chapter, chapter_id)
        if c is None or (c.series.adult and hide_adult()):
            raise HTTPException(404, "Chapter not found")
        path = lib._library_file(c.file_path) if c.state == DownloadState.DOWNLOADED else None
        if path is None:
            raise HTTPException(404, "This chapter is not downloaded")
        return c, path

    def downloaded(session, *where):
        return session.scalars(select(Chapter).join(Series).where(
            Chapter.state == DownloadState.DOWNLOADED, Chapter.file_path.is_not(None), *visible(), *where)
            .order_by(Chapter.series_id, Chapter.number))

    def progress_map(session, series_ids=None) -> dict[int, ReadProgress]:
        q = select(ReadProgress).where(ReadProgress.user_id == user_id())
        if series_ids is not None:
            q = q.where(ReadProgress.series_id.in_(series_ids))
        return {p.chapter_id: p for p in session.scalars(q)}

    def next_up(chapters: list[Chapter], progress: dict[int, ReadProgress]) -> Chapter | None:
        """Where to continue: the chapter in progress after the last one read, else the first unread."""
        last_read = None
        for i, c in enumerate(chapters):
            p = progress.get(c.id)
            if p and (p.completed or p.page > 0):
                last_read = i
        if last_read is None:
            return chapters[0] if chapters else None
        p = progress[chapters[last_read].id]
        if not p.completed:
            return chapters[last_read]
        later = next((c for c in chapters[last_read + 1:] if not (progress.get(c.id) and progress[c.id].completed)),
                     None)
        return later

    def brief(c: Chapter | None, progress: dict[int, ReadProgress], names: dict | None = None) -> dict | None:
        if c is None:
            return None
        return {"id": c.id, "number": c.number, "title": chapter_title(c, names), "volume": chapter_volume(c, names),
                "label": chapter_label(c), "progress": progress_json(progress.get(c.id))}

    def posters(session, series_ids=None) -> dict[int, str]:
        q = select(SeriesExtra.series_id, SeriesExtra.poster_url).where(SeriesExtra.poster_url.is_not(None))
        if series_ids is not None:
            q = q.where(SeriesExtra.series_id.in_(list(series_ids)))
        return {sid: art_path(sid, "poster", url) for sid, url in session.execute(q)}

    def series_card(s: Series, chapters: list[Chapter], progress: dict[int, ReadProgress],
                    poster: str | None = None, names: dict | None = None, shelf: set[int] | None = None) -> dict:
        read = sum(1 for c in chapters if progress.get(c.id) and progress[c.id].completed)
        touched = [progress[c.id].updated_at for c in chapters if c.id in progress]
        return {
            "id": s.id, "title": s.title, "cover": f"/api/reader/series/{s.id}/cover", "poster": poster,
            "type": s.series_type, "status": s.status.value, "year": s.year, "genres": s.genres or [],
            "adult": bool(s.adult), "chapters": len(chapters), "read": read, "unread": len(chapters) - read,
            "last_read_at": _iso(max(touched)) if touched else None,
            "latest_chapter": chapters[-1].number if chapters else None,
            "next": brief(next_up(chapters, progress), progress, names),
            "in_library": s.id in (shelf or set()),
        }

    # ------------------------------------------------------------------ server and login

    @api.get("/server")
    def server(request: Request):
        """Open. Lets the app check an address before signing in."""
        return {"app": "ManhuaScraper", "version": __version__, "auth": enforce, "configured": guard.configured,
                "authenticated": not enforce or guard.check_token(request_token(request))}

    @api.post("/login")
    def login(body: LoginIn, request: Request):
        """Open. The ManhuaScraper login gives this device a token (a year; "Log out everywhere" ends it)."""
        if not enforce:
            return {"token": None, "username": None, "expires_in": None, "version": __version__}
        host = request.client.host if request.client else None
        if not guard.configured:
            raise HTTPException(409, "Create a login in ManhuaScraper first (open its web page once).")
        wait = guard.locked_out(host)
        if wait:
            raise HTTPException(429, f"Too many wrong passwords. Try again in {max(1, wait // 60)} minute(s).",
                                headers={"Retry-After": str(wait)})
        user = guard.verify(body.username, body.password)
        if user is None:
            guard.failed(host)
            raise HTTPException(401, "Wrong user name or password")
        guard.succeeded(host)
        return {"token": guard.make_session(seconds=DEVICE_SECONDS, user=user), "username": user.username,
                "user_id": user.id, "role": user.role, "expires_in": DEVICE_SECONDS, "version": __version__}

    @api.get("/me")
    def me(request: Request):
        """Who this token belongs to, and their 18+ choice. 401 when the token no longer works."""
        return me_json(request)

    @api.put("/me")
    def update_me(body: MeIn, request: Request):
        """The user's own settings: show 18+ series (if an admin allows it), user name and password.

        A new password signs out the user's other devices; the answer then carries a new token for this one."""
        u = current()
        if u is None:
            raise HTTPException(400, "Logins are off on this ManhuaScraper: there is no account to change")
        out: dict = {}
        try:
            if body.reset_show_adult or body.show_adult is not None:
                if body.show_adult and not u.may_see_adult:
                    raise HTTPException(403, "An admin has not allowed 18+ series for this account")
                u = guard.update_user(u.id, show_adult=None if body.reset_show_adult else body.show_adult)
            if body.username or body.password:
                if request.state.auth_via == "apikey":
                    raise HTTPException(400, "Sign in with a user name and password to change them")
                u = guard.change(body.current_password or "", body.username, body.password, user_id=u.id)
                out["token"] = guard.make_session(seconds=DEVICE_SECONDS, user=u)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        authmod.current_user.set(u)
        return {**me_json(request), **out}

    # ------------------------------------------------------------------ library

    @api.get("/library")
    def library(all: bool = False, scope: str = Query("server", pattern="^(server|mine)$")):
        """The server library: series with downloaded chapters (``all=true``: every series), A to Z.

        ``scope=mine``: the user's own library instead, every series they added, downloaded or not.
        """
        with lib.Session() as session:
            by_series: dict[int, list[Chapter]] = {}
            for c in downloaded(session):
                by_series.setdefault(c.series_id, []).append(c)
            progress = progress_map(session)
            art = posters(session)
            names = chapter_names(session, by_series)
            shelf = shelf_ids(session)
            q = select(Series).where(*visible()).order_by(func.lower(Series.title))
            if scope == "mine":
                return [series_card(s, by_series.get(s.id, []), progress, art.get(s.id), names.get(s.id), shelf)
                        for s in session.scalars(q) if s.id in shelf]
            return [series_card(s, by_series.get(s.id, []), progress, art.get(s.id), names.get(s.id), shelf)
                    for s in session.scalars(q) if all or s.id in by_series]

    @api.put("/shelf/{series_id}")
    def add_to_shelf(series_id: int):
        """Adds a series to the user's own library. Adding it twice is fine."""
        with lib.Session.begin() as session:
            series_or_404(session, series_id)
            entry = session.get(ShelfEntry, (user_id(), series_id))
            if entry is None:
                entry = ShelfEntry(user_id=user_id(), series_id=series_id, added_at=datetime.now(timezone.utc))
                session.add(entry)
            return {"series_id": series_id, "in_library": True, "added_at": _iso(entry.added_at)}

    @api.delete("/shelf/{series_id}")
    def remove_from_shelf(series_id: int):
        """Takes a series out of the user's own library (it stays on the server, with its progress)."""
        with lib.Session.begin() as session:
            series_or_404(session, series_id)
            entry = session.get(ShelfEntry, (user_id(), series_id))
            if entry is not None:
                session.delete(entry)
            return {"series_id": series_id, "in_library": False, "added_at": None}

    @api.get("/continue")
    def continue_reading(limit: int = Query(20, ge=1, le=100)):
        """Series read most recently that still have something to read, newest first."""
        with lib.Session() as session:
            recent = session.execute(
                select(ReadProgress.series_id, func.max(ReadProgress.updated_at).label("at"))
                .join(Series, Series.id == ReadProgress.series_id)
                .where(ReadProgress.user_id == user_id(), *visible())
                .group_by(ReadProgress.series_id).order_by(func.max(ReadProgress.updated_at).desc())).all()
            ids = [sid for sid, _ in recent]
            chapters: dict[int, list[Chapter]] = {}
            for c in downloaded(session, Chapter.series_id.in_(ids)):
                chapters.setdefault(c.series_id, []).append(c)
            progress = progress_map(session, ids)
            art = posters(session, ids)
            names = chapter_names(session, ids)
            shelf = shelf_ids(session)
            out = []
            for sid in ids:
                card = series_card(session.get(Series, sid), chapters.get(sid, []), progress, art.get(sid),
                                   names.get(sid), shelf)
                if card["next"]:
                    out.append(card)
                if len(out) >= limit:
                    break
            return out

    @api.get("/updates")
    def updates(limit: int = Query(50, ge=1, le=200), scope: str = Query("server", pattern="^(server|mine)$")):
        """Chapters downloaded most recently, newest first (still downloaded, newest copy only).

        ``scope=mine``: only chapters of series in the user's own library.
        """
        with lib.Session() as session:
            mine = [Chapter.series_id.in_(shelf_ids(session))] if scope == "mine" else []
            rows = session.execute(
                select(Event.chapter_id, func.max(Event.at)).join(Chapter, Chapter.id == Event.chapter_id)
                .join(Series, Series.id == Chapter.series_id)
                .where(Event.kind == "downloaded", Chapter.state == DownloadState.DOWNLOADED, *visible(), *mine)
                .group_by(Event.chapter_id).order_by(func.max(Event.at).desc()).limit(limit)).all()
            ids = [cid for cid, _ in rows]
            chapters = {c.id: c for c in session.scalars(select(Chapter).where(Chapter.id.in_(ids)))}
            sids = {c.series_id for c in chapters.values()}
            progress = progress_map(session, sids)
            art = posters(session, sids)
            names = chapter_names(session, sids)
            shelf = shelf_ids(session)
            return [{**brief(chapters[cid], progress, names.get(chapters[cid].series_id)),
                     "series_id": chapters[cid].series_id, "series_title": chapters[cid].series.title,
                     "cover": f"/api/reader/series/{chapters[cid].series_id}/cover",
                     "poster": art.get(chapters[cid].series_id), "downloaded_at": _iso(at),
                     "in_library": chapters[cid].series_id in shelf}
                    for cid, at in rows if cid in chapters]

    @api.get("/series/{series_id}")
    def series(series_id: int):
        """A series, everything known about it, and its downloaded chapters (oldest first) with reading progress."""
        with lib.Session() as session:
            s = series_or_404(session, series_id)
            chapters = list(downloaded(session, Chapter.series_id == series_id))
            progress = progress_map(session, [series_id])
            extra = session.get(SeriesExtra, series_id)
            names = (extra.chapter_names if extra else None) or {}
            card = series_card(s, chapters, progress, art_path(series_id, "poster", extra and extra.poster_url),
                               names, shelf_ids(session))
            if extra is None and lib.app_settings.extra_metadata:
                lib.extras.refresh_async(series_id)  # first visit: look it up now, not at the next check
            return {**card, "description": s.description, "authors": s.authors or [], "artists": s.artists or [],
                    "alt_titles": s.alt_titles or [], "url": s.url,
                    **details(session, s, extra),
                    "total_chapters": session.scalar(select(func.count()).select_from(Chapter)
                                                     .where(Chapter.series_id == series_id)),
                    "chapter_list": [{"id": c.id, "number": c.number, "title": chapter_title(c, names),
                                      "volume": chapter_volume(c, names), "label": chapter_label(c),
                                      "pages": c.page_count, "published_at": _iso(c.published_at),
                                      "progress": progress_json(progress.get(c.id))} for c in chapters]}

    def details(session, s: Series, extra: SeriesExtra | None) -> dict:
        """The rich part of a series page: artwork, tags, cast, related series and links."""
        hide = hide_adult()
        sid = s.id
        if extra and extra.tags:
            tags = [{k: t.get(k) for k in ("name", "rank", "category", "spoiler", "description")}
                    for t in extra.tags if not (hide and t.get("adult"))]
        else:
            tags = [{"name": t, "rank": None, "category": None, "spoiler": False, "description": None}
                    for t in s.tags or []]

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
                .where(SeriesExtra.anilist_id.in_(ids), *visible()))} if ids else {}
            for i, r in enumerate(extra.relations):
                if hide and r.get("adult"):
                    continue
                relations.append({"relation": r.get("relation"), "title": r.get("title"), "type": r.get("type"),
                                  "format": r.get("format"), "image": art_path(sid, f"relation-{i}", r.get("image")),
                                  "url": r.get("url"), "series_id": in_library.get(r.get("anilist_id"))})
        elif s.related:
            ids = [r["indexer_id"] for r in s.related if r.get("indexer_id")]
            in_library = {a: b for a, b in session.execute(select(Series.indexer_id, Series.id).where(
                Series.indexer == s.indexer, Series.indexer_id.in_(ids), *visible()))} if ids else {}
            relations = [{"relation": r.get("relation"), "title": r.get("title"), "type": None, "format": None,
                          "image": None, "url": r.get("url"), "series_id": in_library.get(r.get("indexer_id"))}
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

    # ------------------------------------------------------------------ chapters and pages

    @api.get("/chapters/{chapter_id}")
    def chapter(chapter_id: int):
        """A chapter's pages (with sizes, so the reader can lay them out before they load) and its neighbours."""
        with lib.Session() as session:
            c, path = chapter_file(session, chapter_id)
            version = file_version(path)
            try:
                pages = chapter_pages(path)
            except zipfile.BadZipFile as exc:
                raise HTTPException(500, "The chapter file is damaged. Download it again in ManhuaScraper.") from exc
            siblings = list(downloaded(session, Chapter.series_id == c.series_id))
            i = next(k for k, x in enumerate(siblings) if x.id == c.id)
            progress = progress_map(session, [c.series_id])
            names = chapter_names(session, [c.series_id]).get(c.series_id)
            return {
                "id": c.id, "series_id": c.series_id, "series_title": c.series.title, "number": c.number,
                "title": chapter_title(c, names), "volume": chapter_volume(c, names), "label": chapter_label(c),
                "version": version,
                "pages": [{"index": k, "width": w, "height": h,
                           "url": f"/api/reader/chapters/{c.id}/pages/{k}?v={version}"}
                          for k, (_, w, h) in enumerate(pages)],
                "prev": brief(siblings[i - 1], progress, names) if i > 0 else None,
                "next": brief(siblings[i + 1], progress, names) if i + 1 < len(siblings) else None,
                "progress": progress_json(progress.get(c.id)),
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

    # ------------------------------------------------------------------ progress

    @api.put("/progress/{chapter_id}")
    def save_progress(chapter_id: int, body: ProgressIn):
        """Where the reader is in a chapter. Reaching the last page marks it read."""
        with lib.Session.begin() as session:
            c = session.get(Chapter, chapter_id)
            if c is None or (c.series.adult and hide_adult()):
                raise HTTPException(404, "Chapter not found")
            pages = body.pages or c.page_count
            uid = user_id()
            p = session.get(ReadProgress, (uid, chapter_id)) or ReadProgress(
                user_id=uid, chapter_id=chapter_id, series_id=c.series_id, completed=False)
            p.page = max(0, body.page if pages is None else min(body.page, pages - 1))
            p.pages = pages
            if body.completed is not None:
                p.completed = body.completed
            elif pages and p.page >= pages - 1:
                p.completed = True
            p.updated_at = datetime.now(timezone.utc)
            session.add(p)
            return progress_json(p)

    @api.post("/progress")
    def mark(body: MarkIn):
        """Mark chapters read or unread: by id, or a series' downloaded chapters up to a number (or all)."""
        with lib.Session.begin() as session:
            ids = set(body.chapter_ids)
            if body.series_id is not None:
                series_or_404(session, body.series_id)
                q = select(Chapter.id).where(Chapter.series_id == body.series_id,
                                             Chapter.state == DownloadState.DOWNLOADED)
                if body.up_to is not None:
                    q = q.where(Chapter.number <= body.up_to)
                ids |= set(session.scalars(q))
            now = datetime.now(timezone.utc)
            changed = 0
            uid = user_id()
            for c in session.scalars(select(Chapter).where(Chapter.id.in_(ids))):
                if c.series.adult and hide_adult():
                    continue
                p = session.get(ReadProgress, (uid, c.id))
                if body.read:
                    p = p or ReadProgress(user_id=uid, chapter_id=c.id, series_id=c.series_id)
                    p.completed, p.pages = True, p.pages or c.page_count
                    p.page = max(0, (p.pages or 1) - 1)
                    p.updated_at = now
                    session.add(p)
                elif p is not None:
                    session.delete(p)
                changed += 1
            return {"changed": changed}

    return api
