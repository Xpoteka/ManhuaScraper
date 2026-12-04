"""HTTP API and the web UI."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import func, select

from . import __version__, sources
from .db import Chapter, DownloadState, Event, Series
from .service import Library, MonitorMode

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def series_json(s: Series, stats: dict | None = None) -> dict:
    return {
        "id": s.id,
        "source": s.source,
        "source_id": s.source_id,
        "title": s.title,
        "url": s.url,
        "cover": f"/api/series/{s.id}/cover",
        "description": s.description,
        "authors": s.authors or [],
        "artists": s.artists or [],
        "genres": s.genres or [],
        "alt_titles": s.alt_titles or [],
        "status": s.status.value,
        "monitored": s.monitored,
        "folder": s.folder,
        "added_at": s.added_at,
        "last_checked_at": s.last_checked_at,
        **(stats or {}),
    }


def chapter_json(c: Chapter) -> dict:
    return {
        "id": c.id,
        "number": c.number,
        "title": c.title,
        "url": c.url,
        "published_at": c.published_at,
        "locked": c.locked,
        "state": c.state.value,
        "file_path": c.file_path,
        "page_count": c.page_count,
        "error": c.error,
    }


class AddSeries(BaseModel):
    source: str
    series_id: str
    monitor: str = MonitorMode.ALL


class PatchSeries(BaseModel):
    monitored: bool | None = None


class QueueChapters(BaseModel):
    ids: list[int]
    queue: bool = True


class SettingsIn(BaseModel):
    check_interval_minutes: int | None = None
    retry_failed: bool | None = None
    max_retries: int | None = None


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

    # ---------------------------------------------------------------- sources

    @app.get("/api/sources")
    def list_sources():
        return [{"key": k, "name": c.name, "url": c.base_url, "lang": c.lang} for k, c in sorted(sources.available().items())]

    @app.get("/api/search")
    def search(source: str, q: str = "", page: int = 1):
        try:
            results = lib.search(source, q, page)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"{source}: {exc}") from exc
        with lib.Session() as session:
            have = {(s, i): sid for s, i, sid in session.execute(select(Series.source, Series.source_id, Series.id))}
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
            for s in session.scalars(select(Series).order_by(func.lower(Series.title))):
                c = counts.get(s.id, {})
                out.append(series_json(s, {
                    "chapter_count": sum(c.values()),
                    "downloaded_count": c.get("downloaded", 0),
                    "queued_count": c.get("queued", 0) + c.get("downloading", 0),
                    "failed_count": c.get("failed", 0),
                    "locked_count": c.get("skipped", 0),
                    "latest_chapter_at": latest.get(s.id),
                }))
            return out

    @app.post("/api/series", status_code=201)
    def add_series(body: AddSeries):
        if body.monitor not in (MonitorMode.ALL, MonitorMode.FUTURE, MonitorMode.NONE):
            raise HTTPException(400, "monitor must be all, future or none")
        try:
            sid = lib.add_series(body.source, body.series_id, body.monitor)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"Could not add series: {exc}") from exc
        return {"id": sid}

    @app.get("/api/series/{series_id}")
    def get_series(series_id: int):
        with lib.Session() as session:
            s = _series_or_404(session, series_id)
            return {**series_json(s), "chapters": [chapter_json(c) for c in reversed(s.chapters)]}

    @app.patch("/api/series/{series_id}")
    def patch_series(series_id: int, body: PatchSeries):
        try:
            lib.update_series(series_id, monitored=body.monitored)
        except KeyError:
            raise HTTPException(404, "Series not found")
        return get_series(series_id)

    @app.delete("/api/series/{series_id}", status_code=204)
    def delete_series(series_id: int, delete_files: bool = False):
        try:
            lib.delete_series(series_id, delete_files)
        except KeyError:
            raise HTTPException(404, "Series not found")

    @app.post("/api/series/{series_id}/refresh")
    def refresh_series(series_id: int):
        try:
            new = lib.refresh_series(series_id)
        except KeyError:
            raise HTTPException(404, "Series not found")
        except Exception as exc:
            raise HTTPException(502, f"Refresh failed: {exc}") from exc
        return {"new_chapters": new}

    @app.post("/api/series/{series_id}/download-missing")
    def download_missing(series_id: int):
        return {"queued": lib.queue_missing(series_id)}

    @app.get("/api/series/{series_id}/cover")
    def cover(series_id: int):
        with lib.Session() as session:
            s = _series_or_404(session, series_id)
            path = lib.cover_path(s)
            if path:
                return FileResponse(path, headers={"Cache-Control": "max-age=86400"})
            if s.cover_url:
                return RedirectResponse(s.cover_url)
        raise HTTPException(404, "No cover")

    # ---------------------------------------------------------------- chapters / queue

    @app.post("/api/chapters/queue")
    def queue_chapters(body: QueueChapters):
        return {"changed": lib.set_chapters_state(body.ids, body.queue)}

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
        cond = [Chapter.state == state, Chapter.locked.is_(False)]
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

    @app.get("/api/settings")
    def get_settings():
        return {**lib.app_settings.__dict__, "library_dir": str(lib.settings.library_dir),
                "data_dir": str(lib.settings.data_dir)}

    @app.put("/api/settings")
    def put_settings(body: SettingsIn):
        if body.check_interval_minutes is not None and body.check_interval_minutes < 5:
            raise HTTPException(400, "Check interval must be at least 5 minutes")
        lib.save_app_settings(**body.model_dump())
        return get_settings()

    @app.post("/api/system/check-now")
    def check_now():
        lib.run_monitor_now()
        return {"ok": True}

    @app.get("/api/status")
    def status():
        return {"version": __version__, "last_check": lib.last_monitor_run, "next_check": lib.next_monitor_run,
                "downloading": lib.current.__dict__ if lib.current else None}

    # ---------------------------------------------------------------- UI

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found")
        file = (STATIC / path).resolve()
        if path and file.is_file() and file.is_relative_to(STATIC.resolve()):
            return FileResponse(file)
        return FileResponse(STATIC / "index.html")

    return app
