"""Library statistics for the Statistics page (``GET /api/stats``).

Every downloaded chapter stores its CBZ ``file_size`` in SQLite when downloaded,
so normal requests never touch the filesystem. All chapter totals are gathered in
one pass over ``chapters``, daily activity reads the ``ix_events_kind_at``
covering index, and the database snapshot is kept between requests until SQLite's
``PRAGMA data_version`` moves (or the UTC day rolls over).

For libraries upgraded from older versions (``file_size IS NULL``) or when the
user clicks **Measure** (``refresh=true``), files are measured by directory with
``os.scandir`` in a single background thread and saved in batches. A request
waits briefly (``MEASURE_WAIT``) so small libraries answer with the final numbers
at once, while huge libraries return immediately with ``files.measuring = true``
and live progress instead of timing out.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import threading
import time
import weakref
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import and_, bindparam, case, exists, func, select, update

from . import filters
from .db import Chapter, ChapterRelease, DownloadState, Event, IndexState, Series, SeriesSource

log = logging.getLogger(__name__)

#: Kept for callers/tests referencing the old cache symbol.
SIZE_TTL = 600
_size_cache: dict[str, tuple[float, dict]] = {}

#: Maximum time (seconds) a ``GET /api/stats`` call waits for an in-flight disk
#: measurement before returning partial progress with ``files.measuring = True``.
MEASURE_WAIT = 1.5

#: Rows written per SQLite transaction during background disk measurement.
MEASURE_BATCH = 500

#: Flush pending size updates at least this often (seconds) so progress shows up quickly.
MEASURE_FLUSH_INTERVAL = 1.0

#: Missing-file sentinel stored in ``Chapter.file_size`` after a disk check fails.
MISSING_FILE_SIZE = -1
#: Drop the cached stats snapshot from RAM after this many seconds without a request.
IDLE_EVICT = 300.0


@dataclass
class _Snapshot:
    """Aggregated database numbers at one ``PRAGMA data_version`` and UTC day."""

    version: int
    today: date
    series_total: int
    monitored: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    needs_match: int
    matching: int
    complete: int
    titles: dict[int, str]
    series_genres: list[tuple[int, list[str]]]
    added: list[dict]
    chapter_total: int
    by_state: dict[str, int]
    locked: int
    ignored: int
    missing: int
    available: int
    pages: int
    downloaded: int
    downloaded_by_series: dict[int, int]
    sites: list[dict]
    unknown_site_downloads: int
    size_total: int
    missing_files: int
    unmeasured_files: int
    largest_all: list[tuple[int, int]]  # (series_id, bytes), sorted largest first
    activity_by_day: dict[str, dict[str, int]]  # ISO date -> {"downloaded": n, "failed": n}


class _StatsCache:
    """Keeps the last database snapshot for one SQLite file until ``PRAGMA data_version`` moves."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._watch: sqlite3.Connection | None = None
        self._snap: _Snapshot | None = None
        self._last_access = 0.0
        self.builds = 0

    def _data_version(self) -> int:
        if self._watch is None:
            self._watch = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
            weakref.finalize(self, self._watch.close)
        return self._watch.execute("PRAGMA data_version").fetchall()[0][0]

    def get(self, lib, today: date) -> _Snapshot:
        with self._lock:
            self._last_access = time.monotonic()
            version = self._data_version()
            if self._snap is not None and self._snap.version == version and self._snap.today == today:
                return self._snap
            self._snap = None  # drop old snapshot before building a new one
            self._snap = _build_snapshot(lib, version, today)
            self.builds += 1
            return self._snap

    def evict_idle(self, max_idle: float = IDLE_EVICT) -> bool:
        with self._lock:
            if self._snap is not None and time.monotonic() - self._last_access >= max_idle:
                self._snap = None
                return True
            return False

    def close(self) -> None:
        with self._lock:
            if self._watch is not None:
                self._watch.close()
                self._watch = None
            self._snap = None


class _Measurer:
    """Scans downloaded CBZ files by directory in the background and saves ``Chapter.file_size``."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.full = False
        self.rerun_full = False
        self.done = 0
        self.total = 0
        self.measured_at: str | None = None
        self.finished = threading.Event()
        self.finished.set()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def trigger(self, lib, full: bool, wait_seconds: float) -> None:
        with self.lock:
            if self.running:
                if full and not self.full:
                    self.rerun_full = True
                ev = self.finished
                should_wait = full
            else:
                self.running = True
                self.full = full
                self.rerun_full = False
                self.done = 0
                self.total = 0
                self.stop_event.clear()
                self.finished.clear()
                ev = self.finished
                should_wait = True
                t = threading.Thread(target=self._run, args=(lib,), name="stats-measure", daemon=True)
                self.thread = t
                t.start()
        if should_wait and wait_seconds > 0:
            ev.wait(timeout=wait_seconds)

    def status(self) -> tuple[bool, int, int, str | None]:
        with self.lock:
            return self.running, self.done, self.total, self.measured_at

    def stop(self) -> None:
        self.stop_event.set()
        with self.lock:
            t = self.thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=5)

    def _run(self, lib) -> None:
        lib_stop = getattr(lib, "_stop", None)

        def stopped() -> bool:
            return self.stop_event.is_set() or (lib_stop is not None and lib_stop.is_set())

        try:
            while not stopped():
                with self.lock:
                    full = self.full
                    self.rerun_full = False
                    self.done = 0
                q = (
                    select(Chapter.id, Chapter.file_path, Chapter.file_size)
                    .where(Chapter.state == DownloadState.DOWNLOADED, Chapter.file_path.is_not(None))
                )
                if not full:
                    q = q.where(Chapter.file_size.is_(None))
                with lib.Session() as session:
                    rows = session.execute(q).all()
                with self.lock:
                    self.total = len(rows)
                if rows:
                    self._scan_and_save(lib, rows, stopped)
                if stopped():
                    break
                with self.lock:
                    self.measured_at = datetime.now(timezone.utc).isoformat()
                    if self.rerun_full:
                        self.full = True
                        continue
                    break
        except Exception:
            log.exception("Failed measuring library file sizes")
        finally:
            with self.lock:
                self.running = False
                self.finished.set()

    def _scan_and_save(self, lib, rows: list[tuple[int, str, int | None]], stopped) -> None:
        root = str(lib.settings.library_dir)
        by_dir: dict[str, list[tuple[int, str, str, int | None]]] = {}
        for cid, rel, old_size in rows:
            rel_dir, name = os.path.split(rel)
            by_dir.setdefault(rel_dir, []).append((cid, name, rel, old_size))

        pending: list[dict] = []
        done = 0
        last_flush = time.monotonic()

        stmt = (
            update(Chapter.__table__)
            .where(
                Chapter.id == bindparam("b_id"),
                Chapter.state == DownloadState.DOWNLOADED,
                Chapter.file_path == bindparam("b_path"),
            )
            .values(file_size=bindparam("b_size"))
        )

        def flush() -> None:
            nonlocal last_flush
            if not pending:
                return
            batch = pending.copy()
            pending.clear()
            with lib.Session.begin() as session:
                session.execute(stmt, batch)
            last_flush = time.monotonic()

        while by_dir:
            if stopped():
                break
            rel_dir, items = by_dir.popitem()
            folder = str(lib.settings.path(rel_dir)) if rel_dir else root
            wanted = {name for _, name, _, _ in items}
            found: dict[str, int] = {}
            dir_missing = False
            try:
                with os.scandir(folder) as it:
                    for entry in it:
                        if entry.name in wanted:
                            try:
                                found[entry.name] = entry.stat().st_size
                            except OSError:
                                pass
            except OSError:
                dir_missing = True

            for cid, name, rel, old_size in items:
                size = found.get(name)
                if size is None and not dir_missing:
                    try:
                        size = os.stat(lib.settings.path(rel)).st_size
                    except OSError:
                        size = MISSING_FILE_SIZE
                elif size is None:
                    size = MISSING_FILE_SIZE
                if size != old_size:
                    pending.append({"b_id": cid, "b_path": rel, "b_size": size})
                done += 1

            with self.lock:
                self.done = done
            if len(pending) >= MEASURE_BATCH or (pending and time.monotonic() - last_flush >= MEASURE_FLUSH_INTERVAL):
                flush()

        flush()


_registry_lock = threading.Lock()
_caches: dict[str, _StatsCache] = {}
_measurers: dict[str, _Measurer] = {}


def _cache_for(lib) -> _StatsCache:
    key = str(lib.settings.db_path)
    with _registry_lock:
        cache = _caches.get(key)
        if cache is None:
            cache = _caches[key] = _StatsCache(key)
        return cache


def _measurer_for(lib) -> _Measurer:
    key = str(lib.settings.db_path)
    with _registry_lock:
        m = _measurers.get(key)
        if m is None:
            m = _measurers[key] = _Measurer()
        return m


def evict_idle(max_idle: float = IDLE_EVICT) -> int:
    """Drop cached stats snapshots that have not been read recently."""
    with _registry_lock:
        caches = list(_caches.values())
    return sum(1 for c in caches if c.evict_idle(max_idle))


def close(lib) -> None:
    """Stop any background size measurement and close the cache watcher for ``lib``."""
    key = str(lib.settings.db_path)
    with _registry_lock:
        m = _measurers.pop(key, None)
        cache = _caches.pop(key, None)
    if m is not None:
        m.stop()
    if cache is not None:
        cache.close()


def _build_snapshot(lib, version: int, today: date) -> _Snapshot:
    max_since = today - timedelta(days=364)
    with lib.Session() as session:
        series_rows = session.execute(
            select(
                Series.id, Series.title, Series.status, Series.monitored,
                Series.series_type, Series.genres, Series.index_state,
                func.date(Series.added_at),
            )
        ).all()

        # Single pass over chapters for state counts, progress/missing/available,
        # pages, downloaded_from, and persisted file sizes.
        on_site = exists().where(ChapterRelease.chapter_id == Chapter.id, ChapterRelease.blocked.is_(False))
        is_dl = Chapter.state == DownloadState.DOWNLOADED
        has_release = case(
            (is_dl, 1),
            (Chapter.ignored.is_(True), 1),
            (Chapter.locked.is_(True), 1),
            (Chapter.state == DownloadState.SKIPPED, 1),
            (on_site, 1),
            else_=0,
        )
        dl_source = case((is_dl, Chapter.downloaded_from), else_=None)
        keys = (Chapter.series_id, Chapter.state, Chapter.locked, Chapter.ignored, has_release, dl_source)
        chapter_rows = session.execute(
            select(
                *keys,
                func.count(),
                func.coalesce(func.sum(case((is_dl, Chapter.page_count), else_=0)), 0),
                func.coalesce(func.sum(case((and_(is_dl, Chapter.file_size > 0), Chapter.file_size), else_=0)), 0),
                func.coalesce(func.sum(case((and_(is_dl, Chapter.file_size == MISSING_FILE_SIZE), 1), else_=0)), 0),
                func.coalesce(
                    func.sum(case((and_(is_dl, Chapter.file_size.is_(None), Chapter.file_path.is_not(None)), 1), else_=0)),
                    0,
                ),
            ).group_by(*keys)
        ).all()

        linked = dict(session.execute(
            select(SeriesSource.source, func.count())
            .where(SeriesSource.source_series_id.is_not(None))
            .group_by(SeriesSource.source)
        ).all())

        day = func.date(Event.at)
        activity_rows = session.execute(
            select(day, Event.kind, func.count())
            .where(
                Event.kind.in_(["downloaded", "failed"]),
                Event.at >= datetime.combine(max_since, datetime.min.time(), timezone.utc),
            )
            .group_by(day, Event.kind)
        ).all()

    titles: dict[int, str] = {}
    monitored: dict[int, bool] = {}
    by_status: Counter[str] = Counter()
    by_type: Counter[str] = Counter()
    added_counts: Counter[str] = Counter()
    series_genres: list[tuple[int, list[str]]] = []
    monitored_total = needs_match = matching = 0

    for sid, title, status, is_mon, stype, genres, idx_state, added_day in series_rows:
        titles[sid] = title
        monitored[sid] = bool(is_mon)
        if is_mon:
            monitored_total += 1
        by_status[status.value] += 1
        by_type[stype or "unknown"] += 1
        if idx_state == IndexState.REVIEW:
            needs_match += 1
        elif idx_state == IndexState.PENDING:
            matching += 1
        if genres:
            series_genres.append((sid, genres))
        if added_day:
            added_counts[added_day] += 1

    states: Counter[DownloadState] = Counter()
    downloaded_from: Counter[str | None] = Counter()
    size_by_series: Counter[int] = Counter()
    by_series: dict[int, dict[str, int]] = {}
    locked = ignored = pages = size_total = missing_files = unmeasured_files = 0

    for (sid, state, ch_locked, ch_ignored, released, src,
         n, row_pages, row_bytes, row_missing, row_unmeasured) in chapter_rows:
        states[state] += n
        if ch_locked:
            locked += n
        if ch_ignored:
            ignored += n
        if state == DownloadState.DOWNLOADED:
            pages += int(row_pages)
            downloaded_from[src] += n
            if row_bytes:
                b = int(row_bytes)
                size_total += b
                size_by_series[sid] += b
            missing_files += int(row_missing)
            unmeasured_files += int(row_unmeasured)

        c = by_series.get(sid)
        if c is None:
            c = by_series[sid] = {
                "chapter_count": 0, "downloaded_count": 0, "ignored_count": 0,
                "locked_count": 0, "unavailable_count": 0, "missing_count": 0,
            }
        c["chapter_count"] += n
        if state == DownloadState.DOWNLOADED:
            c["downloaded_count"] += n
        elif ch_ignored:
            c["ignored_count"] += n
        elif ch_locked or state == DownloadState.SKIPPED:
            c["locked_count"] += n
        elif not released:
            c["unavailable_count"] += n
        elif state == DownloadState.MISSING:
            c["missing_count"] += n

    complete = missing_monitored = available_total = 0
    downloaded_by_series: dict[int, int] = {}
    for sid, c in by_series.items():
        avail = c["chapter_count"] - c["ignored_count"] - c["locked_count"] - c["unavailable_count"]
        c["available_count"] = avail
        available_total += avail
        if filters.all_downloaded(c):
            complete += 1
        if monitored.get(sid):
            missing_monitored += c["missing_count"]
        if c["downloaded_count"]:
            downloaded_by_series[sid] = c["downloaded_count"]

    site_keys = sorted(set(linked) | {k for k in downloaded_from if k})
    sites = [{"source": k, "series": linked.get(k, 0), "downloaded": downloaded_from.get(k, 0)} for k in site_keys]
    largest_all = sorted(size_by_series.items(), key=lambda kv: kv[1], reverse=True)

    activity_by_day: dict[str, dict[str, int]] = {}
    for d, kind, n in activity_rows:
        if d:
            bucket = activity_by_day.setdefault(d, {"downloaded": 0, "failed": 0})
            bucket[kind] = n

    return _Snapshot(
        version=version,
        today=today,
        series_total=len(series_rows),
        monitored=monitored_total,
        by_status=dict(by_status),
        by_type=dict(by_type),
        needs_match=needs_match,
        matching=matching,
        complete=complete,
        titles=titles,
        series_genres=series_genres,
        added=[{"date": d, "count": n} for d, n in sorted(added_counts.items())],
        chapter_total=sum(states.values()),
        by_state={s.value: states.get(s, 0) for s in DownloadState},
        locked=locked,
        ignored=ignored,
        missing=missing_monitored,
        available=available_total,
        pages=pages,
        downloaded=states.get(DownloadState.DOWNLOADED, 0),
        downloaded_by_series=downloaded_by_series,
        sites=sites,
        unknown_site_downloads=downloaded_from.get(None, 0),
        size_total=size_total,
        missing_files=missing_files,
        unmeasured_files=unmeasured_files,
        largest_all=largest_all,
        activity_by_day=activity_by_day,
    )


def _disk(path: Path) -> dict | None:
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return {"total": usage.total, "used": usage.used, "free": usage.free}


def compute(lib, days: int = 30, refresh_sizes: bool = False, hidden: Collection[int] = ()) -> dict:
    """Library statistics. Totals count every series; titles and genres of ``hidden`` ones are left out."""
    now = datetime.now(timezone.utc)
    today = now.date()
    since = today - timedelta(days=days - 1)

    cache = _cache_for(lib)
    measurer = _measurer_for(lib)
    snap = cache.get(lib, today)

    if refresh_sizes:
        measurer.trigger(lib, full=True, wait_seconds=MEASURE_WAIT)
        snap = cache.get(lib, today)
    elif snap.unmeasured_files > 0:
        measurer.trigger(lib, full=False, wait_seconds=MEASURE_WAIT)
        snap = cache.get(lib, today)

    measuring, measured, to_measure, measured_at = measurer.status()
    if measured_at is None:
        measured_at = now.isoformat()

    hidden_set = set(hidden) if hidden else ()
    genres = Counter(g for sid, gs in snap.series_genres if sid not in hidden_set for g in gs)

    largest = []
    for sid, size in snap.largest_all:
        if sid in hidden_set:
            continue
        largest.append({
            "series_id": sid,
            "title": snap.titles.get(sid, "?"),
            "size": size,
            "chapters": snap.downloaded_by_series.get(sid, 0),
        })
        if len(largest) >= 10:
            break

    activity = []
    for i in range(days):
        d = (since + timedelta(days=i)).isoformat()
        bucket = snap.activity_by_day.get(d)
        activity.append({"date": d, "downloaded": bucket["downloaded"], "failed": bucket["failed"]}
                        if bucket else {"date": d, "downloaded": 0, "failed": 0})

    denom = snap.downloaded - snap.unmeasured_files if snap.unmeasured_files else snap.downloaded
    avg_chapter = snap.size_total // denom if denom > 0 else 0

    return {
        "series": {
            "total": snap.series_total,
            "monitored": snap.monitored,
            "by_status": snap.by_status,
            "by_type": snap.by_type,
            "needs_match": snap.needs_match,
            "matching": snap.matching,
            "complete": snap.complete,
        },
        "chapters": {
            "total": snap.chapter_total,
            "by_state": snap.by_state,
            "locked": snap.locked,
            "ignored": snap.ignored,
            # What Wanted > Missing lists: downloadable chapters of monitored series, not queued yet.
            "missing": snap.missing,
            # Chapters a complete library has: not locked, ignored or gone from every site.
            "available": snap.available,
            "pages": snap.pages,
        },
        "sites": snap.sites,
        "unknown_site_downloads": snap.unknown_site_downloads,
        "files": {
            "size": snap.size_total,
            "average_chapter": avg_chapter,
            "missing_files": snap.missing_files,
            "measured_at": measured_at,
            "measuring": measuring,
            "measured": measured,
            "to_measure": to_measure,
            "largest": largest,
        },
        "disk": _disk(lib.settings.library_dir),
        "activity": activity,
        "added": snap.added,
        "genres": [{"genre": g, "count": n} for g, n in genres.most_common(12)],
    }
