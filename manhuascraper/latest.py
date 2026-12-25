"""Latest releases (4.4.0): download every new chapter the download sites publish, not only the library's.

Each site with a latest-updates page or API (see :meth:`Source.latest`) is read on a schedule.
For every series in it:

* already in the library or the latest releases folder: nothing to add. Series in the latest
  folder are checked right away (the hourly check leaves them to the feeds); library series are
  checked by the normal monitor.
* new: matched on the metadata indexers the usual way (an id the site knows first, then the
  title). A confident match is added to the **latest releases folder** (``MANHUASCRAPER_LATEST``),
  monitored for new chapters only, with the chapters the feed showed queued. No match: nothing is
  downloaded (the indexer stays the source of truth) and the title is looked up again a week later.

Never downloaded: untranslated uploads and machine translations, novels, and "bulk uploads" (a
site putting a whole series online at once, more than ``latest_bulk_limit`` chapters in one
read): those are back catalogue, not new releases. Such a series is added as soon as the feed
shows it with a normal new chapter. Nothing is added while the folder's disk has less free space
than ``latest_min_free_gb``.

Every chapter is still downloaded once, from the best site (the normal download order).
"""

from __future__ import annotations

import logging
import shutil
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from . import sources
from .sources.http import discovery
from .config import LATEST_PREFIX
from .db import (
    Chapter,
    DownloadState,
    LatestFeed,
    LatestSeries,
    LatestState,
    Series,
    SeriesSource,
    utcnow,
)
from .importlists import kind_bucket
from .lists.base import NOVEL_KINDS
from .sources.base import LatestUpdate

if TYPE_CHECKING:
    from .service import Library

log = logging.getLogger(__name__)


def feed_series_ids():
    """Ids of the series the latest releases job added (a subquery), wherever their folder is now."""
    return select(LatestSeries.series_id).where(LatestSeries.state == LatestState.ADDED,
                                                LatestSeries.series_id.is_not(None))

#: The first read of a site goes this far back.
FIRST_WINDOW = timedelta(hours=24)
#: Each read starts this much before the newest update the last one saw (sites post late).
OVERLAP = timedelta(hours=1)
#: A title no indexer knew is looked up again after this long.
UNMATCHED_RETRY = timedelta(days=7)
#: How long after start-up the first scheduled read may run.
START_DELAY = 120.0
MIN_INTERVAL_MINUTES = 15
GB = 1024 ** 3


class LowSpace(Exception):
    """The latest releases folder's disk is below the free space floor."""


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def mangaupdates_id(value: str | None) -> str | None:
    """MangaUpdates ids as sites link them: new-style ``dvqp8cg`` (base 36) or the number itself.

    Small numbers are ids of MangaUpdates' old site, which mean another series today: left out.
    """
    v = (value or "").strip().rstrip("/").split("/")[-1].lower()
    if not v:
        return None
    if v.isdigit():
        return v if int(v) >= 1_000_000 else None
    try:
        return str(int(v, 36))
    except ValueError:
        return None


@dataclass
class Counts:
    seen: int = 0
    added: int = 0
    existing: int = 0
    unmatched: int = 0
    skipped: int = 0
    failed: int = 0
    queued: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


class LatestReleases:
    def __init__(self, library: "Library") -> None:
        self.lib = library
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.last_run: datetime | None = None
        self.next_run: datetime | None = None
        self._active: tuple[str, ...] = ()
        self._finished: dict[str, datetime] = {}
        self._matching = threading.Condition()
        self._adding: set[tuple[str, str]] = set()
        #: Why the last run stopped early (low space, folder missing ...), shown in the UI.
        self.paused: str | None = None
        self.last_counts: dict[str, int] = {}
        #: Progress of moving the latest folder into the library: {"done": n, "total": n} while it runs.
        self.moving: dict[str, int] | None = None

    # ------------------------------------------------------------ settings

    @property
    def settings(self):
        return self.lib.app_settings

    @property
    def separate(self) -> bool:
        """New series go to the separate latest folder (else into the library itself, 4.6.0)."""
        return self.lib.settings.latest_dir is not None and not self.settings.latest_into_library

    @property
    def folder(self) -> Path:
        """Where new series go."""
        return self.lib.settings.latest_dir if self.separate else self.lib.settings.library_dir

    def sites(self) -> list[str]:
        """Sites whose feeds are read: enabled, with a feed, not switched off for this feature."""
        available = sources.available()
        out = []
        for key in self.lib.enabled_sources():
            cls = available.get(key)
            if cls is None or not getattr(cls, "has_latest", False):
                continue
            if key in self.settings.latest_skip_sources:
                continue
            if cls.adult and not self.settings.latest_include_adult:
                continue
            out.append(key)
        return out

    def free_bytes(self) -> int | None:
        path = self.folder
        if path is None:
            return None
        while not path.exists() and path != path.parent:
            path = path.parent
        try:
            return shutil.disk_usage(path).free
        except OSError:
            return None

    def low_space(self) -> bool:
        free = self.free_bytes()
        return free is not None and free < self.settings.latest_min_free_gb * GB

    @property
    def interval(self) -> timedelta:
        return timedelta(minutes=max(MIN_INTERVAL_MINUTES, int(self.settings.latest_interval_minutes or 60)))

    # ------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        available = sources.available()
        with self.lib.Session() as session:
            feeds = {f.source: f for f in session.scalars(select(LatestFeed))}
            counts = dict(session.execute(select(LatestSeries.state, func.count()).group_by(LatestSeries.state)).all())
            in_folder = session.scalar(select(func.count()).select_from(Series)
                                       .where(Series.id.in_(feed_series_ids()))) or 0
            in_latest_folder = session.scalar(select(func.count()).select_from(Series)
                                              .where(Series.folder.like(LATEST_PREFIX + "%"))) or 0
        followed = set(self.sites())
        site_rows = []
        for key, cls in sorted(available.items(), key=lambda kv: kv[1].name.lower()):
            if not getattr(cls, "has_latest", False):
                continue
            f = feeds.get(key)
            site_rows.append({
                "key": key, "name": cls.name, "adult": cls.adult, "followed": key in followed,
                "enabled": key in self.lib.enabled_sources(),
                "last_run_at": _aware(f.last_run_at).isoformat() if f and f.last_run_at else None,
                "last_count": f.last_count if f else None, "last_error": f.last_error if f else None,
            })
        free = self.free_bytes()
        active = self._active
        return {
            "enabled": self.settings.latest_enabled,
            "folder": str(self.folder),
            "into_library": not self.separate,
            "has_latest_folder": self.lib.settings.latest_dir is not None,
            "series_in_latest_folder": in_latest_folder,
            "moving": self.moving,
            "free_bytes": free,
            "running": self._lock.locked(),
            "current": active[0] if active else None,
            "active": list(active),
            "paused": self.paused,
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "next_run": self.next_run.isoformat() if self.next_run and self.settings.latest_enabled else None,
            "last_counts": self.last_counts,
            "counts": {s.value: int(counts.get(s, 0)) for s in LatestState},
            "series_in_folder": in_folder,
            "sites": site_rows,
            "sites_without_feed": sorted(cls.name for cls in available.values() if not getattr(cls, "has_latest", False)),
        }

    def items(self, state: str | None = None, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        available = sources.available()
        with self.lib.Session() as session:
            q = select(LatestSeries)
            if state:
                q = q.where(LatestSeries.state == LatestState(state))
            total = session.scalar(select(func.count()).select_from(q.subquery())) or 0
            rows = session.scalars(q.order_by(LatestSeries.last_seen_at.desc(), LatestSeries.id.desc())
                                   .limit(limit).offset(offset)).all()
            out = [{
                "id": r.id, "source": r.source,
                "source_name": available[r.source].name if r.source in available else r.source,
                "source_series_id": r.source_series_id, "title": r.title, "url": r.url, "cover_url": r.cover_url,
                "state": r.state.value, "series_id": r.series_id, "note": r.note, "adult": bool(r.adult),
                "max_number": r.max_number,
                "first_seen_at": _aware(r.first_seen_at).isoformat() if r.first_seen_at else None,
                "last_seen_at": _aware(r.last_seen_at).isoformat() if r.last_seen_at else None,
            } for r in rows]
        return {"total": total, "items": out}

    # ------------------------------------------------------------ running

    def _due(self, key: str) -> datetime:
        finished = self._finished.get(key)
        return finished + self.interval if finished else utcnow()

    def run(self, only: list[str] | None = None, *, scheduled: bool = False) -> dict[str, int]:
        """Manual runs read each requested feed once. Scheduled feeds have independent clocks."""
        with self._lock:
            total = Counts()
            self.paused = None
            keys = [k for k in self.sites() if only is None or k in only]
            pending = {}
            try:
                if self.low_space():
                    raise LowSpace()
                with ThreadPoolExecutor(max_workers=max(1, len(keys)), thread_name_prefix="feed") as pool:
                    while True:
                        if self.lib._stop.is_set() or (scheduled and (not self.settings.latest_enabled or self.moving)):
                            keys = []
                        if keys:
                            for key in keys:
                                if key in pending.values() or (scheduled and self._due(key) > utcnow()):
                                    continue
                                pending[pool.submit(self.read_site, key)] = key
                        self._active = tuple(pending.values())
                        if not pending:
                            break
                        # A long feed must not delay the next check of a faster one.
                        due = [self._due(k) for k in keys if k not in self._active] if scheduled else []
                        self.next_run = min(due, default=None)
                        timeout = max(0, (self.next_run - utcnow()).total_seconds()) if due else None
                        completed, _ = wait(pending, timeout=timeout, return_when=FIRST_COMPLETED)
                        if not completed:
                            keys = self.sites() if self.moving is None else []
                            continue
                        done = completed.pop()
                        key = pending.pop(done)
                        self._finished[key] = utcnow()
                        try:
                            counts = done.result()
                        except LowSpace:
                            raise
                        except Exception as exc:
                            log.warning("Latest releases: reading %s failed: %s", key, exc)
                        else:
                            for k, v in counts.as_dict().items():
                                setattr(total, k, getattr(total, k) + v)
                        keys = self.sites() if scheduled else []
            except LowSpace:
                free = self.free_bytes() or 0
                self.paused = (f"Paused: {free / GB:,.0f} GB free, below the {self.settings.latest_min_free_gb:,} GB "
                               "you set. Nothing new is added until there is more room.")
                with self.lib.Session.begin() as session:
                    self.lib._event(session, "latest", self.paused, "warning")
            finally:
                self._active = ()
                self.last_run = utcnow()
                self.last_counts = total.as_dict()
            if total.added or total.queued:
                with self.lib.Session.begin() as session:
                    self.lib._event(session, "latest",
                                    f"Latest releases: {total.added} new series added, {total.queued} chapters queued",
                                    "info")
            return total.as_dict()

    def read_site(self, key: str) -> Counts:
        now = utcnow()
        with self.lib.Session() as session:
            feed = session.get(LatestFeed, key)
            until = _aware(feed.checked_until) if feed else None
        since = (until - OVERLAP) if until else now - FIRST_WINDOW
        since = max(since, now - FIRST_WINDOW * 3)  # after a long pause, don't dig up days of releases
        src = self.lib.source(key)
        counts = Counts()
        try:
            with discovery():
                updates = src.latest(since)
        except Exception as exc:
            self._save_feed(key, now, until, error=str(exc)[:500])
            raise
        newest = max((u.updated_at for u in updates if u.updated_at), default=None)
        for up in updates:
            if self.lib._stop.is_set():
                break
            counts.seen += 1
            try:
                state, queued = self.handle(key, up, since)
            except LowSpace:
                self._save_feed(key, now, until, count=counts.seen)
                raise
            except Exception as exc:
                log.warning("Latest releases: %s %s failed: %s", key, up.title, exc)
                self._mark(key, up, LatestState.FAILED, note=f"Failed, will try again: {exc}"[:500])
                state, queued = LatestState.FAILED, 0
            if state is not None:
                attr = state.value
                setattr(counts, attr, getattr(counts, attr) + 1)
            counts.queued += queued
        marks = [d for d in (until, newest) if d is not None]
        self._save_feed(key, now, max(marks) if marks else now, count=counts.seen)
        return counts

    def _save_feed(self, key: str, now: datetime, until: datetime | None, count: int | None = None,
                   error: str | None = None) -> None:
        with self.lib.Session.begin() as session:
            feed = session.get(LatestFeed, key)
            if feed is None:
                feed = LatestFeed(source=key)
                session.add(feed)
            feed.last_run_at, feed.last_error = now, error
            if until is not None and error is None:
                feed.checked_until = until
            if count is not None:
                feed.last_count = count

    def _mark(self, key: str, up: LatestUpdate, state: LatestState, series_id: int | None = None,
              note: str | None = None) -> None:
        with self.lib.Session.begin() as session:
            row = session.scalar(select(LatestSeries).where(LatestSeries.source == key,
                                                            LatestSeries.source_series_id == up.series_id))
            if row is None:
                return
            row.state, row.note, row.checked_at = state, note, utcnow()
            if series_id is not None:
                row.series_id = series_id

    # ------------------------------------------------------------ one series

    def handle(self, key: str, up: LatestUpdate, since: datetime) -> tuple[LatestState | None, int]:
        """Deal with one series from a feed. Returns (its state, or None when nothing changed; chapters queued)."""
        lib, now = self.lib, utcnow()
        with lib.Session.begin() as session:
            row = session.scalar(select(LatestSeries).where(LatestSeries.source == key,
                                                            LatestSeries.source_series_id == up.series_id))
            fresh = row is None
            if fresh:
                row = LatestSeries(source=key, source_series_id=up.series_id, title=up.title,
                                   state=LatestState.FAILED, first_seen_at=now)
                session.add(row)
            prev_max = row.max_number
            new_numbers = sorted(n for n in up.numbers if prev_max is None or n > prev_max)
            if up.numbers:
                row.max_number = max([*up.numbers, *([prev_max] if prev_max is not None else [])])
            row.title, row.last_seen_at = up.title or row.title, now
            row.url, row.cover_url = up.url or row.url, up.cover_url or row.cover_url
            if up.adult is not None:
                row.adult = up.adult
            state, series_id, checked = row.state, row.series_id, _aware(row.checked_at)
        if not fresh and up.numbers and not new_numbers and state != LatestState.FAILED:
            return None, 0  # feeds without dates repeat what they showed before

        # Already handled: in the library, or in the latest folder.
        if state in (LatestState.ADDED, LatestState.EXISTING) and series_id is not None:
            return None, self._refresh(series_id)
        if state == LatestState.UNMATCHED and checked and checked > now - UNMATCHED_RETRY:
            return None, 0

        if state == LatestState.FAILED and not new_numbers:
            new_numbers = sorted(up.numbers)
        if up.raw:
            return self._skip(key, up, "untranslated (raw) upload"), 0
        if up.machine_translated:
            return self._skip(key, up, "machine translation"), 0
        if up.adult and not self.settings.latest_include_adult:
            return self._skip(key, up, "18+"), 0
        with lib.Session() as session:
            linked = session.scalar(select(SeriesSource.series_id).where(
                SeriesSource.source == key, SeriesSource.source_series_id == up.series_id))
        if linked:
            self._mark(key, up, LatestState.EXISTING, linked, "already in the library")
            return LatestState.EXISTING, self._refresh(linked)
        bulk = self.settings.latest_bulk_limit
        if len(new_numbers) > bulk:
            return self._skip(key, up, f"bulk upload of {len(new_numbers)} chapters at once; "
                                       "added when it gets a normal new chapter"), 0

        found = self._find(up)
        if found is None:
            self._mark(key, up, LatestState.UNMATCHED, note="not found on a metadata indexer; nothing downloaded")
            return LatestState.UNMATCHED, 0
        ikey, indexer_id, kind = found
        if (kind or "").strip().lower() in NOVEL_KINDS:
            return self._skip(key, up, "a novel, not a comic"), 0
        kinds = self.settings.latest_kinds
        if kinds and kind_bucket(kind or up.kind) not in kinds:
            return self._skip(key, up, f"{kind or up.kind} is not followed"), 0
        # Serialize only competing additions of the same title. The second feed
        # must see the first feed's finished chapter list and ADDED record.
        identity = (ikey, str(indexer_id))
        with self._matching:
            self._matching.wait_for(lambda: identity not in self._adding)
            self._adding.add(identity)
        try:
            return self._add_match(key, up, since, new_numbers, *identity)
        finally:
            with self._matching:
                self._adding.remove(identity)
                self._matching.notify_all()

    def _add_match(self, key: str, up: LatestUpdate, since: datetime, new_numbers: list[float],
                   ikey: str, indexer_id: str) -> tuple[LatestState, int]:
        lib = self.lib
        with lib.Session() as session:
            existing = session.scalar(select(Series.id).where(Series.indexer == ikey,
                                                              Series.indexer_id == str(indexer_id)))
        if existing:
            self._mark(key, up, LatestState.EXISTING, existing, "already in the library")
            return LatestState.EXISTING, self._refresh(existing)
        if self.low_space():
            raise LowSpace()

        backfill = self.settings.latest_backfill
        sid = lib.add_series(str(indexer_id), monitor="all" if backfill else "future", indexer_key=ikey,
                             latest_site=up)
        queued = self._queue_new(sid, new_numbers, since if not up.numbers else None)
        if backfill:
            with lib.Session() as session:
                queued = session.scalar(select(func.count()).select_from(Chapter).where(
                    Chapter.series_id == sid, Chapter.state == DownloadState.QUEUED)) or 0
        self._mark(key, up, LatestState.ADDED, sid, f"added from {lib.source(key).name}")
        return LatestState.ADDED, queued

    def _skip(self, key: str, up: LatestUpdate, why: str) -> LatestState:
        self._mark(key, up, LatestState.SKIPPED, note=why)
        return LatestState.SKIPPED

    def _find(self, up: LatestUpdate) -> tuple[str, str, str | None] | None:
        """(indexer key, indexer id, type) for a feed series, or None."""
        keys = self.lib.indexer_keys(adult=up.adult)
        ids = {}
        for k, v in (up.ids or {}).items():
            if k == "mangaupdates":
                v = mangaupdates_id(v)
            if v:
                ids[k] = v
        try:
            found = self.lib.import_lists._find(up.title, list(up.alt_titles or []), ids, keys)
        except Exception as exc:
            if keys and ids.get(keys[0]):
                log.info("Latest releases: %s id %s failed (%s), trying the title", keys[0], ids[keys[0]], exc)
                ids.pop(keys[0])
                found = self.lib.import_lists._find(up.title, list(up.alt_titles or []), ids, keys)
            else:
                raise
        if found is None:
            return None
        key, indexer_id, kind, _why = found
        return key, indexer_id, kind

    def _queue_new(self, series_id: int, numbers: list[float], since: datetime | None) -> int:
        """Queue the chapters the feed showed as new (or, for feeds without numbers, those out since ``since``)."""
        wanted = set(numbers)
        with self.lib.Session.begin() as session:
            chapters = session.scalars(select(Chapter).where(Chapter.series_id == series_id,
                                                             Chapter.state == DownloadState.MISSING)).all()
            picked = [c for c in chapters if c.number in wanted
                      or (since is not None and c.published_at is not None and _aware(c.published_at) >= since)]
            if since is not None and not wanted and len(picked) > self.settings.latest_bulk_limit:
                picked = sorted(picked, key=lambda c: c.number)[-1:]  # a backlog, not new releases: the newest only
            for c in picked:
                c.state, c.queued_at, c.retry_at = DownloadState.QUEUED, utcnow(), None
        if picked:
            self.lib._wake_worker.set()
        return len(picked)

    def _refresh(self, series_id: int) -> int:
        """Check a series of the latest folder now (the library's own series wait for the normal check)."""
        with self.lib.Session() as session:
            s = session.get(Series, series_id)
            if s is None or not s.monitored:
                return 0
            if not session.scalar(select(func.count()).select_from(LatestSeries).where(
                    LatestSeries.series_id == series_id, LatestSeries.state == LatestState.ADDED)):
                return 0
            before = session.scalar(select(func.count()).select_from(Chapter).where(
                Chapter.series_id == series_id, Chapter.state == DownloadState.QUEUED)) or 0
        try:
            self.lib.refresh_series(series_id)
        except Exception as exc:
            log.info("Latest releases: checking series %s failed: %s", series_id, exc)
            return 0
        with self.lib.Session() as session:
            after = session.scalar(select(func.count()).select_from(Chapter).where(
                Chapter.series_id == series_id, Chapter.state == DownloadState.QUEUED)) or 0
        return max(0, after - before)

    # ------------------------------------------------------------ into the library

    def move_to_library(self) -> dict[str, int]:
        """Move every series of the separate latest folder into the library (4.6.0).

        Folders get a free name in the library; chapter files and covers move, the stored
        paths follow. Can be run again: it picks up what a download wrote meanwhile.
        """
        lib = self.lib
        moved = files = failed = 0
        with self._lock:  # no feed adds series meanwhile
            with lib.Session() as session:
                ids = list(session.scalars(select(Series.id).where(
                    Series.folder.like(LATEST_PREFIX + "%") | Series.id.in_(
                        select(Chapter.series_id).where(Chapter.file_path.like(LATEST_PREFIX + "%"))))
                    .order_by(Series.id)))
            self.moving = {"done": 0, "total": len(ids)}
            try:
                for sid in ids:
                    if lib._stop.is_set():
                        break
                    try:
                        files += self._move_series(sid)
                        moved += 1
                    except Exception as exc:
                        failed += 1
                        log.warning("Latest releases: moving series %s into the library failed: %s", sid, exc)
                    self.moving["done"] += 1
            finally:
                self.moving = None
        with lib.Session.begin() as session:
            lib._event(session, "latest", f"Moved {moved} series ({files} chapters) from the latest releases folder "
                                          f"into the library" + (f", {failed} failed" if failed else ""),
                       "warning" if failed else "success")
        return {"moved": moved, "files": files, "failed": failed}

    def _move_series(self, series_id: int) -> int:
        """Move one series. The files are copied with no database transaction open (a move across
        datasets copies, which takes a while), so downloads and checks are never locked out."""
        lib = self.lib
        n = 0
        with lib._series_lock(series_id):
            with lib.Session.begin() as session:  # short: pick the new folder, so new downloads go there
                s = session.get(Series, series_id)
                if s is None:
                    return 0
                old_dir = lib.settings.path(s.folder) if s.folder else None
                if s.folder and s.folder.startswith(LATEST_PREFIX):
                    s.folder = lib._unique_folder(session, s.file_title, False)
                new_dir = lib.settings.path(s.folder) if s.folder else lib.downloader.series_dir(s)
                files = [(ch.id, ch.file_path) for ch in s.chapters
                         if (ch.file_path or "").startswith(LATEST_PREFIX)]
            new_dir.mkdir(parents=True, exist_ok=True)
            paths: dict[int, str] = {}
            for cid, rel in files:
                src = lib.settings.path(rel)
                dst = new_dir / src.name
                if src.is_file():
                    if dst.exists() and dst != src:
                        dst = new_dir / f"{src.stem} ({cid}){src.suffix}"
                    shutil.move(str(src), str(dst))
                    n += 1
                elif not dst.is_file():
                    continue  # gone: leave the path, the normal file check deals with it
                paths[cid] = lib.settings.rel(dst)
            if paths:
                with lib.Session.begin() as session:
                    for ch in session.scalars(select(Chapter).where(Chapter.id.in_(list(paths)))):
                        if ch.file_path and ch.file_path.startswith(LATEST_PREFIX):
                            ch.file_path = paths[ch.id]
            if old_dir is not None and old_dir != new_dir and old_dir.is_dir():
                for cover in old_dir.glob("cover.*"):
                    if not (new_dir / cover.name).exists():
                        shutil.move(str(cover), str(new_dir / cover.name))
                lib._delete_series_files(old_dir, [])  # the sidecar, and the folder once empty
        lib.sidecars.mark(series_id)
        return n

    def move_in_background(self) -> bool:
        if self.moving is not None:
            return False
        self.moving = {"done": 0, "total": 0}  # shown at once; the run sets the real total
        threading.Thread(target=self.move_to_library, name="latest-move", daemon=True).start()
        return True

    # ------------------------------------------------------------ schedule

    def run_in_background(self, only: list[str] | None = None) -> bool:
        if self._lock.locked():
            return False

        def go() -> None:
            try:
                self.run(only)
            except Exception:
                log.exception("Latest releases run failed")

        threading.Thread(target=go, name="latest-now", daemon=True).start()
        return True

    def wake(self) -> None:
        self._wake.set()

    def loop(self) -> None:
        stop = self.lib._stop
        if self._wake.wait(timeout=START_DELAY):
            self._wake.clear()
        while not stop.is_set():
            if not self.settings.latest_enabled:
                self.next_run = None
                if self._wake.wait(timeout=600):
                    self._wake.clear()
                continue
            fallback = (self.last_run or utcnow()) + self.interval
            self.next_run = fallback if self.paused else min((self._due(k) for k in self.sites()), default=fallback)
            wait = (self.next_run - utcnow()).total_seconds()
            if wait > 0:
                if self._wake.wait(timeout=min(wait, 600)):
                    self._wake.clear()
                continue  # settings may have changed: recompute
            if stop.is_set():
                break
            try:
                self.run(scheduled=True)
            except Exception:
                log.exception("Latest releases error")
                self._wake.wait(timeout=60)
