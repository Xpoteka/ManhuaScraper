"""The reader API, for ManhuaReader (web, Android and iOS apps).

Everything lives under ``/api/reader``:

* ``POST /login`` turns the ManhuaScraper user name and password into a
  device token, sent back as ``Authorization: Bearer <token>`` (or
  ``?token=`` on image URLs, which ``<img>`` tags cannot add headers to).
  The token is a signed session that lasts a year; a new password or "Log
  out everywhere" ends it. The API key works as a token too.
* The library, a series' downloaded chapters, and each chapter's pages,
  streamed straight out of its CBZ file.
* Reading progress per chapter, shared by every device.
* The user's own library (their "shelf"): the series they added, as opposed
  to the server library, which is every series ManhuaScraper has.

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
from .auth import DEVICE_SECONDS, Auth
from .db import Chapter, DownloadState, Event, ReadProgress, Series, ShelfEntry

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


def router(lib, guard: Auth, *, enforce: bool, hide_adult: Callable[[], bool]) -> APIRouter:
    """The reader endpoints, bound to one library."""
    api = APIRouter(prefix="/api/reader", tags=["reader"])

    def visible():
        return [Series.adult.is_not(True)] if hide_adult() else []

    def _user_id() -> int:
        """The reader's account id. One user for now: the owner (1)."""
        return 1

    def shelf_ids(session) -> set[int]:
        return set(session.scalars(select(ShelfEntry.series_id).where(ShelfEntry.user_id == _user_id())))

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
        q = select(ReadProgress)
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

    def brief(c: Chapter | None, progress: dict[int, ReadProgress]) -> dict | None:
        if c is None:
            return None
        return {"id": c.id, "number": c.number, "title": c.title, "label": chapter_label(c),
                "progress": progress_json(progress.get(c.id))}

    def series_card(s: Series, chapters: list[Chapter], progress: dict[int, ReadProgress], shelf: set[int]) -> dict:
        read = sum(1 for c in chapters if progress.get(c.id) and progress[c.id].completed)
        touched = [progress[c.id].updated_at for c in chapters if c.id in progress]
        return {
            "id": s.id, "title": s.title, "cover": f"/api/reader/series/{s.id}/cover",
            "type": s.series_type, "status": s.status.value, "year": s.year, "genres": s.genres or [],
            "adult": bool(s.adult), "chapters": len(chapters), "read": read, "unread": len(chapters) - read,
            "last_read_at": _iso(max(touched)) if touched else None,
            "latest_chapter": chapters[-1].number if chapters else None,
            "next": brief(next_up(chapters, progress), progress),
            "in_library": s.id in shelf,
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
        if not guard.verify(body.username, body.password):
            guard.failed(host)
            raise HTTPException(401, "Wrong user name or password")
        guard.succeeded(host)
        return {"token": guard.make_session(seconds=DEVICE_SECONDS), "username": guard.config.username,
                "expires_in": DEVICE_SECONDS, "version": __version__}

    @api.get("/me")
    def me(request: Request):
        """Checks a token. 401 when it no longer works."""
        return {"username": guard.config.username, "version": __version__, "via": request.state.auth_via,
                "show_adult": not hide_adult()}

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
            shelf = shelf_ids(session)
            q = select(Series).where(*visible()).order_by(func.lower(Series.title))
            if scope == "mine":
                return [series_card(s, by_series.get(s.id, []), progress, shelf) for s in session.scalars(q)
                        if s.id in shelf]
            return [series_card(s, by_series.get(s.id, []), progress, shelf) for s in session.scalars(q)
                    if all or s.id in by_series]

    @api.put("/shelf/{series_id}")
    def add_to_shelf(series_id: int):
        """Adds a series to the user's own library. Adding it twice is fine."""
        with lib.Session.begin() as session:
            series_or_404(session, series_id)
            entry = session.get(ShelfEntry, (_user_id(), series_id))
            if entry is None:
                entry = ShelfEntry(user_id=_user_id(), series_id=series_id, added_at=datetime.now(timezone.utc))
                session.add(entry)
            return {"series_id": series_id, "in_library": True, "added_at": _iso(entry.added_at)}

    @api.delete("/shelf/{series_id}")
    def remove_from_shelf(series_id: int):
        """Takes a series out of the user's own library (it stays on the server, with its progress)."""
        with lib.Session.begin() as session:
            series_or_404(session, series_id)
            entry = session.get(ShelfEntry, (_user_id(), series_id))
            if entry is not None:
                session.delete(entry)
            return {"series_id": series_id, "in_library": False, "added_at": None}

    @api.get("/continue")
    def continue_reading(limit: int = Query(20, ge=1, le=100)):
        """Series read most recently that still have something to read, newest first."""
        with lib.Session() as session:
            recent = session.execute(
                select(ReadProgress.series_id, func.max(ReadProgress.updated_at).label("at"))
                .join(Series, Series.id == ReadProgress.series_id).where(*visible())
                .group_by(ReadProgress.series_id).order_by(func.max(ReadProgress.updated_at).desc())).all()
            ids = [sid for sid, _ in recent]
            chapters: dict[int, list[Chapter]] = {}
            for c in downloaded(session, Chapter.series_id.in_(ids)):
                chapters.setdefault(c.series_id, []).append(c)
            progress = progress_map(session, ids)
            shelf = shelf_ids(session)
            out = []
            for sid in ids:
                card = series_card(session.get(Series, sid), chapters.get(sid, []), progress, shelf)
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
            progress = progress_map(session, {c.series_id for c in chapters.values()})
            shelf = shelf_ids(session)
            return [{**brief(chapters[cid], progress), "series_id": chapters[cid].series_id,
                     "series_title": chapters[cid].series.title,
                     "cover": f"/api/reader/series/{chapters[cid].series_id}/cover", "downloaded_at": _iso(at),
                     "in_library": chapters[cid].series_id in shelf}
                    for cid, at in rows if cid in chapters]

    @api.get("/series/{series_id}")
    def series(series_id: int):
        """A series and its downloaded chapters (oldest first), each with its reading progress."""
        with lib.Session() as session:
            s = series_or_404(session, series_id)
            chapters = list(downloaded(session, Chapter.series_id == series_id))
            progress = progress_map(session, [series_id])
            card = series_card(s, chapters, progress, shelf_ids(session))
            return {**card, "description": s.description, "authors": s.authors or [], "artists": s.artists or [],
                    "alt_titles": s.alt_titles or [], "url": s.url,
                    "total_chapters": session.scalar(select(func.count()).select_from(Chapter)
                                                     .where(Chapter.series_id == series_id)),
                    "chapter_list": [{"id": c.id, "number": c.number, "title": c.title, "label": chapter_label(c),
                                      "pages": c.page_count, "published_at": _iso(c.published_at),
                                      "progress": progress_json(progress.get(c.id))} for c in chapters]}

    @api.get("/series/{series_id}/cover")
    def cover(series_id: int):
        with lib.Session() as session:
            s = series_or_404(session, series_id)
            path = lib.cover_path(s)
            if path:
                return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
        raise HTTPException(404, "No cover yet")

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
            return {
                "id": c.id, "series_id": c.series_id, "series_title": c.series.title, "number": c.number,
                "title": c.title, "label": chapter_label(c), "version": version,
                "pages": [{"index": k, "width": w, "height": h,
                           "url": f"/api/reader/chapters/{c.id}/pages/{k}?v={version}"}
                          for k, (_, w, h) in enumerate(pages)],
                "prev": brief(siblings[i - 1], progress) if i > 0 else None,
                "next": brief(siblings[i + 1], progress) if i + 1 < len(siblings) else None,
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
            p = session.get(ReadProgress, chapter_id) or ReadProgress(chapter_id=chapter_id, series_id=c.series_id,
                                                                            completed=False)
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
            for c in session.scalars(select(Chapter).where(Chapter.id.in_(ids))):
                if c.series.adult and hide_adult():
                    continue
                p = session.get(ReadProgress, c.id)
                if body.read:
                    p = p or ReadProgress(chapter_id=c.id, series_id=c.series_id)
                    p.completed, p.pages = True, p.pages or c.page_count
                    p.page = max(0, (p.pages or 1) - 1)
                    p.updated_at = now
                    session.add(p)
                elif p is not None:
                    session.delete(p)
                changed += 1
            return {"changed": changed}

    return api
