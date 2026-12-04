"""The running app: library operations, the download queue and the monitor.

One ``Library`` instance is shared by the web API and two background
threads:

* the **download worker** takes queued chapters one at a time and turns them
  into CBZ files;
* the **monitor** re-checks every monitored series on an interval and queues
  new chapters (like Sonarr's RSS sync).
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from . import sources
from .config import Settings
from .db import Chapter, DownloadState, Event, Series, make_sessionmaker, upsert_series, utcnow
from .downloader import Downloader, safe_name
from .sources.base import SeriesSummary, Source

log = logging.getLogger(__name__)


class MonitorMode:
    ALL = "all"  # download every existing chapter, then new ones
    FUTURE = "future"  # only chapters released after adding
    NONE = "none"  # index only, download nothing automatically


@dataclass
class AppSettings:
    """User-editable settings, stored as JSON in the data folder."""

    check_interval_minutes: int = 60
    retry_failed: bool = True
    max_retries: int = 3

    @classmethod
    def load(cls, path: Path) -> "AppSettings":
        if path.exists():
            data = json.loads(path.read_text())
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        return cls()

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2))


@dataclass
class Progress:
    chapter_id: int
    series_title: str
    chapter_name: str
    done: int = 0
    total: int = 0
    started_at: datetime = field(default_factory=utcnow)


class Library:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.settings.library_dir.mkdir(parents=True, exist_ok=True)
        self.Session = make_sessionmaker(str(self.settings.db_path))
        self.downloader = Downloader(self.settings.library_dir)
        self.app_settings_path = self.settings.data_dir / "settings.json"
        self.app_settings = AppSettings.load(self.app_settings_path)

        self._sources: dict[str, Source] = {}
        self._registry_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake_worker = threading.Event()
        self._wake_monitor = threading.Event()
        self._threads: list[threading.Thread] = []
        self.current: Progress | None = None
        self.last_monitor_run: datetime | None = None
        self.next_monitor_run: datetime | None = None
        self._retries: dict[int, int] = {}

    # ------------------------------------------------------------ sources

    def source(self, key: str) -> Source:
        """One shared instance per source, so its rate limit applies to everything."""
        with self._registry_lock:
            if key not in self._sources:
                self._sources[key] = sources.get(key)
            return self._sources[key]

    def search(self, source_key: str, query: str, page: int = 1) -> list[SeriesSummary]:
        if query.startswith(("http://", "https://")):
            found = sources.find_for_url(query)
            if not found:
                return []
            src_tmp, sid = found
            src_tmp.close()
            src = self.source(src_tmp.key)
            d = src.get_series(sid)
            return [SeriesSummary(d.source, d.series_id, d.title, d.cover_url, d.url)]
        src = self.source(source_key)
        return src.search(query, page)

    # ------------------------------------------------------------ events

    @staticmethod
    def _event(session: Session, kind: str, message: str, level: str = "info",
               series: Series | None = None, chapter: Chapter | None = None) -> None:
        session.add(Event(kind=kind, message=message, level=level,
                          series_id=series.id if series else None,
                          chapter_id=chapter.id if chapter else None))

    # ------------------------------------------------------------ library

    def add_series(self, source_key: str, series_id: str, monitor: str = MonitorMode.ALL) -> int:
        src = self.source(source_key)
        details = src.get_series(series_id)
        with self.Session.begin() as session:
            existing = session.scalar(select(Series).where(Series.source == source_key, Series.source_id == series_id))
            if existing:
                return existing.id
            series, _ = upsert_series(session, details)
            series.folder = self._unique_folder(session, details.title)
            series.monitored = monitor != MonitorMode.NONE
            if monitor == MonitorMode.ALL:
                for ch in series.chapters:
                    if ch.state == DownloadState.MISSING:
                        ch.state = DownloadState.QUEUED
                        ch.queued_at = utcnow()
            session.flush()
            queued = sum(1 for c in series.chapters if c.state == DownloadState.QUEUED)
            self._event(session, "added",
                        f"Added {series.title} from {src.name}: {len(series.chapters)} chapters, {queued} queued",
                        "success", series)
            sid = series.id
        self._save_cover_async(sid)
        self._wake_worker.set()
        return sid

    def _unique_folder(self, session: Session, title: str) -> str:
        base = safe_name(title)
        name, n = base, 2
        # Skip names used by another series, or folders already on disk
        # (another tool's files must never mix with ours).
        while (session.scalar(select(Series.id).where(Series.folder == name))
               or (self.settings.library_dir / name).exists()):
            name = f"{base} ({n})"
            n += 1
        return name

    def _save_cover_async(self, series_id: int) -> None:
        def run() -> None:
            try:
                with self.Session() as session:
                    series = session.get(Series, series_id)
                    if series:
                        src = self.source(series.source)
                        self.downloader.save_cover(src, series)
            except Exception:
                log.exception("Cover download failed")

        threading.Thread(target=run, daemon=True).start()

    def cover_path(self, series: Series) -> Path | None:
        folder = self.downloader.series_dir(series)
        return next(iter(sorted(folder.glob("cover.*"))), None) if folder.exists() else None

    def refresh_series(self, series_id: int) -> int:
        """Re-index one series. Queues new chapters if it is monitored. Returns new chapter count."""
        with self.Session() as session:
            series = session.get(Series, series_id)
            if series is None:
                raise KeyError(series_id)
            key, sid = series.source, series.source_id
        src = self.source(key)
        details = src.get_series(sid)
        with self.Session.begin() as session:
            unlocked: list[Chapter] = []
            series, new = upsert_series(session, details, unlocked)
            if series.monitored:
                # New chapters, and early-access ones that just became free.
                for ch in new + unlocked:
                    if ch.state == DownloadState.MISSING:
                        ch.state = DownloadState.QUEUED
                        ch.queued_at = utcnow()
            if new:
                nums = ", ".join(f"{c.number:g}" for c in new[:10]) + ("..." if len(new) > 10 else "")
                self._event(session, "refreshed", f"{series.title}: {len(new)} new chapter(s) ({nums})", "info", series)
            count = len(new)
            wake = bool(series.monitored and (new or unlocked))
        if wake:
            self._wake_worker.set()
        return count

    def update_series(self, series_id: int, monitored: bool | None = None) -> None:
        with self.Session.begin() as session:
            series = session.get(Series, series_id)
            if series is None:
                raise KeyError(series_id)
            if monitored is not None:
                series.monitored = monitored

    def delete_series(self, series_id: int, delete_files: bool = False) -> None:
        with self.Session.begin() as session:
            series = session.get(Series, series_id)
            if series is None:
                raise KeyError(series_id)
            folder = self.downloader.series_dir(series)
            files = [c.file_path for c in series.chapters if c.file_path]
            title = series.title
            session.delete(series)
            self._event(session, "deleted", f"Removed {title}" + (" and its files" if delete_files else ""), "warning")
        if delete_files:
            self._delete_series_files(folder, files)

    def _delete_series_files(self, folder: Path, files: list[str]) -> None:
        """Delete only what we downloaded: our chapter files and cover.

        The folder itself goes only if that leaves it empty, and the library
        root is never touched, so other tools' files are safe.
        """
        library = self.settings.library_dir.resolve()
        folder = folder.resolve()
        if folder == library or not folder.is_relative_to(library) or not folder.is_dir():
            return
        for rel in files:
            path = (library / rel).resolve()
            if path.parent == folder and path.is_file():
                path.unlink()
        for cover in folder.glob("cover.*"):
            cover.unlink()
        try:
            folder.rmdir()
        except OSError:
            log.info("Kept %s: it still holds files ManhuaScraper did not download", folder)

    def set_chapters_state(self, chapter_ids: list[int], queue: bool) -> int:
        """Queue chapters for download, or un-queue them."""
        with self.Session.begin() as session:
            chapters = session.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))).all()
            n = 0
            for ch in chapters:
                if queue and ch.state in (DownloadState.MISSING, DownloadState.FAILED, DownloadState.SKIPPED,
                                          DownloadState.DOWNLOADED) and not ch.locked:
                    ch.state, ch.queued_at, ch.error = DownloadState.QUEUED, utcnow(), None
                    self._retries.pop(ch.id, None)
                    n += 1
                elif not queue and ch.state == DownloadState.QUEUED:
                    ch.state = DownloadState.MISSING
                    n += 1
        if queue:
            self._wake_worker.set()
        return n

    def queue_missing(self, series_id: int) -> int:
        with self.Session() as session:
            ids = session.scalars(select(Chapter.id).where(
                Chapter.series_id == series_id,
                Chapter.state.in_([DownloadState.MISSING, DownloadState.FAILED]),
                Chapter.locked.is_(False),
            )).all()
        return self.set_chapters_state(list(ids), True)

    def save_app_settings(self, **changes) -> AppSettings:
        for k, v in changes.items():
            if v is not None and k in AppSettings.__dataclass_fields__:
                setattr(self.app_settings, k, v)
        self.app_settings.save(self.app_settings_path)
        self._wake_monitor.set()
        return self.app_settings

    # ------------------------------------------------------------ worker

    def _next_queued(self, session: Session) -> Chapter | None:
        return session.scalar(
            select(Chapter).options(selectinload(Chapter.series))
            .where(Chapter.state == DownloadState.QUEUED)
            .order_by(Chapter.queued_at, Chapter.series_id, Chapter.number)
            .limit(1)
        )

    def process_one(self) -> bool:
        """Download the next queued chapter. Returns False if the queue is empty."""
        with self.Session.begin() as session:
            ch = self._next_queued(session)
            if ch is None:
                return False
            ch.state = DownloadState.DOWNLOADING
            series = ch.series
            session.expunge_all()

        name = f"Chapter {ch.number:g}"
        self.current = Progress(ch.id, series.title, name)

        def progress(done: int, total: int) -> None:
            if self.current:
                self.current.done, self.current.total = done, total

        try:
            src = self.source(series.source)
            path, pages = self.downloader.download_chapter(src, series, ch, progress)
        except Exception as exc:
            log.warning("Download failed: %s %s: %s", series.title, name, exc)
            tries = self._retries.get(ch.id, 0) + 1
            self._retries[ch.id] = tries
            with self.Session.begin() as session:
                row = session.get(Chapter, ch.id)
                if row:
                    retry = self.app_settings.retry_failed and tries < self.app_settings.max_retries
                    row.state = DownloadState.QUEUED if retry else DownloadState.FAILED
                    row.queued_at = utcnow() + timedelta(minutes=5 * tries) if retry else row.queued_at
                    row.error = str(exc)[:1000]
                    if not retry:
                        self._event(session, "failed", f"{series.title} {name}: {exc}", "error",
                                    session.get(Series, series.id), row)
        else:
            self._retries.pop(ch.id, None)
            with self.Session.begin() as session:
                row = session.get(Chapter, ch.id)
                if row:
                    row.state = DownloadState.DOWNLOADED
                    row.file_path = str(path.relative_to(self.settings.library_dir))
                    row.page_count = pages
                    row.error = None
                    self._event(session, "downloaded", f"{series.title} {name} ({pages} pages)", "success",
                                session.get(Series, series.id), row)
        finally:
            self.current = None
        return True

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self._ready_in_queue() and self.process_one()
            except Exception:
                log.exception("Worker error")
                worked = False
            if not worked:
                self._wake_worker.wait(timeout=30)
                self._wake_worker.clear()

    def _ready_in_queue(self) -> bool:
        # Retried chapters get a queued_at in the future, so they wait their turn.
        with self.Session() as session:
            return session.scalar(
                select(Chapter.id).where(Chapter.state == DownloadState.QUEUED, Chapter.queued_at <= utcnow()).limit(1)
            ) is not None

    # ------------------------------------------------------------ monitor

    def refresh_all(self) -> int:
        with self.Session() as session:
            ids = session.scalars(select(Series.id).where(Series.monitored.is_(True))).all()
        total = 0
        for sid in ids:
            if self._stop.is_set():
                break
            try:
                total += self.refresh_series(sid)
            except Exception as exc:
                log.warning("Refresh failed for series %s: %s", sid, exc)
                with self.Session.begin() as session:
                    s = session.get(Series, sid)
                    self._event(session, "failed", f"Could not check {s.title if s else sid} for new chapters: {exc}",
                                "warning", s)
        self.last_monitor_run = datetime.now(timezone.utc)
        return total

    def _monitor_loop(self) -> None:
        while not self._stop.is_set():
            interval = timedelta(minutes=max(5, self.app_settings.check_interval_minutes))
            self.next_monitor_run = (self.last_monitor_run or datetime.now(timezone.utc)) + interval
            if self.last_monitor_run is None:
                self.next_monitor_run = datetime.now(timezone.utc) + timedelta(minutes=1)
            wait = (self.next_monitor_run - datetime.now(timezone.utc)).total_seconds()
            if wait > 0 and self._wake_monitor.wait(timeout=wait):
                self._wake_monitor.clear()
                continue  # settings changed or a manual run was asked: recompute
            if self._stop.is_set():
                break
            try:
                self.refresh_all()
            except Exception:
                log.exception("Monitor error")

    def run_monitor_now(self) -> None:
        self.last_monitor_run = datetime.now(timezone.utc) - timedelta(days=1)
        self._wake_monitor.set()

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        # Chapters left "downloading" by a crash or restart go back in the queue.
        with self.Session.begin() as session:
            session.execute(update(Chapter).where(Chapter.state == DownloadState.DOWNLOADING)
                            .values(state=DownloadState.QUEUED))
        for target, name in ((self._worker_loop, "download-worker"), (self._monitor_loop, "monitor")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        self._wake_worker.set()
        self._wake_monitor.set()
        for t in self._threads:
            t.join(timeout=10)
        for src in self._sources.values():
            src.close()
