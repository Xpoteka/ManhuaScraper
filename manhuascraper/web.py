"""HTTP API and the web UI."""

from __future__ import annotations

import logging
import urllib.parse
from datetime import date, datetime, time, timedelta, timezone
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from . import __version__, forecast, indexers, sources, stats
from .db import Chapter, DownloadState, Event, IndexState, Series, SeriesSource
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


def _indexer_name(key: str | None) -> str | None:
    cls = indexers.available().get(key) if key else None
    return cls.name if cls else key


def series_json(s: Series, stats: dict | None = None, links: bool = True) -> dict:
    return {
        "id": s.id,
        "indexer": s.indexer,
        "indexer_id": s.indexer_id,
        "indexer_name": _indexer_name(s.indexer),
        "index_state": s.index_state.value,
        "title": s.title,
        "library_title": s.file_title,
        "url": s.url,
        "cover": f"/api/series/{s.id}/cover",
        "cover_url": s.cover_url,
        "description": s.description,
        "authors": s.authors or [],
        "artists": s.artists or [],
        "genres": s.genres or [],
        "alt_titles": s.alt_titles or [],
        "status": s.status.value,
        "type": s.series_type,
        "year": s.year,
        "latest_chapter": s.latest_chapter,
        "monitored": s.monitored,
        "preferred_source": s.preferred_source,
        "folder": s.folder,
        "added_at": s.added_at,
        "last_checked_at": s.last_checked_at,
        "sources": [lk.source for lk in s.links if lk.source_series_id],
        **({"links": [link_json(lk) for lk in s.links]} if links else {}),
        **(stats or {}),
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


class PatchSeries(BaseModel):
    monitored: bool | None = None
    preferred_source: str | None = None  # "" = use the global order


class LinkIndexer(BaseModel):
    indexer_id: str | None = None
    indexer: str | None = None  # default: the main indexer
    url: str | None = None


class LinkSource(BaseModel):
    series_id: str | None = None
    url: str | None = None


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


def create_app(library: Library | None = None, start_background: bool = True) -> FastAPI:
    lib = library or Library()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_background:
            lib.start()
        yield
        if start_background:
            lib.stop()

    app = FastAPI(title="ManhuaScraper", version=__version__, lifespan=lifespan)
    app.state.library = lib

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
        order = lib.source_order()
        rank = {k: i for i, k in enumerate(order)}
        return [{"key": k, "name": c.name, "url": c.base_url, "lang": c.lang, "enabled": k in rank}
                for k, c in sorted(sources.available().items(), key=lambda kv: (rank.get(kv[0], 99), kv[0]))]

    def _check_indexer(key: str | None) -> str | None:
        if key and key not in indexers.available():
            raise HTTPException(400, f"Unknown indexer: {key}")
        return key

    @app.get("/api/indexer")
    def indexer_info():
        """The main indexer, plus every indexer used (main one first) in ``all``."""
        avail = indexers.available()
        cls = avail[lib.indexer_key]
        return {"key": cls.key, "name": cls.name, "url": cls.base_url,
                "all": [{"key": k, "name": avail[k].name, "url": avail[k].base_url} for k in lib.indexer_keys()]}

    @app.get("/api/indexer/search")
    def indexer_search(q: str, indexer: str | None = None):
        results = _run(lib.search_indexer, q, _check_indexer(indexer))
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
        results = _run(lib.search, source, q, page)
        with lib.Session() as session:
            have = {(s, i): sid for s, i, sid in session.execute(
                select(SeriesSource.source, SeriesSource.source_series_id, SeriesSource.series_id))}
        return [{**r.__dict__, "library_id": have.get((r.source, r.series_id))} for r in results]

    # ---------------------------------------------------------------- series

    @app.get("/api/series")
    def list_series():
        with lib.Session() as session:
            counts = {}
            rows = session.execute(
                select(Chapter.series_id, Chapter.state, func.count()).group_by(Chapter.series_id, Chapter.state)
            )
            for sid, state, n in rows:
                counts.setdefault(sid, {})[state.value] = n
            latest = dict(session.execute(select(Chapter.series_id, func.max(Chapter.published_at)).group_by(Chapter.series_id)).all())
            out = []
            for s in session.scalars(select(Series).options(selectinload(Series.links)).order_by(func.lower(Series.title))):
                c = counts.get(s.id, {})
                out.append(series_json(s, {
                    "chapter_count": sum(c.values()),
                    "downloaded_count": c.get("downloaded", 0),
                    "queued_count": c.get("queued", 0) + c.get("downloading", 0),
                    "failed_count": c.get("failed", 0),
                    "locked_count": c.get("skipped", 0),
                    "latest_chapter_at": latest.get(s.id),
                }, links=False))
            return out

    @app.post("/api/series", status_code=201)
    def add_series(body: AddSeries):
        if body.monitor not in (MonitorMode.ALL, MonitorMode.FUTURE, MonitorMode.NONE):
            raise HTTPException(400, "monitor must be all, future or none")
        if not body.indexer_id and not (body.source and body.series_id):
            raise HTTPException(400, "Give indexer_id, or source and series_id")
        sid = _run(lib.add_series, body.indexer_id, body.monitor, body.source, body.series_id,
                   _check_indexer(body.indexer))
        return {"id": sid}

    @app.get("/api/series/{series_id}")
    def get_series(series_id: int):
        with lib.Session() as session:
            s = session.scalar(select(Series).where(Series.id == series_id).options(
                selectinload(Series.links), selectinload(Series.chapters).selectinload(Chapter.releases)))
            if s is None:
                raise HTTPException(404, "Series not found")
            out = {**series_json(s), "chapters": [chapter_json(c, releases=True) for c in reversed(s.chapters)]}
        out["forecast"] = forecast.series_forecast(lib, series_id)
        return out

    @app.patch("/api/series/{series_id}")
    def patch_series(series_id: int, body: PatchSeries):
        _run(lib.update_series, series_id, monitored=body.monitored, preferred_source=body.preferred_source)
        return get_series(series_id)

    @app.delete("/api/series/{series_id}", status_code=204)
    def delete_series(series_id: int, delete_files: bool = False):
        _run(lib.delete_series, series_id, delete_files)

    @app.post("/api/series/{series_id}/refresh")
    def refresh_series(series_id: int):
        new = _run(lib.refresh_series, series_id, search_sources=True, force_metadata=True)
        return {"new_chapters": new}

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

    @app.post("/api/series/{series_id}/sources/{source}/research")
    def research_source(series_id: int, source: str):
        _run(lib.research_source, series_id, source)
        return get_series(series_id)

    @app.post("/api/series/{series_id}/download-missing")
    def download_missing(series_id: int):
        return {"queued": lib.queue_missing(series_id)}

    @app.get("/api/series/{series_id}/cover")
    def cover(series_id: int):
        with lib.Session() as session:
            s = _series_or_404(session, series_id)
            path = lib.cover_path(s)
            if path:
                return FileResponse(path, headers={"Cache-Control": "max-age=3600"})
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
                .where(Chapter.state.in_([DownloadState.QUEUED, DownloadState.DOWNLOADING]))
                .order_by(Chapter.queued_at, Chapter.series_id, Chapter.number).limit(500)
            ).all()
            total = session.scalar(select(func.count()).select_from(Chapter).where(
                Chapter.state.in_([DownloadState.QUEUED, DownloadState.DOWNLOADING])))
            failed = session.execute(
                select(Chapter, Series.title).join(Series).where(Chapter.state == DownloadState.FAILED)
                .order_by(Chapter.id.desc()).limit(100)
            ).all()
        cur = lib.current
        return {
            "current": cur.__dict__ if cur else None,
            "active": _active(),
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
        if monitored_only:
            cond.append(Series.monitored.is_(True))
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
            return [{"id": e.id, "at": e.at, "level": e.level, "kind": e.kind, "series_id": e.series_id,
                     "message": e.message} for e in session.scalars(q)]

    # ---------------------------------------------------------------- system

    def _active() -> list[dict]:
        return [p.__dict__ for p in sorted(list(lib.active.values()), key=lambda p: p.started_at)]

    @app.get("/api/settings")
    def get_settings():
        return {**lib.app_settings.__dict__, "download_limits": lib.download_limits(),
                "download_limit_ranges": {k: {"min": lo, "max": hi} for k, (lo, hi) in LIMIT_RANGES.items()},
                "library_dir": str(lib.settings.library_dir), "data_dir": str(lib.settings.data_dir)}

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
        lib.save_app_settings(**body.model_dump())
        return get_settings()

    @app.post("/api/system/check-now")
    def check_now():
        lib.run_monitor_now()
        return {"ok": True}

    @app.get("/api/stats")
    def get_stats(days: int = Query(30, ge=7, le=365), refresh: bool = False):
        """Library statistics. File sizes are measured at most every 10 minutes unless ``refresh`` is set."""
        return stats.compute(lib, days=days, refresh_sizes=refresh)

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
        return forecast.calendar(lib, a, b, now)

    @app.get("/api/calendar.ics", include_in_schema=False)
    def calendar_ics(days: int = Query(60, ge=1, le=CALENDAR_MAX_DAYS), unmonitored: bool = False):
        """iCal feed of known and estimated releases, to subscribe to from a calendar app."""
        entries = [e for e in forecast.upcoming(lib, days) if unmonitored or e["monitored"]]
        return Response(ical(entries), media_type="text/calendar; charset=utf-8",
                        headers={"Content-Disposition": 'inline; filename="manhuascraper.ics"'})

    @app.get("/api/status")
    def status():
        with lib.Session() as session:
            review = session.scalar(select(func.count()).select_from(Series).where(
                Series.index_state.in_([IndexState.REVIEW])))
            pending = session.scalar(select(func.count()).select_from(Series).where(
                Series.index_state == IndexState.PENDING))
        prog = lib.monitor_progress
        return {"version": __version__, "last_check": lib.last_monitor_run, "next_check": lib.next_monitor_run,
                "checking": {"done": prog[0], "total": prog[1]} if prog else None,
                "needs_review": review, "pending_match": pending,
                "downloading": lib.current.__dict__ if lib.current else None,
                "downloads": _active(), "speed": lib.download_speed(),
                "slowed_down": {k: sum(getattr(h, "throttled", 0) for h in {id(c): c for c in (src.http, src.image_http)}.values())
                                for k, src in list(lib._sources.items())}}

    # ---------------------------------------------------------------- UI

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
