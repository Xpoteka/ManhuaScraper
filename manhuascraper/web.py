"""HTTP API and the web UI."""

from __future__ import annotations

import logging
import urllib.parse
from datetime import date, datetime, time, timedelta, timezone
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import exists, func, select
from sqlalchemy.orm import selectinload
from starlette.middleware.gzip import GZipMiddleware

from . import __version__, auth as authmod, filters, forecast, indexers, latest, lists, extras, sources, stats, thumbs, webhook
from .auth import Auth, AuthError
from .config import root_of
from .db import Chapter, ChapterRelease, CustomFilter, DownloadState, Event, ImportItemState, ImportList, ImportListItem, IndexState, LatestState, Series, SeriesExtra, SeriesSource, queue_order
from .importlists import KINDS, MIN_INTERVAL_HOURS
from .librarylist import LibraryList, Payload, series_item
from .service import LIMIT_RANGES, Conflict, Library, MonitorMode

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def link_json(lk: SeriesSource) -> dict:
    return {
        "source": lk.source,
        "series_id": lk.source_series_id,
        "title": lk.title,
        "url": lk.url,
        "manual": lk.manual,
        "score": lk.score,
        "last_searched_at": lk.last_searched_at,
        "last_checked_at": lk.last_checked_at,
        "error": lk.error,
        "trusted": bool(lk.trusted),
        "warning": lk.warning,
    }


def _index_html() -> str:
    """index.html with the version stamped on its scripts and styles, so each release loads fresh ones."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for asset in ("/app.js", "/app.css"):
        html = html.replace(f'"{asset}"', f'"{asset}?v={__version__}"')
    return html


def _image_link(indexer_key: str | None, url: str | None) -> str | None:
    """The URL a browser should load an indexer image from (through the app when the host blocks hotlinks)."""
    cls = indexers.available().get(indexer_key) if indexer_key else None
    if url and cls and urllib.parse.urlparse(url).hostname in cls.proxied_image_hosts:
        return "/api/indexer/image?" + urllib.parse.urlencode({"indexer": indexer_key, "url": url})
    return url


def _proxied_cover(url: str | None) -> str | None:
    """A site cover served from an indexer's image host that blocks hotlinks (MangaDex)."""
    host = urllib.parse.urlparse(url).hostname if url else None
    for key, cls in indexers.available().items():
        if host and host in cls.proxied_image_hosts:
            return _image_link(key, url)
    return url


def series_json(s: Series, stats: dict | None = None, links: bool = True) -> dict:
    return {**series_item(s, [lk.source for lk in s.links if lk.source_series_id]),
            **({"links": [link_json(lk) for lk in s.links]} if links else {}),
            **(stats or {})}


def extras_json(e: SeriesExtra | None) -> dict | None:
    """Which AniList and MangaDex entries a series' artwork, cast and chapter names come from."""
    if e is None:
        return None
    return {
        "anilist_id": e.anilist_id, "anilist_url": extras.anilist_url(e.anilist_id),
        "mangadex_id": e.mangadex_id, "mangadex_url": extras.mangadex_url(e.mangadex_id),
        "mal_id": e.mal_id, "manual": bool(e.manual), "checked_at": e.checked_at, "error": e.error,
        "characters": len(e.characters or []), "tags": len(e.tags or []), "chapter_names": len(e.chapter_names or {}),
        "banner": bool(e.banner_url), "poster": bool(e.poster_url),
    }


def chapter_json(c: Chapter, releases: bool = False) -> dict:
    usable = [r for r in c.releases if not r.blocked] if releases else []
    out = {
        "id": c.id,
        "number": c.number,
        "title": c.title,
        "published_at": c.published_at,
        "locked": c.locked,
        "ignored": c.ignored,
        "state": c.state.value,
        "file_path": c.file_path,
        "page_count": c.page_count,
        "error": c.error,
        "downloaded_from": c.downloaded_from,
        "pinned_source": c.pinned_source,
    }
    if releases:
        out["releases"] = [{"source": r.source, "url": r.url, "locked": r.locked, "manual": r.manual,
                            "number": r.number, "free_at": r.free_at} for r in usable]
        out["blocked"] = [r.source for r in c.releases if r.blocked]
    return out


CALENDAR_MAX_DAYS = 120


def _parse_when(value: str | None, name: str) -> datetime | None:
    if not value:
        return None
    try:
        if len(value) == 10:
            return datetime.combine(date.fromisoformat(value), time(), timezone.utc)
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"{name} is not a date: {value}") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _ical_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ical_fold(line: str) -> str:
    """Lines longer than 75 bytes continue on the next line after a space (RFC 5545)."""
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode()) > (75 if not out else 74):
            out.append(cur)
            cur = ""
        cur += ch
    out.append(cur)
    return "\r\n ".join(out)


def _chapters_label(numbers: list[float]) -> str:
    def n(x: float) -> str:
        return f"{x:g}"
    if not numbers:
        return ""
    return f"Ch. {n(numbers[0])}" if len(numbers) == 1 else f"Ch. {n(numbers[0])}-{n(numbers[-1])}"


def ical(entries: list[dict]) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ManhuaScraper//Release calendar//EN",
             "CALSCALE:GREGORIAN", "X-WR-CALNAME:ManhuaScraper"]
    for e in entries:
        at = datetime.fromisoformat(e["at"]).astimezone(timezone.utc)
        label = _chapters_label(e["numbers"])
        if e["kind"] == "known":
            summary = f"{e['title']} {label}"
            desc = f"Out now as early access; free{' on ' + e['source'] if e.get('source') else ''} at this time."
            when = [f"DTSTART:{at.strftime('%Y%m%dT%H%M%SZ')}",
                    f"DTEND:{(at + timedelta(minutes=30)).strftime('%Y%m%dT%H%M%SZ')}"]
        else:
            summary = f"{e['title']} {label} (estimate)"
            desc = (f"Estimated from past releases, {e['confidence']} confidence."
                    + (" Late: it was expected earlier." if e["kind"] == "late" else ""))
            day = at.date()
            when = [f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                    f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}", "TRANSP:TRANSPARENT"]
        first = e["numbers"][0] if e["numbers"] else 0
        lines += ["BEGIN:VEVENT", f"UID:{e['series_id']}-{first:g}-{e['kind']}@manhuascraper", f"DTSTAMP:{stamp}",
                  *when, f"SUMMARY:{_ical_text(summary)}", f"DESCRIPTION:{_ical_text(desc)}", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ical_fold(x) for x in lines) + "\r\n"


class AddSeries(BaseModel):
    indexer_id: str | None = None
    indexer: str | None = None  # default: the main indexer
    source: str | None = None
    series_id: str | None = None
    monitor: str = MonitorMode.ALL
    #: The root folder it goes to (4.8.0): 0 the library, else a root folder's id. Default: Settings' default.
    root_folder: int | None = None


class RootFolderIn(BaseModel):
    path: str


class RootFolderPick(BaseModel):
    root_folder: int


class CustomFilterBody(BaseModel):
    label: str
    filters: list
    type: str = "series"


class RefreshSeries(BaseModel):
    series_ids: list[int] | None = None


class PatchSeries(BaseModel):
    monitored: bool | None = None
    preferred_source: str | None = None  # "" = use the global order
    adult: bool | None = None  # mark as 18+ (or not) by hand


class LinkIndexer(BaseModel):
    indexer_id: str | None = None
    indexer: str | None = None  # default: the main indexer
    url: str | None = None


class LinkSource(BaseModel):
    series_id: str | None = None
    url: str | None = None


class TrustSource(BaseModel):
    trusted: bool = True


class ChapterCheckBody(BaseModel):
    series_ids: list[int] | None = None
    dry_run: bool = True
    delete_files: bool = False


class MergeBody(BaseModel):
    into: int


class QueueChapters(BaseModel):
    ids: list[int]
    queue: bool = True


class IgnoreChapters(BaseModel):
    ids: list[int]
    ignored: bool = True


class DeleteFiles(BaseModel):
    ids: list[int]
    ignore: bool = False


class SetRelease(BaseModel):
    chapter_id: str | None = None
    url: str | None = None
    redownload: bool = True


class BlockRelease(BaseModel):
    blocked: bool = True


class PinSource(BaseModel):
    source: str | None = None


class SettingsIn(BaseModel):
    check_interval_minutes: int | None = None
    retry_failed: bool | None = None
    max_retries: int | None = None
    source_order: list[str] | None = None
    metadata_refresh_hours: int | None = None
    disabled_sources: list[str] | None = None
    fallback_indexers: list[str] | None = None
    #: Per site: {"chapters": int, "pages": int, "images_per_second": float}
    download_limits: dict[str, dict[str, float]] | None = None
    import_lists_interval_hours: int | None = None
    show_adult: bool | None = None
    adult_button: bool | None = None
    extra_metadata: bool | None = None
    write_sidecars: bool | None = None
    webhook_url: str | None = None
    webhook_secret: str | None = None
    #: API keys by indexer, e.g. ``{"pornhwadb": "pwdb_..."}``. An empty value forgets the key.
    indexer_api_keys: dict[str, str] | None = None
    latest_enabled: bool | None = None
    latest_interval_minutes: int | None = None
    latest_skip_sources: list[str] | None = None
    latest_include_adult: bool | None = None
    latest_kinds: list[str] | None = None
    latest_bulk_limit: int | None = None
    latest_backfill: bool | None = None
    latest_into_library: bool | None = None
    latest_min_free_gb: int | None = None
    use_free_sites: bool | None = None
    one_site_per_series: bool | None = None


class LatestRun(BaseModel):
    #: Read only these sites' feeds; empty: every followed site.
    sites: list[str] | None = None


class IndexerKeyTest(BaseModel):
    indexer: str
    key: str = ""  # empty: try the saved key


class WebhookTest(BaseModel):
    url: str
    secret: str = ""


class ExtrasIn(BaseModel):
    """AniList and MangaDex entries of a series: an id or a link each; empty = none."""

    anilist: str | None = None
    mangadex: str | None = None


class LoginIn(BaseModel):
    username: str = ""
    password: str = ""
    remember: bool = False


class SetupIn(BaseModel):
    username: str = ""
    password: str = ""
    required: str | None = None


class AuthSettingsIn(BaseModel):
    required: str | None = None
    username: str | None = None
    password: str | None = None
    current_password: str | None = None


#: Reachable without logging in: the login page and what it needs, and the Docker health check.
OPEN_PATHS = {"/login", "/favicon.svg", "/app.css", "/api/health", "/api/auth/status", "/api/auth/login",
              "/api/auth/setup", "/api/auth/logout"}


def _client_host(request: Request) -> str | None:
    return request.client.host if request.client else None


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


class ImportListIn(BaseModel):
    provider: str
    settings: dict[str, str] = {}
    name: str | None = None
    statuses: list[str] | None = None
    monitor: str = MonitorMode.ALL
    kinds: list[str] = []
    enabled: bool = True


class ImportListPatch(BaseModel):
    name: str | None = None
    settings: dict[str, str] | None = None
    statuses: list[str] | None = None
    monitor: str | None = None
    kinds: list[str] | None = None
    enabled: bool | None = None


class ImportListTest(BaseModel):
    provider: str
    settings: dict[str, str] = {}


class ImportItemMatch(BaseModel):
    indexer_id: str | None = None
    indexer: str | None = None  # default: the main indexer
    url: str | None = None


class ImportItemIgnore(BaseModel):
    ignored: bool = True


def provider_json(cls) -> dict:
    return {"key": cls.key, "name": cls.name, "url": cls.base_url, "description": cls.description,
            "has_statuses": cls.has_statuses,
            "fields": [{"name": f.name, "label": f.label, "help": f.help, "placeholder": f.placeholder,
                        "required": f.required} for f in cls.fields]}


def import_list_json(il: ImportList, counts: dict[str, int] | None = None) -> dict:
    cls = lists.available().get(il.provider)
    return {"id": il.id, "name": il.name, "provider": il.provider, "provider_name": cls.name if cls else il.provider,
            "settings": il.settings or {}, "enabled": il.enabled, "statuses": il.statuses or [],
            "monitor": il.monitor, "kinds": il.kinds or [], "created_at": il.created_at,
            "last_sync_at": il.last_sync_at, "last_error": il.last_error, "counts": counts or {}}


def import_item_json(it: ImportListItem, series_title: str | None = None) -> dict:
    state = it.state.value
    if it.state == ImportItemState.ADDED and it.series_id is None:
        state = "removed"  # added once, then deleted from the library: not added again
    cover = it.cover_url
    if cover and urllib.parse.urlparse(cover).hostname in getattr(indexers.available().get("mangadex"),
                                                                  "proxied_image_hosts", ()):
        cover = _image_link("mangadex", cover)
    return {"id": it.id, "list_id": it.list_id, "external_id": it.external_id, "title": it.title,
            "alt_titles": it.alt_titles or [], "status": it.status, "kind": it.kind, "url": it.url,
            "cover_url": cover, "state": state, "series_id": it.series_id, "series_title": series_title,
            "note": it.note, "first_seen_at": it.first_seen_at, "checked_at": it.checked_at}


def _etag_matches(header: str | None, etag: str) -> bool:
    """Does an ``If-None-Match`` header name this ETag? (Weak comparison: ``W/`` does not matter.)"""
    if not header:
        return False
    bare = etag.removeprefix("W/")
    return any(t.strip() in ("*", bare) or t.strip().removeprefix("W/") == bare for t in header.split(","))


def send_json(request: Request, payload: Payload) -> Response:
    """Send JSON that was written ahead of time: nothing at all when the browser already has this very answer
    (``304``), and the gzipped copy when it takes one."""
    headers = {"ETag": payload.etag, "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    if _etag_matches(request.headers.get("if-none-match"), payload.etag):
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", "").lower():
        return Response(payload.gzipped, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(payload.body, media_type="application/json", headers=headers)


def create_app(library: Library | None = None, start_background: bool = True, auth: bool | None = None) -> FastAPI:
    """The web app. ``auth`` False turns logins off (tests; MANHUASCRAPER_AUTH=external does the same)."""
    lib = library or Library()
    guard = Auth(lib.settings.data_dir / "auth.json")
    enforce = (lib.settings.auth_method != "external") if auth is None else auth
    listing = LibraryList(lib)
    thumb_dir = lib.settings.data_dir / "cache" / "covers"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with lib._registry_lock:
            lib._idle_hooks.append(listing.evict_idle)
        if start_background:
            lib.start()
        yield
        with lib._registry_lock:
            if listing.evict_idle in lib._idle_hooks:
                lib._idle_hooks.remove(listing.evict_idle)
        if start_background:
            lib.stop()
        listing.close()
        stats.close(lib)

    app = FastAPI(title="ManhuaScraper", version=__version__, lifespan=lifespan)
    app.state.library = lib
    app.state.auth = guard
    app.state.listing = listing
    # Text answers travel compressed: the app's own script is a quarter of its size that way. Images are
    # left alone (they are compressed already), and so is JSON that was gzipped ahead of time.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)

    # ---------------------------------------------------------------- authentication

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        key = request.headers.get("x-api-key") or request.query_params.get("apikey")
        if not enforce or path in OPEN_PATHS:
            via = "open"
        elif guard.check_api_key(key):
            via = "apikey"
        elif guard.check_session(request.cookies.get(authmod.COOKIE)):
            via = "session"
        elif path.startswith("/api/") or request.method not in ("GET", "HEAD"):
            return JSONResponse({"detail": "Log in first, or send the API key (X-Api-Key header or ?apikey=)",
                                 "setup_required": not guard.configured}, status_code=401)
        else:
            return RedirectResponse("/login", status_code=303)
        request.state.auth_via = via
        return await call_next(request)

    def _set_cookie(request: Request, response: Response, remember: bool) -> None:
        response.set_cookie(authmod.COOKIE, guard.make_session(remember), httponly=True, samesite="lax",
                            secure=_is_https(request), path="/",
                            max_age=authmod.REMEMBER_SECONDS if remember else None)

    def _logged_in(request: Request) -> bool:
        return not enforce or guard.check_session(request.cookies.get(authmod.COOKIE))

    @app.get("/api/health", include_in_schema=False)
    def health():
        return {"ok": True}

    @app.get("/api/auth/status")
    def auth_status(request: Request):
        """Open to everyone: whether a login exists yet, and whether this browser is logged in."""
        logged_in = _logged_in(request)
        owner = guard.owner
        return {"enabled": enforce, "configured": guard.configured, "authenticated": logged_in,
                "username": owner.username if owner and logged_in and enforce else None}

    @app.post("/api/auth/setup")
    def auth_setup(body: SetupIn, request: Request, response: Response):
        """Create the login. Only works while there is none (first start, update from 0.x, or after a reset)."""
        if guard.configured:
            raise HTTPException(409, "A login already exists. Log in instead.")
        try:
            user = guard.setup(body.username, body.password, body.required)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        log.info("Login created for %s from %s", user.username, _client_host(request))
        _set_cookie(request, response, remember=True)
        return {"ok": True, "username": user.username}

    @app.post("/api/auth/login")
    def auth_login(body: LoginIn, request: Request, response: Response):
        host = _client_host(request)
        if not guard.configured:
            raise HTTPException(409, {"message": "Create a login first", "setup_required": True})
        wait = guard.locked_out(host)
        if wait:
            raise HTTPException(429, f"Too many wrong passwords. Try again in {max(1, wait // 60)} minute(s).",
                                headers={"Retry-After": str(wait)})
        user = guard.verify(body.username, body.password)
        if user is None:
            guard.failed(host)
            log.warning("Failed login for %r from %s", body.username[:64], host)
            raise HTTPException(401, "Wrong user name or password")
        guard.succeeded(host)
        _set_cookie(request, response, body.remember)
        return {"ok": True, "username": user.username}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response):
        response.delete_cookie(authmod.COOKIE, path="/")
        return {"ok": True}

    def _auth_settings(request: Request) -> dict:
        owner = guard.owner
        return {"enabled": enforce, "username": owner.username if owner else None,
                "required": guard.config.required, "api_key": guard.config.api_key,
                "min_password": authmod.MIN_PASSWORD}

    @app.get("/api/auth/settings")
    def get_auth_settings(request: Request):
        return _auth_settings(request)

    @app.put("/api/auth/settings")
    def put_auth_settings(body: AuthSettingsIn, request: Request, response: Response):
        try:
            if body.username or body.password:
                guard.change(body.current_password or "", body.username, body.password)
                _set_cookie(request, response, remember=True)  # the old cookie no longer matches
            if body.required is not None:
                guard.set_required(body.required)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        return _auth_settings(request)

    @app.post("/api/auth/apikey")
    def regenerate_api_key(request: Request):
        """A new API key. ManhuaReader, scripts and calendar subscriptions need the new one afterwards."""
        guard.regenerate_api_key()
        return _auth_settings(request)

    @app.post("/api/auth/logout-everywhere")
    def logout_everywhere(request: Request, response: Response):
        """End every session, on every device, except this one."""
        if guard.owner is None:
            return {"ok": True}
        guard.log_out_everywhere()
        _set_cookie(request, response, remember=True)
        return {"ok": True}

    # ---------------------------------------------------------------- 18+ content

    def _hide_adult() -> bool:
        return not lib.app_settings.show_adult

    def _hidden_ids(session) -> set[int]:
        """Library ids of the 18+ series, while 18+ content is hidden (else nothing)."""
        if not _hide_adult():
            return set()
        return set(session.scalars(select(Series.id).where(Series.adult.is_(True))))

    def _visible() -> list:
        """Query conditions that leave out 18+ series while they are hidden."""
        return [Series.adult.is_not(True)] if _hide_adult() else []

    def _visible_sources() -> dict:
        return {k: c for k, c in sources.available().items() if not (c.adult and _hide_adult())}

    def _hidden_404(s: Series) -> None:
        if s.adult and _hide_adult():
            raise HTTPException(404, "This series is 18+. Turn on “Show 18+ content” to see it.")

    def _series_or_404(session, series_id: int) -> Series:
        s = session.get(Series, series_id)
        if s is None:
            raise HTTPException(404, "Series not found")
        return s

    def _run(fn, *args, **kw):
        """Call a library method and turn its errors into HTTP answers."""
        try:
            return fn(*args, **kw)
        except Conflict as exc:
            raise HTTPException(409, {"message": str(exc), "series_id": exc.series_id, "title": exc.title}) from exc
        except KeyError as exc:
            raise HTTPException(404, f"Not found: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            log.warning("%s failed: %s", getattr(fn, "__name__", fn), exc)
            raise HTTPException(502, str(exc)) from exc

    # ---------------------------------------------------------------- sources and indexer

    @app.get("/api/sources")
    def list_sources():
        """Installed sites, enabled ones first in priority order. 18+ sites are left out while hidden."""
        order = lib.source_order()
        rank = {k: i for i, k in enumerate(order)}
        return [{"key": k, "name": c.name, "url": c.base_url, "lang": c.lang, "enabled": k in rank, "adult": c.adult}
                for k, c in sorted(_visible_sources().items(), key=lambda kv: (rank.get(kv[0], 99), kv[0]))]

    def _check_indexer(key: str | None) -> str | None:
        if key and key not in indexers.available():
            raise HTTPException(400, f"Unknown indexer: {key}")
        return key

    def _visible_indexer(cls) -> bool:
        """18+ only indexers are hidden with everything else 18+."""
        return not (cls.adult_only and _hide_adult())

    def _key_hint(key: str) -> str | None:
        """The end of a saved API key, enough to tell which one it is. The key itself never leaves the server."""
        value = lib.indexer_api_key(key)
        return f"…{value[-4:]}" if len(value) >= 12 else ("…" if value else None)

    @app.get("/api/indexer")
    def indexer_info():
        """The main indexer, every indexer used (main one first) in ``all``, and the ones to turn on in ``optional``."""
        avail = indexers.available()
        cls = avail[lib.indexer_key]
        used = [k for k in lib.indexer_keys() if _visible_indexer(avail[k])]
        fallbacks = lib.app_settings.fallback_indexers
        return {"key": cls.key, "name": cls.name, "url": cls.base_url,
                "all": [{"key": k, "name": avail[k].name, "url": avail[k].base_url} for k in used],
                "optional": [{"key": k, "name": c.name, "url": c.base_url, "enabled": k in fallbacks,
                              "adult_only": c.adult_only, "needs_key": c.needs_key, "key_url": c.key_url,
                              "key_set": bool(lib.indexer_api_key(k)), "key_hint": _key_hint(k)}
                             for k, c in avail.items() if k != lib.indexer_key and _visible_indexer(c)]}

    @app.get("/api/indexer/search")
    def indexer_search(q: str, indexer: str | None = None):
        results = _run(lib.search_indexer, q, _check_indexer(indexer))
        if _hide_adult():
            results = [r for r in results if not r.adult]
        with lib.Session() as session:
            have = {(k, i): sid for k, i, sid in session.execute(
                select(Series.indexer, Series.indexer_id, Series.id).where(Series.indexer.is_not(None)))}
        return [{**r.__dict__, "cover_url": _image_link(r.indexer, r.cover_url),
                 "library_id": have.get((r.indexer, r.indexer_id))} for r in results]

    @app.get("/api/indexer/image")
    def indexer_image(indexer: str, url: str):
        """Fetch a cover from an indexer that blocks hotlinking (MangaDex)."""
        _check_indexer(indexer)
        if urllib.parse.urlparse(url).hostname not in indexers.available()[indexer].proxied_image_hosts:
            raise HTTPException(400, "Not an image host of this indexer")
        try:
            resp = lib.indexer_for(indexer).http.request("GET", url)
        except Exception as exc:
            raise HTTPException(502, str(exc)) from exc
        ctype = resp.headers.get("content-type", "image/jpeg")
        if not ctype.startswith("image/"):
            raise HTTPException(502, "The indexer did not return an image")
        return Response(resp.content, media_type=ctype, headers={"Cache-Control": "max-age=86400"})

    @app.get("/api/search")
    def search(source: str, q: str = "", page: int = 1):
        """Search one download site (used to fix a series' link to that site)."""
        if source in sources.available() and source not in _visible_sources():
            raise HTTPException(403, "18+ sites are hidden. Turn on “Show 18+ content” to search them.")
        results = _run(lib.search, source, q, page)
        with lib.Session() as session:
            have = {(s, i): sid for s, i, sid in session.execute(
                select(SeriesSource.source, SeriesSource.source_series_id, SeriesSource.series_id))}
        return [{**r.__dict__, "cover_url": _proxied_cover(r.cover_url), "library_id": have.get((r.source, r.series_id))}
                for r in results]

    # ---------------------------------------------------------------- series

    def _custom_filters(session, type_: str = "series") -> list[CustomFilter]:
        return list(session.scalars(select(CustomFilter).where(CustomFilter.type == type_).order_by(CustomFilter.id)))

    @app.get("/api/series")
    def list_series(request: Request, filter: str | None = None, fields: str | None = None):
        """The library. ``filter`` is a predefined filter key (``missing``) or a custom filter id (``3``);
        ``fields`` (``id,title,status``) leaves out every other key, for a list that only shows a few."""
        snap = listing.get(_hide_adult())
        key: str | int | None = None
        if filter not in (None, "", "all"):
            key = int(filter) if filter.isdigit() else filter
            if key not in filters.PREDEFINED and not any(f["id"] == key for f in snap.custom):
                raise HTTPException(404, f"No filter {filter!r}")
        wanted: tuple[str, ...] | None = None
        if fields:
            wanted = tuple(dict.fromkeys(k.strip() for k in fields.split(",") if k.strip()))
            unknown = [k for k in wanted if k not in snap.fields()] if snap.items else []
            if unknown:
                raise HTTPException(400, f"Unknown field(s): {', '.join(unknown)}")
        return send_json(request, snap.payload(key, wanted))

    @app.post("/api/series/refresh")
    def refresh_many(body: RefreshSeries):
        """Check series for new chapters in the background: the given ones (Update Filtered), or every monitored one."""
        lib.run_monitor_now(body.series_ids)
        return {"ok": True, "count": len(body.series_ids) if body.series_ids is not None else None}

    # ---------------------------------------------------------------- filters

    def _filter_json(f: CustomFilter) -> dict:
        return {"id": f.id, "type": f.type, "label": f.label, "filters": f.filters}

    @app.get("/api/filters")
    def filter_info():
        """What the filter menu and the filter builder need: fields, operators, value choices, predefined and custom filters."""
        return {**filters.describe(), **listing.get(_hide_adult()).filter_info()}

    def _clean_filter(body: CustomFilterBody) -> tuple[str, list]:
        label = body.label.strip()
        if not label:
            raise HTTPException(400, "Give the filter a label")
        if body.type != "series":
            raise HTTPException(400, "Only the library (type 'series') has custom filters")
        try:
            return label, filters.clean_conditions(body.filters)
        except filters.FilterError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/customfilter")
    def list_custom_filters():
        with lib.Session() as session:
            return [_filter_json(f) for f in _custom_filters(session)]

    @app.post("/api/customfilter", status_code=201)
    def add_custom_filter(body: CustomFilterBody):
        label, conds = _clean_filter(body)
        with lib.Session.begin() as session:
            f = CustomFilter(type=body.type, label=label, filters=conds)
            session.add(f)
            session.flush()
            return _filter_json(f)

    @app.put("/api/customfilter/{filter_id}")
    def update_custom_filter(filter_id: int, body: CustomFilterBody):
        label, conds = _clean_filter(body)
        with lib.Session.begin() as session:
            f = session.get(CustomFilter, filter_id)
            if f is None:
                raise HTTPException(404, "Custom filter not found")
            f.label, f.filters = label, conds
            return _filter_json(f)

    @app.delete("/api/customfilter/{filter_id}", status_code=204)
    def delete_custom_filter(filter_id: int):
        with lib.Session.begin() as session:
            f = session.get(CustomFilter, filter_id)
            if f is None:
                raise HTTPException(404, "Custom filter not found")
            session.delete(f)

    @app.post("/api/series", status_code=201)
    def add_series(body: AddSeries):
        if body.monitor not in (MonitorMode.ALL, MonitorMode.FUTURE, MonitorMode.NONE):
            raise HTTPException(400, "monitor must be all, future or none")
        if not body.indexer_id and not (body.source and body.series_id):
            raise HTTPException(400, "Give indexer_id, or source and series_id")
        sid = _run(lib.add_series, body.indexer_id, body.monitor, body.source, body.series_id,
                   _check_indexer(body.indexer), root=body.root_folder)
        return {"id": sid}

    @app.get("/api/series/{series_id}")
    def get_series(series_id: int):
        with lib.Session() as session:
            s = session.scalar(select(Series).where(Series.id == series_id).options(
                selectinload(Series.links), selectinload(Series.chapters).selectinload(Chapter.releases)))
            if s is None:
                raise HTTPException(404, "Series not found")
            _hidden_404(s)
            counts = filters.chapter_counts(session, series_id).get(series_id, filters.EMPTY_COUNTS)
            out = {**series_json(s, counts), "extras": extras_json(session.get(SeriesExtra, series_id)),
                   "root_folder": None if s.in_latest else root_of(s.folder),
                   "path": str(lib.downloader.series_dir(s)),
                   "chapters": [chapter_json(c, releases=True) for c in reversed(s.chapters)]}
        out["forecast"] = forecast.series_forecast(lib, series_id)
        return out

    @app.patch("/api/series/{series_id}")
    def patch_series(series_id: int, body: PatchSeries):
        _run(lib.update_series, series_id, monitored=body.monitored, preferred_source=body.preferred_source,
             adult=body.adult)
        if body.adult and _hide_adult():  # just marked 18+ while those are hidden
            return {"id": series_id, "adult": True, "hidden": True}
        return get_series(series_id)

    @app.put("/api/series/{series_id}/root-folder")
    def move_series_root(series_id: int, body: RootFolderPick):
        """Move the series' folder into another root folder (4.8.0); its files move with it."""
        with lib.Session() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise HTTPException(404, "Series not found")
            _hidden_404(s)
        moved = _run(lib.move_series_to_root, series_id, body.root_folder)
        return {**get_series(series_id), "moved_files": moved}

    @app.delete("/api/series/{series_id}", status_code=204)
    def delete_series(series_id: int, delete_files: bool = False):
        _run(lib.delete_series, series_id, delete_files)
        thumbs.forget(thumb_dir, series_id)

    @app.post("/api/series/{series_id}/refresh")
    def refresh_series(series_id: int):
        new = _run(lib.refresh_series, series_id, search_sources=True, force_metadata=True)
        return {"new_chapters": new}

    @app.put("/api/series/{series_id}/extras")
    def set_extras(series_id: int, body: ExtrasIn):
        """Use these AniList / MangaDex entries for the artwork, cast, tags and chapter names (empty: none)."""
        with lib.Session() as session:
            _hidden_404(_series_or_404(session, series_id))
        _run(lib.extras.set_ids, series_id, body.anilist, body.mangadex)
        return get_series(series_id)

    @app.delete("/api/series/{series_id}/extras")
    def reset_extras(series_id: int):
        """Forget the AniList / MangaDex entries and find them again automatically."""
        with lib.Session() as session:
            _hidden_404(_series_or_404(session, series_id))
        lib.extras.reset(series_id)
        _run(lib.extras.refresh, series_id, True)
        return get_series(series_id)

    @app.put("/api/series/{series_id}/indexer")
    def link_indexer(series_id: int, body: LinkIndexer):
        key, iid = _check_indexer(body.indexer), body.indexer_id
        if not iid and body.url:
            for k in ([key] if key else lib.indexer_keys()):
                iid = lib.indexer_for(k).id_from_url(body.url)
                if iid:
                    key = k
                    break
        if not iid:
            raise HTTPException(400, "Give an indexer id or a link to the series page")
        _run(lib.link_indexer, series_id, iid, "picked by hand", key)
        return get_series(series_id)

    @app.delete("/api/series/{series_id}/indexer")
    def unlink_indexer(series_id: int):
        _run(lib.unlink_indexer, series_id)
        return get_series(series_id)

    @app.post("/api/series/{series_id}/merge")
    def merge(series_id: int, body: MergeBody):
        _run(lib.merge_series, series_id, body.into)
        return {"id": body.into}

    @app.put("/api/series/{series_id}/sources/{source}")
    def link_source(series_id: int, source: str, body: LinkSource):
        new = _run(lib.set_source_link, series_id, source, body.series_id, body.url)
        return {**get_series(series_id), "new_chapters": new}

    @app.delete("/api/series/{series_id}/sources/{source}")
    def unlink_source(series_id: int, source: str):
        _run(lib.unlink_source, series_id, source)
        return get_series(series_id)

    @app.put("/api/series/{series_id}/sources/{source}/trust")
    def trust_source(series_id: int, source: str, body: TrustSource):
        new = _run(lib.trust_source, series_id, source, body.trusted)
        return {**get_series(series_id), "new_chapters": new}

    @app.post("/api/chapters/check")
    def check_chapters(body: ChapterCheckBody):
        """Find (and with dry_run false, remove) chapters only a suspect site lists."""
        return _run(lib.check_chapters, body.series_ids, delete_files=body.delete_files, dry_run=body.dry_run)

    @app.post("/api/series/{series_id}/sources/{source}/research")
    def research_source(series_id: int, source: str):
        _run(lib.research_source, series_id, source)
        return get_series(series_id)

    @app.post("/api/series/{series_id}/download-missing")
    def download_missing(series_id: int):
        return {"queued": lib.queue_missing(series_id)}

    @app.get("/api/series/{series_id}/cover")
    def cover(series_id: int, w: int | None = Query(None, ge=1, le=4000)):
        """The saved cover; with ``w`` a copy about that many pixels wide (see :mod:`manhuascraper.thumbs`)."""
        with lib.Session() as session:
            s = session.execute(select(Series.id, Series.folder, Series.title, Series.adult, Series.indexer,
                                       Series.cover_url).where(Series.id == series_id)).first()
        if s is None:
            raise HTTPException(404, "Series not found")
        _hidden_404(s)
        path = lib.cover_path(s)
        if path:
            if w:
                path = thumbs.thumbnail(thumb_dir, series_id, path, w)
            # Shown from the browser's copy straight away; after an hour it also checks for a newer one.
            return FileResponse(path, headers={"Cache-Control": "max-age=3600, stale-while-revalidate=604800"})
        if s.cover_url:
            return RedirectResponse(_image_link(s.indexer, s.cover_url))
        raise HTTPException(404, "No cover")

    # ---------------------------------------------------------------- chapters

    @app.post("/api/chapters/queue")
    def queue_chapters(body: QueueChapters):
        return {"changed": lib.set_chapters_state(body.ids, body.queue)}

    @app.post("/api/chapters/ignore")
    def ignore_chapters(body: IgnoreChapters):
        return {"changed": lib.set_ignored(body.ids, body.ignored)}

    @app.post("/api/chapters/delete-files")
    def delete_files(body: DeleteFiles):
        return {"deleted": lib.delete_chapter_files(body.ids, body.ignore)}

    @app.get("/api/chapters/{chapter_id}/options")
    def chapter_options(chapter_id: int):
        return _run(lib.chapter_options, chapter_id)

    @app.put("/api/chapters/{chapter_id}/releases/{source}")
    def set_release(chapter_id: int, source: str, body: SetRelease):
        if not body.chapter_id and not body.url:
            raise HTTPException(400, "Give a chapter id or a chapter link")
        _run(lib.set_release, chapter_id, source, body.chapter_id, body.url, body.redownload)
        return {"ok": True}

    @app.post("/api/chapters/{chapter_id}/releases/{source}/block")
    def block_release(chapter_id: int, source: str, body: BlockRelease):
        _run(lib.block_release, chapter_id, source, body.blocked)
        return {"ok": True}

    @app.put("/api/chapters/{chapter_id}/pin")
    def pin(chapter_id: int, body: PinSource):
        _run(lib.pin_source, chapter_id, body.source)
        return {"ok": True}

    @app.get("/api/queue")
    def queue():
        with lib.Session() as session:
            rows = session.execute(
                select(Chapter, Series.title).join(Series)
                .where(Chapter.state.in_([DownloadState.QUEUED, DownloadState.DOWNLOADING]), *_visible())
                .order_by(*queue_order()).limit(500)
            ).all()
            total = session.scalar(select(func.count()).select_from(Chapter).join(Series).where(
                Chapter.state.in_([DownloadState.QUEUED, DownloadState.DOWNLOADING]), *_visible()))
            failed = session.execute(
                select(Chapter, Series.title).join(Series).where(Chapter.state == DownloadState.FAILED, *_visible())
                .order_by(Chapter.id.desc()).limit(100)
            ).all()
            hidden = _hidden_ids(session)
        cur = lib.current
        if cur and cur.series_id in hidden:
            cur = None
        return {
            "current": cur.__dict__ if cur else None,
            "active": _active(hidden),
            "speed": lib.download_speed(),
            "total": total,
            "items": [{**chapter_json(c), "series_id": c.series_id, "series_title": t} for c, t in rows],
            "failed": [{**chapter_json(c), "series_id": c.series_id, "series_title": t} for c, t in failed],
        }

    @app.get("/api/wanted")
    def wanted(
        kind: str = Query("missing", pattern="^(missing|failed)$"),
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=500),
        monitored_only: bool = True,
    ):
        """Chapters that are not downloaded yet (missing) or failed, newest first, across the library."""
        state = DownloadState.MISSING if kind == "missing" else DownloadState.FAILED
        cond = [Chapter.state == state, Chapter.locked.is_(False), Chapter.ignored.is_(False)]
        if kind == "missing":  # a chapter no site offers any more cannot be downloaded
            cond.append(exists().where(ChapterRelease.chapter_id == Chapter.id, ChapterRelease.blocked.is_(False)))
        if monitored_only:
            cond.append(Series.monitored.is_(True))
        cond += _visible()
        with lib.Session() as session:
            total = session.scalar(select(func.count()).select_from(Chapter).join(Series).where(*cond))
            rows = session.execute(
                select(Chapter, Series.title).join(Series).where(*cond)
                .order_by(Chapter.published_at.desc().nullslast(), Series.title, Chapter.number.desc())
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "items": [{**chapter_json(c), "series_id": c.series_id, "series_title": t} for c, t in rows],
        }

    @app.get("/api/history")
    def history(limit: int = Query(100, le=1000), series_id: int | None = None):
        with lib.Session() as session:
            q = select(Event).order_by(Event.id.desc()).limit(limit)
            if series_id:
                q = q.where(Event.series_id == series_id)
            if _hide_adult():
                q = q.where(~exists().where(Series.id == Event.series_id, Series.adult.is_(True)))
            return [{"id": e.id, "at": e.at, "level": e.level, "kind": e.kind, "series_id": e.series_id,
                     "message": e.message} for e in session.scalars(q)]

    # ---------------------------------------------------------------- system

    def _active(hidden: set[int] | None = None) -> list[dict]:
        """Downloads running now, leaving out those of ``hidden`` series."""
        if hidden is None:
            with lib.Session() as session:
                hidden = _hidden_ids(session)
        return [p.__dict__ for p in sorted(list(lib.active.values()), key=lambda p: p.started_at)
                if p.series_id not in hidden]

    # ---------------------------------------------------------------- root folders (4.8.0)

    @app.get("/api/rootfolders")
    def get_root_folders():
        return lib.root_folders()

    @app.post("/api/rootfolders", status_code=201)
    def add_root_folder(body: RootFolderIn):
        return _run(lib.add_root_folder, body.path)

    @app.delete("/api/rootfolders/{root_id}", status_code=204)
    def remove_root_folder(root_id: int):
        _run(lib.remove_root_folder, root_id)

    @app.put("/api/rootfolders/default")
    def default_root_folder(body: RootFolderPick):
        _run(lib.set_default_root, body.root_folder)
        return lib.root_folders()

    @app.get("/api/rootfolders/browse")
    def browse_root_folders(path: str | None = None):
        return _run(lib.browse_folders, path)

    @app.get("/api/settings")
    def get_settings():
        visible = _visible_sources()
        # API keys stay on the server: /api/indexer says which are set.
        return {**{k: v for k, v in lib.app_settings.__dict__.items() if k != "indexer_api_keys"},
                "download_limits": {k: v for k, v in lib.download_limits().items() if k in visible},
                "download_limit_ranges": {k: {"min": lo, "max": hi} for k, (lo, hi) in LIMIT_RANGES.items()},
                "library_dir": str(lib.settings.library_dir), "data_dir": str(lib.settings.data_dir),
                "sidecars": {"written": lib.sidecars.written,
                             "last_sweep": lib.sidecars.last_sweep.isoformat() if lib.sidecars.last_sweep else None}}

    @app.put("/api/settings")
    def put_settings(body: SettingsIn):
        if body.check_interval_minutes is not None and body.check_interval_minutes < 5:
            raise HTTPException(400, "Check interval must be at least 5 minutes")
        if body.metadata_refresh_hours is not None and body.metadata_refresh_hours < 1:
            raise HTTPException(400, "Metadata refresh must be at least 1 hour")
        for keys in (body.source_order, body.disabled_sources):
            unknown = [k for k in keys or [] if k not in sources.available()]
            if unknown:
                raise HTTPException(400, f"Unknown site(s): {', '.join(unknown)}")
        for k in body.fallback_indexers or []:
            _check_indexer(k)
        for k, v in (body.indexer_api_keys or {}).items():
            if k not in indexers.available() or not indexers.available()[k].needs_key:
                raise HTTPException(400, f"No API key is used for: {k}")
            if any(ch.isspace() for ch in v.strip()) or len(v) > 500:
                raise HTTPException(400, f"That does not look like an API key for {indexers.available()[k].name}")
        if body.import_lists_interval_hours is not None and body.import_lists_interval_hours < MIN_INTERVAL_HOURS:
            raise HTTPException(400, f"Import lists sync at most every {MIN_INTERVAL_HOURS} hour(s)")
        if body.download_limits is not None:
            unknown = [k for k in body.download_limits if k not in sources.available()]
            if unknown:
                raise HTTPException(400, f"Unknown site(s): {', '.join(unknown)}")
            for site, lim in body.download_limits.items():
                for k, v in lim.items():
                    if k not in LIMIT_RANGES:
                        raise HTTPException(400, f"Unknown download limit: {k}")
                    lo, hi = LIMIT_RANGES[k]
                    if not lo <= v <= hi:
                        raise HTTPException(400, f"{sources.available()[site].name}: {k.replace('_', ' ')} must be "
                                                 f"between {lo:g} and {hi:g}")
            body.download_limits = {site: {k: (int(v) if k != "images_per_second" else float(v))
                                           for k, v in lim.items()} for site, lim in body.download_limits.items()}
        if body.latest_interval_minutes is not None and body.latest_interval_minutes < latest.MIN_INTERVAL_MINUTES:
            raise HTTPException(400, f"Latest releases are read at most every {latest.MIN_INTERVAL_MINUTES} minutes")
        if body.latest_bulk_limit is not None and not 1 <= body.latest_bulk_limit <= 100:
            raise HTTPException(400, "The bulk upload limit must be between 1 and 100 chapters")
        if body.latest_min_free_gb is not None and body.latest_min_free_gb < 0:
            raise HTTPException(400, "Free space can't be negative")
        unknown = [k for k in body.latest_skip_sources or [] if k not in sources.available()]
        if unknown:
            raise HTTPException(400, f"Unknown site(s): {', '.join(unknown)}")
        bad = [k for k in body.latest_kinds or [] if k not in KINDS]
        if bad:
            raise HTTPException(400, f"Unknown type(s): {', '.join(bad)}")
        if body.webhook_url is not None:
            try:
                body.webhook_url = webhook.check_url(body.webhook_url)
            except ValueError as exc:
                raise HTTPException(400, str(exc))
        if body.webhook_secret is not None:
            body.webhook_secret = body.webhook_secret.strip()
        if _hide_adult():
            # The page did not show the hidden 18+ sites: keep their place and limits as they were.
            hidden = [k for k in sources.available() if k not in _visible_sources()]
            if body.source_order is not None:
                body.source_order += [k for k in lib.app_settings.source_order if k in hidden and k not in body.source_order]
            if body.download_limits is not None:
                body.download_limits.update({k: v for k, v in lib.app_settings.download_limits.items()
                                             if k in hidden and k not in body.download_limits})
            if body.fallback_indexers is not None:
                # Nor the hidden 18+ only indexers: they stay as they were.
                body.fallback_indexers += [k for k in lib.app_settings.fallback_indexers
                                           if k in indexers.available() and not _visible_indexer(indexers.available()[k])
                                           and k not in body.fallback_indexers]
        changes = body.model_dump()
        keys = changes.pop("indexer_api_keys") or {}
        lib.save_app_settings(**changes)
        for k, v in keys.items():
            # A first key turns its indexer on, unless this request says which ones are on.
            lib.set_indexer_api_key(k, v, enable=body.fallback_indexers is None)
        return get_settings()

    @app.post("/api/settings/indexer-key/test")
    def test_indexer_key(body: IndexerKeyTest):
        """Try an indexer's API key (the one given, else the saved one) with one small request."""
        cls = indexers.available().get(_check_indexer(body.indexer) or "")
        if cls is None or not cls.needs_key:
            raise HTTPException(400, "No API key is used for this indexer")
        key = body.key.strip() or lib.indexer_api_key(cls.key)
        if not key:
            raise HTTPException(400, "Enter the API key first")
        idx = cls()
        idx.api_key = key
        try:
            return {"ok": True, "message": idx.check_key()}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}
        finally:
            idx.close()

    @app.post("/api/settings/webhook/test")
    def test_webhook(body: WebhookTest):
        """Send a ``test`` event to this address now."""
        try:
            url = webhook.check_url(body.url)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        if not url:
            raise HTTPException(400, "Enter the webhook address first")
        ok, message = webhook.send(url, body.secret.strip(), {"event": "test"})
        return {"ok": ok, "message": message}

    @app.post("/api/settings/sidecars/write")
    def write_sidecars():
        """Write every series folder's manhua.json now. Returns how many files changed."""
        if not lib.app_settings.write_sidecars:
            raise HTTPException(400, "Writing manhua.json is turned off")
        return {"written": lib.sidecars.write()}

    # ---------------------------------------------------------------- import lists

    def _list_counts(session) -> dict[int, dict[str, int]]:
        out: dict[int, dict[str, int]] = {}
        rows = session.execute(select(ImportListItem.list_id, ImportListItem.state,
                                      ImportListItem.series_id.is_(None), func.count())
                               .group_by(ImportListItem.list_id, ImportListItem.state,
                                         ImportListItem.series_id.is_(None)))
        for lid, state, no_series, n in rows:
            key = "removed" if state == ImportItemState.ADDED and no_series else state.value
            c = out.setdefault(lid, {})
            c[key] = c.get(key, 0) + n
            c["total"] = c.get("total", 0) + n
        return out

    def _import_list(list_id: int) -> dict:
        with lib.Session() as session:
            il = session.get(ImportList, list_id)
            if il is None:
                raise HTTPException(404, "Import list not found")
            return import_list_json(il, _list_counts(session).get(il.id))

    @app.get("/api/importlists/providers")
    def import_list_providers():
        """The kinds of lists that can be added, with the settings each one needs."""
        return {"providers": [provider_json(c) for c in lists.available().values()],
                "statuses": [{"key": k, "name": lists.STATUS_NAMES[k]} for k in lists.STATUSES],
                "default_statuses": lists.DEFAULT_STATUSES, "kinds": KINDS}

    @app.get("/api/importlists")
    def import_lists_all():
        with lib.Session() as session:
            counts = _list_counts(session)
            items = [import_list_json(il, counts.get(il.id))
                     for il in session.scalars(select(ImportList).order_by(func.lower(ImportList.name)))]
        il_mgr = lib.import_lists
        return {"lists": items, "syncing": il_mgr.progress, "running": il_mgr.running,
                "interval_hours": lib.app_settings.import_lists_interval_hours,
                "last_run": il_mgr.last_run, "next_run": il_mgr.next_run}

    @app.post("/api/importlists", status_code=201)
    def import_list_create(body: ImportListIn):
        list_id = _run(lib.import_lists.create, body.provider, body.settings, body.name, body.statuses,
                       body.monitor, body.kinds, body.enabled)
        return _import_list(list_id)

    @app.post("/api/importlists/test")
    def import_list_test(body: ImportListTest):
        """Read a list without saving it, to check the user name or link."""
        try:
            return lib.import_lists.test(body.provider, body.settings)
        except lists.ListError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/api/importlists/sync")
    def import_lists_sync_all():
        return {"started": lib.import_lists.sync_in_background()}

    @app.get("/api/importlists/{list_id}")
    def import_list_get(list_id: int):
        return _import_list(list_id)

    @app.patch("/api/importlists/{list_id}")
    def import_list_patch(list_id: int, body: ImportListPatch):
        _run(lib.import_lists.update, list_id, **body.model_dump())
        return _import_list(list_id)

    @app.delete("/api/importlists/{list_id}", status_code=204)
    def import_list_delete(list_id: int):
        _run(lib.import_lists.delete, list_id)

    @app.post("/api/importlists/{list_id}/sync")
    def import_list_sync(list_id: int):
        _import_list(list_id)
        return {"started": lib.import_lists.sync_in_background(list_id)}

    @app.get("/api/importlists/{list_id}/items")
    def import_list_items(list_id: int, state: str | None = None):
        """The entries of a list and what happened to each. ``state`` filters (``removed`` = deleted series)."""
        _import_list(list_id)
        with lib.Session() as session:
            q = (select(ImportListItem, Series.title).outerjoin(Series, Series.id == ImportListItem.series_id)
                 .where(ImportListItem.list_id == list_id).order_by(func.lower(ImportListItem.title)))
            if state == "removed":
                q = q.where(ImportListItem.state == ImportItemState.ADDED, ImportListItem.series_id.is_(None))
            elif state:
                try:
                    q = q.where(ImportListItem.state == ImportItemState(state))
                except ValueError as exc:
                    raise HTTPException(400, f"Unknown state: {state}") from exc
            return [import_item_json(it, title) for it, title in session.execute(q)]

    def _item_json(item_id: int) -> dict:
        with lib.Session() as session:
            it = session.get(ImportListItem, item_id)
            if it is None:
                raise HTTPException(404, "Entry not found")
            title = session.scalar(select(Series.title).where(Series.id == it.series_id)) if it.series_id else None
            return import_item_json(it, title)

    @app.post("/api/importlists/items/{item_id}/ignore")
    def import_item_ignore(item_id: int, body: ImportItemIgnore):
        _run(lib.import_lists.ignore_item, item_id, body.ignored)
        return _item_json(item_id)

    @app.post("/api/importlists/items/{item_id}/retry")
    def import_item_retry(item_id: int):
        _run(lib.import_lists.retry_item, item_id)
        return _item_json(item_id)

    @app.post("/api/importlists/items/{item_id}/match")
    def import_item_match(item_id: int, body: ImportItemMatch):
        key, iid = _check_indexer(body.indexer), body.indexer_id
        if not iid and body.url:
            for k in ([key] if key else lib.indexer_keys()):
                iid = lib.indexer_for(k).id_from_url(body.url)
                if iid:
                    key = k
                    break
        if not iid:
            raise HTTPException(400, "Give an indexer id or a link to the series page")
        _run(lib.import_lists.match_item, item_id, iid, key)
        return _item_json(item_id)

    # ---------------------------------------------------------------- latest releases (4.4.0)

    @app.get("/api/latest")
    def latest_status():
        st = lib.latest.status()
        if _hide_adult():
            st["sites"] = [x for x in st["sites"] if not x["adult"]]
        return st

    @app.get("/api/latest/items")
    def latest_items(state: str | None = Query(None), limit: int = Query(100, ge=1, le=500),
                     offset: int = Query(0, ge=0)):
        if state and state not in {s.value for s in LatestState}:
            raise HTTPException(400, f"Unknown state: {state}")
        data = lib.latest.items(state, limit, offset)
        if _hide_adult():
            data["items"] = [x for x in data["items"] if not x["adult"]]
        return data

    @app.post("/api/latest/run")
    def latest_run(body: LatestRun | None = None):
        sites = (body.sites if body else None) or None
        return {"started": lib.latest.run_in_background(sites)}

    @app.post("/api/latest/move-to-library")
    def latest_move_to_library():
        """Put new series in the library from now on, and move the separate folder's series there (4.6.0)."""
        if lib.settings.latest_dir is None:
            raise HTTPException(400, "There is no separate latest releases folder")
        lib.save_app_settings(latest_into_library=True)
        return {"started": lib.latest.move_in_background()}

    @app.post("/api/system/check-now")
    def check_now():
        lib.run_monitor_now()
        return {"ok": True}

    @app.get("/api/stats")
    def get_stats(days: int = Query(30, ge=7, le=365), refresh: bool = False):
        """Library statistics. File sizes are stored per chapter; ``refresh`` re-measures files on disk."""
        with lib.Session() as session:
            hidden = _hidden_ids(session)
        return stats.compute(lib, days=days, refresh_sizes=refresh, hidden=hidden)

    @app.get("/api/calendar")
    def calendar(start: str | None = None, end: str | None = None):
        """Releases, known dates and estimates between start (inclusive) and end (exclusive).

        Dates are ``YYYY-MM-DD`` (midnight UTC) or full ISO times; the UI sends
        the edges of the local month or week. Default: a week back, four ahead.
        """
        now = datetime.now(timezone.utc)
        today = datetime.combine(now.date(), time(), timezone.utc)
        a = _parse_when(start, "start") or today - timedelta(days=7)
        b = _parse_when(end, "end") or today + timedelta(days=28)
        if b <= a:
            raise HTTPException(400, "end must be after start")
        if b - a > timedelta(days=CALENDAR_MAX_DAYS):
            raise HTTPException(400, f"Ask for at most {CALENDAR_MAX_DAYS} days at a time")
        with lib.Session() as session:
            hidden = _hidden_ids(session)
        return forecast.calendar(lib, a, b, now, hidden)

    @app.get("/api/calendar.ics", include_in_schema=False)
    def calendar_ics(days: int = Query(60, ge=1, le=CALENDAR_MAX_DAYS), unmonitored: bool = False):
        """iCal feed of known and estimated releases, to subscribe to from a calendar app."""
        with lib.Session() as session:
            hidden = _hidden_ids(session)
        entries = [e for e in forecast.upcoming(lib, days, hidden=hidden) if unmonitored or e["monitored"]]
        return Response(ical(entries), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'inline; filename="manhuascraper.ics"'})

    def _per_site(counter: str) -> dict[str, int]:
        """A counter of every site's HTTP clients (pages and images), by site."""
        out: dict[str, int] = {}
        for k, src in list(lib._sources.items()):
            # Read _image_http directly so /api/status never creates an unused image pool.
            clients = {id(c): c for c in (src.http, getattr(src, "_image_http", None)) if c is not None}
            out[k] = sum(getattr(h, counter, 0) for h in clients.values())
        return out

    @app.get("/api/status")
    def status():
        with lib.Session() as session:
            review = session.scalar(select(func.count()).select_from(Series).where(
                Series.index_state.in_([IndexState.REVIEW])))
            pending = session.scalar(select(func.count()).select_from(Series).where(
                Series.index_state == IndexState.PENDING))
            # The badges in the menu. Counted from the index on the chapter state, so the header can ask
            # every few seconds without reading the queue itself.
            q = (select(Chapter.state, func.count()).group_by(Chapter.state).where(Chapter.state.in_(
                [DownloadState.QUEUED, DownloadState.DOWNLOADING, DownloadState.FAILED])))
            if _hide_adult():
                q = q.join(Series).where(*_visible())
            states = dict(session.execute(q).all())
        prog = lib.monitor_progress
        downloads = _active()
        return {"version": __version__, "last_check": lib.last_monitor_run, "next_check": lib.next_monitor_run,
                "checking": {"done": prog[0], "total": prog[1]} if prog else None,
                "needs_review": review, "pending_match": pending,
                "queue": {"total": states.get(DownloadState.QUEUED, 0) + states.get(DownloadState.DOWNLOADING, 0),
                          "failed": states.get(DownloadState.FAILED, 0)},
                "import_lists": {"syncing": lib.import_lists.progress, "last_run": lib.import_lists.last_run,
                                 "next_run": lib.import_lists.next_run},
                "downloading": (downloads[0] if downloads else None), "downloads": downloads,
                "speed": lib.download_speed(), "show_adult": lib.app_settings.show_adult,
                "adult_button": lib.app_settings.adult_button,
                "slowed_down": _per_site("throttled"), "blocked": _per_site("blocked")}

    # ---------------------------------------------------------------- UI

    @app.get("/login", include_in_schema=False)
    def login_page(request: Request):
        if guard.configured and _logged_in(request):
            return RedirectResponse("/", status_code=303)
        html = (STATIC / "login.html").read_text(encoding="utf-8").replace('"/app.css"', f'"/app.css?v={__version__}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        file = (STATIC / path).resolve()
        if path and path != "index.html" and file.is_file() and file.is_relative_to(STATIC.resolve()):
            # Browsers must check for a newer file every time (cheap: ETag / 304), so an
            # update never leaves an old app.js running against a new page.
            return FileResponse(file, headers={"Cache-Control": "no-cache"})
        return HTMLResponse(_index_html(), headers={"Cache-Control": "no-cache"})

    return app
