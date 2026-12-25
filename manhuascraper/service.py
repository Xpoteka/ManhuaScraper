"""The running app: library operations, the download queue and the monitor.

A series comes from the metadata **indexer** (MangaUpdates by default): title,
authors, cover, description, status. The download **sites** only provide
chapter files. Each series links to one entry per site, found automatically
by title or set by hand, and every chapter remembers where each site has it
(a *release*). A chapter is downloaded from the first site in the preferred
order that has it, falling back to the next one.

One ``Library`` instance is shared by the web API and the background
threads:

* the **download workers** take queued chapters and turn them into CBZ
  files, several at a time: each site has its own limits (chapters at the
  same time, page images at the same time per chapter, images per second),
  editable in Settings;
* the **monitor** re-checks every monitored series on an interval: metadata
  from the indexer, chapter lists from every linked site, and queues new
  chapters (like Sonarr's RSS sync).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import exists, false, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from .sources.http import discovery
from .adult import is_adult
from . import chaptercheck, indexers, memory, sidecar, sources, stats, webhook
from . import folders as folder_picker
from .config import LATEST_PREFIX, Settings, root_of, root_prefix
from .db import (
    queue_order,
    Chapter,
    ChapterRelease,
    DownloadState,
    Event,
    ImportListItem,
    IndexState,
    Series,
    SeriesExtra,
    SeriesSource,
    make_sessionmaker,
    utcnow,
)
from .downloader import Downloader, chapter_filename, safe_name
from .extras import Extras
from .importlists import ImportLists
from .latest import LatestReleases, feed_series_ids
from .sidecar import Sidecars
from .indexers.base import Indexer, IndexerSeries, IndexerSummary
from .matching import AUTO_LINK, best_score, chapter_name, raw_score, search_terms
from .sources.base import ChapterInfo, LatestUpdate, SeriesDetails, SeriesSummary, Source, SourceError

log = logging.getLogger(__name__)


class MonitorMode:
    ALL = "all"  # download every existing chapter, then new ones
    FUTURE = "future"  # only chapters released after adding
    NONE = "none"  # index only, download nothing automatically


class Conflict(Exception):
    """The indexer entry is already used by another series in the library."""

    def __init__(self, series_id: int, title: str) -> None:
        super().__init__(f"Already in the library as {title}")
        self.series_id = series_id
        self.title = title


@dataclass
class AppSettings:
    """User-editable settings, stored as JSON in the data folder."""

    check_interval_minutes: int = 60
    retry_failed: bool = True
    max_retries: int = 3
    #: Preferred download sites, best first. Sites not listed come after, A to Z.
    source_order: list[str] = field(default_factory=lambda: ["mangahub", "asurascans"])
    #: How often to re-read metadata from the indexer, and to look again for
    #: a series on sites where it was not found.
    metadata_refresh_hours: int = 24
    #: Sites never used for searching or downloading.
    disabled_sources: list[str] = field(default_factory=list)
    #: Metadata indexers tried, in order, when the main one does not list a series.
    fallback_indexers: list[str] = field(default_factory=lambda: list(indexers.DEFAULT_FALLBACKS))
    #: API keys of the indexers that need one, by indexer key (PornhwaDB). Never sent to the browser.
    indexer_api_keys: dict[str, str] = field(default_factory=dict)
    #: Per-site download limits, e.g. ``{"mangahub": {"chapters": 3, "pages": 4,
    #: "images_per_second": 10}}``. Sites not listed use their own defaults.
    download_limits: dict[str, dict] = field(default_factory=dict)
    #: How often each import list (AniList, MyAnimeList ...) is read again for new series.
    import_lists_interval_hours: int = 6
    #: Show 18+ series, covers, search results and sites (see manhuascraper.adult).
    #: On by default, so nothing disappears after an update; hiding is one click.
    show_adult: bool = True
    #: Show the 18+ button in the header (4.10.0). Off: the switch stays out of sight,
    #: and three quick taps on the logo still switch 18+ content.
    adult_button: bool = True
    #: Look up artwork, characters, staff, tags and chapter names on AniList and MangaDex (2.2.0).
    extra_metadata: bool = True
    #: Keep a ``manhua.json`` in every series folder for reader apps (4.0.0, see manhuascraper.sidecar).
    write_sidecars: bool = True
    #: Connections: called after each download (4.0.0, see manhuascraper.webhook). Empty: off.
    webhook_url: str = ""
    #: Sent as ``Authorization: Bearer <secret>`` when set.
    webhook_secret: str = ""
    #: Latest releases (4.4.0, see manhuascraper.latest): add every new series the sites' latest-updates
    #: feeds show to the latest releases folder and download its new chapters.
    latest_enabled: bool = False
    #: How often each feed is read.
    latest_interval_minutes: int = 60
    #: Sites whose feed is not read (every enabled site with a feed is, by default).
    latest_skip_sources: list[str] = field(default_factory=list)
    #: Also 18+ series and the 18+ sites' feeds.
    latest_include_adult: bool = True
    #: Types to add (manga, manhwa, manhua, one-shot, other); empty = all of them.
    latest_kinds: list[str] = field(default_factory=list)
    #: More new chapters than this in one read is a site uploading a whole series: not added then.
    latest_bulk_limit: int = 5
    #: Also download the older chapters of a series when it is added from a feed.
    latest_backfill: bool = False
    #: Put series from the feeds in the library itself, not the separate latest folder (4.6.0).
    latest_into_library: bool = False
    #: Add nothing while the latest folder's disk has less free space than this.
    latest_min_free_gb: int = 2000
    #: When a chapter's first site has no free download slot, start it from the next site that has it
    #: and a free slot (4.9.0). Chapters pinned to a site still wait for that site.
    use_free_sites: bool = True
    #: Download all chapters of a series from the same site, the one it was downloaded from so far
    #: (4.9.0), so the series reads the same throughout. Different series still download from
    #: different sites at once. A chapter that site doesn't have comes from another one.
    one_site_per_series: bool = True
    #: More folders series can be kept in (4.8.0), like Sonarr's root folders: ``[{"id": 1, "path": "/manga2"}]``.
    #: The library (MANHUASCRAPER_LIBRARY) is always one, with id 0. Managed in Settings › Root folders.
    root_folders: list[dict] = field(default_factory=list)
    #: Where new series go: 0 for the library, else a root folder's id.
    default_root: int = 0
    #: 1 once the download limits saved by older versions were brought up to 4.9.0's defaults.
    limits_version: int = 0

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
    source: str | None = None
    series_id: int | None = None
    bytes: int = 0


#: Limits a user can set per site: (smallest, largest).
LIMIT_RANGES = {"chapters": (1, 10), "pages": (1, 16), "images_per_second": (0.5, 50.0)}
#: Series of the latest releases folder are checked by the normal monitor only this often (feeds do the rest).
LATEST_RECHECK_DAYS = 7
#: Queued chapters looked at to find one a site with a free slot can start (was 2,000 before 4.9.0).
CLAIM_WINDOW = 5000
#: Never run more download threads than this, whatever the settings add up to.
MAX_WORKERS = 24
#: How often idle sessions, caches, and freed C heap pages are reclaimed (seconds).
HOUSEKEEP_SECONDS = 60.0


class _WorkerWake:
    """Wake one idle download worker when a slot frees up, or all of them when work is queued."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._pending = 0
        self._broadcast = 0

    def epoch(self) -> int:
        with self._cond:
            return self._broadcast

    def set(self) -> None:
        with self._cond:
            self._broadcast += 1
            self._cond.notify_all()

    def wake_one(self) -> None:
        with self._cond:
            self._pending += 1
            self._cond.notify(1)

    def wait(self, seen_epoch: int, timeout: float | None = None) -> None:
        with self._cond:
            if self._broadcast != seen_epoch:
                return
            if self._pending > 0:
                self._pending -= 1
                return
            self._cond.wait(timeout=timeout)
            if self._broadcast == seen_epoch and self._pending > 0:
                self._pending -= 1


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _older_than(dt: datetime | None, hours: float) -> bool:
    dt = _aware(dt)
    return dt is None or dt < utcnow() - timedelta(hours=hours)


def _is_novel(r: IndexerSummary) -> bool:
    return "novel" in (r.type or "").lower()


class Library:
    def __init__(self, settings: Settings | None = None, indexer_key: str | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.settings.library_dir.mkdir(parents=True, exist_ok=True)
        self.Session = make_sessionmaker(str(self.settings.db_path))
        self.downloader = Downloader(self.settings.library_dir, self.settings.latest_dir, self.settings.extra_roots)
        self.app_settings_path = self.settings.data_dir / "settings.json"
        self.app_settings = AppSettings.load(self.app_settings_path)
        self._upgrade_download_limits()
        #: Where the container's mounts are listed (tests point it elsewhere), see manhuascraper.folders.
        self.mountinfo = os.environ.get("MANHUASCRAPER_MOUNTINFO") or "/proc/self/mountinfo"
        self._sync_roots()
        self.indexer_key = indexer_key or self.settings.indexer

        self._sources: dict[str, Source] = {}
        self._indexers: dict[str, Indexer] = {}
        self._registry_lock = threading.Lock()
        self._add_lock = threading.Lock()
        self._lookups: dict[str, ThreadPoolExecutor] = {}
        self._series_locks: dict[int, threading.Lock] = {}
        self._stop = threading.Event()
        self._wake_worker = _WorkerWake()
        self._wake_monitor = threading.Event()
        self._maintenance = threading.Condition()
        self._maintenance_ids: dict[int, None] = {}
        self._cover_sem = threading.Semaphore(2)
        self._cover_pending: set[tuple[int, bool]] = set()
        self._idle_hooks: list[Callable[[], Any]] = []
        self._monitor_only: list[int] | None = None  # Update Filtered: check just these series once
        self._last_full_run: datetime | None = None
        self._threads: list[threading.Thread] = []
        #: Chapters downloading right now, by chapter id.
        self.active: dict[int, Progress] = {}
        self._busy: Counter[str] = Counter()  # chapters downloading per site
        #: The site a series without downloads was started on, so its next chapters follow it.
        self._series_site: dict[int, str] = {}
        self._claim_lock = threading.Lock()
        self._workers_lock = threading.Lock()
        self._worker_count = 0
        self._finished: deque[tuple[float, int]] = deque(maxlen=5000)  # (time, bytes) per done chapter
        self.last_monitor_run: datetime | None = None
        self.next_monitor_run: datetime | None = None
        self.monitor_progress: tuple[int, int] | None = None
        self._retries: dict[int, int] = {}
        self.import_lists = ImportLists(self)
        self.latest = LatestReleases(self)
        self.extras = Extras(self)
        self.sidecars = Sidecars(self)

    # ------------------------------------------------------------ sources and indexer

    def source(self, key: str) -> Source:
        """One shared instance per source, so its rate limit applies to everything."""
        with self._registry_lock:
            if key not in self._sources:
                src = sources.get(key)
                lim = self.download_limits().get(key)
                if lim:
                    src.configure_downloads(lim["chapters"], lim["pages"], lim["images_per_second"])
                self._sources[key] = src
            return self._sources[key]

    def _upgrade_download_limits(self) -> None:
        """Forget saved limits that are only the old defaults (4.9.0).

        Saving Settings stored every site's limits, so the old defaults (3 chapters, 4 pages,
        10 images a second) were kept for good and the new ones never applied. Limits a user
        changed stay as they are.
        """
        if self.app_settings.limits_version >= 1:
            return
        old = {"chapters": 3, "pages": 4, "images_per_second": 10.0}
        self.app_settings.download_limits = {
            k: v for k, v in self.app_settings.download_limits.items()
            if not (isinstance(v, dict) and {f: v.get(f) for f in old} == old)}
        self.app_settings.limits_version = 1
        if self.app_settings_path.exists():
            self.app_settings.save(self.app_settings_path)

    def _drop_default_limits(self) -> None:
        """Keep only the limits that differ from a site's defaults, so better defaults still apply later."""
        avail = sources.available()
        kept = {}
        for key, lim in self.app_settings.download_limits.items():
            cls = avail.get(key)
            if cls is None or not isinstance(lim, dict):
                kept[key] = lim
                continue
            defaults = {"chapters": cls.download_chapters, "pages": cls.download_pages,
                        "images_per_second": cls.image_rate_limit}
            changed = {k: v for k, v in lim.items() if defaults.get(k) != v}
            if changed:
                kept[key] = changed
        self.app_settings.download_limits = kept

    def download_limits(self) -> dict[str, dict]:
        """Download limits of every installed site: the user's settings over the site's defaults."""
        out = {}
        for key, cls in sorted(sources.available().items()):
            lim = {"chapters": getattr(cls, "download_chapters", 1), "pages": getattr(cls, "download_pages", 1),
                   "images_per_second": getattr(cls, "image_rate_limit", 2.0)}
            for k, v in (self.app_settings.download_limits.get(key) or {}).items():
                if k in LIMIT_RANGES and isinstance(v, (int, float)):
                    lo, hi = LIMIT_RANGES[k]
                    lim[k] = type(lo)(min(hi, max(lo, v)))
            out[key] = lim
        return out

    @property
    def current(self) -> Progress | None:
        """The download that started first (the UI shows all of ``active``)."""
        items = list(self.active.values())
        return min(items, key=lambda p: p.started_at) if items else None

    @property
    def indexer(self) -> Indexer:
        """The main metadata indexer (MangaUpdates by default)."""
        return self.indexer_for(self.indexer_key)

    def indexer_for(self, key: str | None) -> Indexer:
        """One shared instance per indexer. ``None`` means the main one."""
        key = key or self.indexer_key
        with self._registry_lock:
            if key not in self._indexers:
                self._indexers[key] = indexers.get(key)
                self._indexers[key].api_key = self.indexer_api_key(key)
            return self._indexers[key]

    def indexer_api_key(self, key: str) -> str:
        """The user's API key for an indexer: from Settings, else ``MANHUASCRAPER_<KEY>_API_KEY``."""
        saved = (self.app_settings.indexer_api_keys.get(key) or "").strip()
        return saved or os.environ.get(f"MANHUASCRAPER_{key.upper()}_API_KEY", "").strip()

    def set_indexer_api_key(self, key: str, value: str, enable: bool = True) -> None:
        """Save (or, with an empty value, forget) an indexer's API key.

        With ``enable``, the first key for an indexer also turns that indexer on.
        """
        if key not in indexers.available():
            raise KeyError(key)
        value = value.strip()
        keys = dict(self.app_settings.indexer_api_keys)
        first = value and not self.indexer_api_key(key)
        if value:
            keys[key] = value
        else:
            keys.pop(key, None)
        fallbacks = list(self.app_settings.fallback_indexers)
        if enable and first and key != self.indexer_key and key not in fallbacks:
            fallbacks.append(key)
        self.save_app_settings(indexer_api_keys=keys, fallback_indexers=fallbacks)
        with self._registry_lock:
            if key in self._indexers:
                self._indexers[key].api_key = self.indexer_api_key(key)

    def indexer_keys(self, adult: bool | None = None) -> list[str]:
        """The main indexer, then the fallbacks that are installed and have the API key they need.

        ``adult`` says what the series being looked up is: 18+ only indexers
        are left out for a series that is not 18+, and come first among the
        fallbacks for one that is (they know those series best). ``None``:
        every indexer in the order of the settings.
        """
        available = indexers.available()
        fallbacks = [k for k in dict.fromkeys(self.app_settings.fallback_indexers)
                     if k in available and k != self.indexer_key
                     and (not available[k].needs_key or self.indexer_api_key(k))]
        if adult is False:
            fallbacks = [k for k in fallbacks if not available[k].adult_only]
        elif adult:
            fallbacks.sort(key=lambda k: not available[k].adult_only)
        return [k for k in [self.indexer_key, *fallbacks] if k in available]

    def enabled_sources(self) -> list[str]:
        return [k for k in sorted(sources.available()) if k not in self.app_settings.disabled_sources]

    def source_order(self, preferred: str | None = None, pinned: str | None = None) -> list[str]:
        """Enabled sites in the order to try them."""
        available = self.enabled_sources()
        order = [pinned, preferred, *self.app_settings.source_order, *sorted(available)]
        return [k for k in dict.fromkeys(order) if k and k in available]

    def _series_lock(self, series_id: int) -> threading.Lock:
        with self._registry_lock:
            return self._series_locks.setdefault(series_id, threading.Lock())

    def search(self, source_key: str, query: str, page: int = 1) -> list[SeriesSummary]:
        """Search one download site (also accepts a pasted link to any site)."""
        if query.startswith(("http://", "https://")):
            found = sources.find_for_url(query)
            if not found:
                return []
            src_tmp, sid = found
            src_tmp.close()
            src = self.source(src_tmp.key)
            d = src.get_series(sid)
            return [SeriesSummary(d.source, d.series_id, d.title, d.cover_url, d.url)]
        return self.source(source_key).search(query, page)

    def search_indexer(self, query: str, indexer_key: str | None = None) -> list[IndexerSummary]:
        """Search an indexer (the main one by default). A pasted link to any indexer returns that one series."""
        if query.startswith(("http://", "https://")):
            for key in dict.fromkeys([indexer_key or self.indexer_key, *self.indexer_keys()]):
                idx = self.indexer_for(key)
                iid = idx.id_from_url(query)
                if iid:
                    m = idx.get_series(iid)
                    return [IndexerSummary(m.indexer, m.indexer_id, m.title, m.cover_url, m.url, m.year, m.type,
                                           m.latest_chapter, m.alt_titles, m.description, m.adult)]
            return []
        return self.indexer_for(indexer_key).search(query)

    # ------------------------------------------------------------ events

    @staticmethod
    def _event(session: Session, kind: str, message: str, level: str = "info",
               series: Series | None = None, chapter: Chapter | None = None) -> None:
        session.add(Event(kind=kind, message=message, level=level,
                          series_id=series.id if series else None,
                          chapter_id=chapter.id if chapter else None))

    # ------------------------------------------------------------ adding

    def add_series(self, indexer_id: str | None = None, monitor: str = MonitorMode.ALL,
                   source: str | None = None, series_id: str | None = None,
                   indexer_key: str | None = None, latest_site: LatestUpdate | None = None,
                   root: int | None = None) -> int:
        """Add a series by its indexer id, or by a site entry (``source`` + ``series_id``).

        Returns the library id. Adding something that is already in the
        library returns the existing id. With ``latest_site`` (a series from a site's
        latest-updates feed, see :mod:`manhuascraper.latest`) it goes to the latest releases
        folder, linked to that site. ``root``: the root folder it goes to (default: Settings' default).
        """
        latest = latest_site is not None
        root = self._check_root(self.app_settings.default_root if root is None else root, fallback=root is None)
        if indexer_id:
            ikey = indexer_key or self.indexer_key
            with self.Session() as session:
                existing = session.scalar(select(Series.id).where(
                    Series.indexer == ikey, Series.indexer_id == str(indexer_id)))
            if existing:
                return existing
            meta = self.indexer_for(ikey).get_series(str(indexer_id))
            # Two feeds can discover the same title while metadata is in flight.
            with self._add_lock, self.Session.begin() as session:
                existing = session.scalar(select(Series.id).where(
                    Series.indexer == meta.indexer, Series.indexer_id == meta.indexer_id))
                if existing:
                    return existing
                series = Series(title=meta.title, library_title=meta.title, index_state=IndexState.LINKED)
                self._apply_metadata(series, meta)
                series.folder = self._unique_folder(session, meta.title, latest and self.latest.separate, root)
                series.monitored = monitor != MonitorMode.NONE
                if latest_site is not None:
                    series.links.append(SeriesSource(
                        source=latest_site.source, source_series_id=latest_site.series_id, title=latest_site.title,
                        url=latest_site.url, cover_url=latest_site.cover_url, score=1.0, last_searched_at=utcnow()))
                session.add(series)
                session.flush()
                sid = series.id
        elif source and series_id:
            with self.Session() as session:
                existing = session.scalar(select(SeriesSource.series_id).where(
                    SeriesSource.source == source, SeriesSource.source_series_id == series_id))
            if existing:
                return existing
            details = self.source(source).get_series(series_id)
            with self._add_lock, self.Session.begin() as session:
                series = Series(title=details.title, library_title=details.title, index_state=IndexState.PENDING)
                self._apply_site_metadata(series, details)
                series.folder = self._unique_folder(session, details.title, latest and self.latest.separate, root)
                series.monitored = monitor != MonitorMode.NONE
                series.links.append(SeriesSource(
                    source=source, source_series_id=series_id, title=details.title, url=details.url,
                    cover_url=details.cover_url, manual=True, last_searched_at=utcnow()))
                session.add(series)
                session.flush()
                sid = series.id
        else:
            raise ValueError("Give an indexer id, or a site and its series id")

        self.refresh_series(sid, queue_new=monitor == MonitorMode.ALL, search_sources=True)
        with self.Session.begin() as session:
            series = session.get(Series, sid)
            n = len(series.chapters)
            queued = sum(1 for c in series.chapters if c.state == DownloadState.QUEUED)
            sites = ", ".join(sorted(sources.available()[lk.source].name for lk in series.links
                                     if lk.source_series_id and lk.source in sources.available())) or "no site yet"
            where = " to the latest releases" if latest else ""
            self._event(session, "added", f"Added {series.title}{where}: {n} chapters on {sites}, {queued} queued",
                        "success", series)
        self._save_cover_async(sid)
        self._wake_worker.set()
        return sid

    def _unique_folder(self, session: Session, title: str, latest: bool = False, root: int = 0) -> str:
        """A free folder name in the library, root folder ``root`` or, with ``latest``, the latest releases folder."""
        prefix = LATEST_PREFIX if latest else root_prefix(root)
        base = safe_name(title)
        name, n = prefix + base, 2
        # Skip names used by another series, or folders already on disk
        # (another tool's files must never mix with ours).
        while (session.scalar(select(Series.id).where(Series.folder == name))
               or self.settings.path(name).exists()):
            name = f"{prefix}{base} ({n})"
            n += 1
        return name

    @staticmethod
    def _apply_metadata(series: Series, meta: IndexerSeries) -> None:
        series.indexer, series.indexer_id = meta.indexer, meta.indexer_id
        series.title = meta.title
        series.url = meta.url
        series.cover_url = meta.cover_url or series.cover_url
        series.description = meta.description
        series.authors = meta.authors
        series.artists = meta.artists
        series.genres = meta.genres
        series.alt_titles = meta.alt_titles
        series.tags = meta.tags
        series.rating = meta.rating
        series.publishers = meta.publishers
        series.related = meta.related
        series.status = meta.status
        series.series_type = meta.type
        series.year = meta.year
        series.latest_chapter = meta.latest_chapter
        if not series.adult_manual:
            series.adult = is_adult(meta.genres, meta.adult)
        series.metadata_at = utcnow()

    @staticmethod
    def _apply_site_metadata(series: Series, d: SeriesDetails) -> None:
        """Without an indexer link, a site is the best metadata there is."""
        series.title = d.title
        series.cover_url = d.cover_url or series.cover_url
        series.description = d.description
        series.authors = d.authors
        series.artists = d.artists
        series.genres = d.genres
        series.alt_titles = d.alt_titles
        series.status = d.status
        if not series.adult_manual:
            series.adult = is_adult(d.genres, d.adult)

    # ------------------------------------------------------------ covers

    def _save_cover_async(self, series_id: int, replace: bool = False) -> None:
        key = (series_id, replace)
        with self._registry_lock:
            if key in self._cover_pending:
                return
            self._cover_pending.add(key)

        def run() -> None:
            try:
                with self._cover_sem:
                    self.save_cover(series_id, replace)
            except Exception:
                log.exception("Cover download failed")
            finally:
                with self._registry_lock:
                    self._cover_pending.discard(key)

        threading.Thread(target=run, name=f"cover-{series_id}", daemon=True).start()

    def save_cover(self, series_id: int, replace: bool = True) -> Path | None:
        with self.Session() as session:
            series = session.get(Series, series_id)
            if series is None or (not replace and self.cover_path(series)):
                return None
            if series.index_state == IndexState.LINKED:
                fetcher = self.indexer_for(series.indexer)
            else:
                link = next((lk for lk in series.links if lk.source_series_id and lk.source in sources.available()),
                            None)
                if link is None:
                    return None
                fetcher = self.source(link.source)
            return self.downloader.save_cover(fetcher, series)

    def cover_path(self, series: Series) -> Path | None:
        folder = self.downloader.series_dir(series)
        return next(iter(sorted(folder.glob("cover.*"))), None) if folder.exists() else None

    # ------------------------------------------------------------ matching

    def match_indexer(self, title: str, alt_titles: list[str], indexer_key: str | None = None
                      ) -> tuple[IndexerSummary | None, float, bool]:
        """Find a series on an indexer (the main one by default). Returns (best, score, confident)."""
        idx = self.indexer_for(indexer_key)
        names = [title, *alt_titles]
        scored: dict[str, tuple[float, IndexerSummary]] = {}
        for term in search_terms(title, alt_titles, limit=1):
            for r in idx.search(term):
                if _is_novel(r):
                    continue
                score = best_score(names, [r.title, *r.alt_titles])
                if score > scored.get(r.indexer_id, (-1.0, r))[0]:
                    scored[r.indexer_id] = (score, r)
            if any(sc >= AUTO_LINK for sc, _ in scored.values()):
                break
        if not scored:
            return None, 0.0, False
        ranked = sorted(scored.values(), key=lambda x: (x[0], (x[1].type or "") in ("Manhua", "Manhwa")),
                        reverse=True)
        score, best = ranked[0]
        tied = [r for sc, r in ranked[1:] if sc >= score - 1e-6]
        confident = score >= AUTO_LINK and not tied
        if score >= AUTO_LINK and tied:
            # Several entries with the same name: one comic beats a light novel etc.
            comics = [r for r in [best, *tied] if (r.type or "") in ("Manhua", "Manhwa", "Manga")]
            if len(comics) > 1:
                # Then the one whose name matches exactly, tags like "(Team Argo)" included.
                exact = {r.indexer_id: raw_score(names, [r.title, *r.alt_titles]) for r in comics}
                top = max(exact.values())
                comics = [r for r in comics if exact[r.indexer_id] == top] if top >= 0.999 else comics
            if len(comics) == 1:
                best, confident = comics[0], True
        return best, score, confident

    def _lookup_pool(self, key: str) -> ThreadPoolExecutor:
        """One worker per site, shared by all feeds and the library monitor."""
        with self._registry_lock:
            if key not in self._lookups:
                self._lookups[key] = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"lookup-{key}")
            return self._lookups[key]

    def match_source(self, src: Source, title: str, alt_titles: list[str]) -> tuple[SeriesSummary | None, float]:
        """Best search hit on a site for a series. Returns (summary or None, score)."""
        names = [title, *alt_titles]
        best: SeriesSummary | None = None
        best_sc = 0.0
        for term in search_terms(title, alt_titles):
            for r in src.search(term):
                sc = best_score(names, [r.title])
                if sc > best_sc:
                    best, best_sc = r, sc
            if best_sc >= AUTO_LINK:
                break
        return best, best_sc

    def _try_link_indexer(self, series_id: int) -> None:
        """Match a series on the main indexer, else on a fallback one, else ask the user.

        A fallback indexer is only used when the main one has no good
        candidate at all: a close call on the main indexer (two entries with
        the same name, or one already in the library) is left to the user.
        """
        with self.Session() as session:
            s = session.get(Series, series_id)
            names = [lk.title for lk in s.links if lk.title]
            title, alts = s.title, list(dict.fromkeys([*s.alt_titles, *names]))
            was_review = s.index_state == IndexState.REVIEW
            adult = bool(s.adult)
        best, score, confident = self.match_indexer(title, alts)
        found_by = self.indexer_key
        if best is None or score < AUTO_LINK:
            # An 18+ only indexer is asked about 18+ series only, and before the others.
            for key in self.indexer_keys(adult=adult)[1:]:
                try:
                    hit, sc, conf = self.match_indexer(title, alts, key)
                except Exception as exc:
                    log.warning("%s search failed for series %s: %s", key, series_id, exc)
                    continue
                if hit is not None and conf:
                    best, score, confident, found_by = hit, sc, conf, key
                    break
        with self.Session.begin() as session:
            s = session.get(Series, series_id)
            other = None
            if best is not None:
                other = session.scalar(select(Series).where(Series.indexer == best.indexer,
                                                            Series.indexer_id == best.indexer_id,
                                                            Series.id != series_id))
            if best is None or not confident or other is not None:
                s.index_state = IndexState.REVIEW
                s.metadata_at = utcnow()  # look again after metadata_refresh_hours
                if not was_review:
                    why = ("no match" if best is None else
                           f"it is the same as {other.title}, which is already in the library" if other else
                           f"best guess {best.title} ({score:.0%})")
                    self._event(session, "review", f"{s.title}: pick the right {self.indexer.name} entry ({why})",
                                "warning", s)
                return
        self.link_indexer(series_id, best.indexer_id, event_note=f"matched automatically ({score:.0%})",
                          indexer_key=found_by)

    def link_indexer(self, series_id: int, indexer_id: str, event_note: str = "",
                     indexer_key: str | None = None) -> None:
        """Link a series to an indexer entry (main indexer by default) and take its metadata."""
        idx = self.indexer_for(indexer_key)
        with self.Session() as session:
            other = session.scalar(select(Series).where(Series.indexer == idx.key,
                                                        Series.indexer_id == str(indexer_id),
                                                        Series.id != series_id))
            if other is not None:
                raise Conflict(other.id, other.title)
        meta = idx.get_series(str(indexer_id))
        with self.Session.begin() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            s.library_title = s.library_title or s.title
            self._apply_metadata(s, meta)
            s.index_state = IndexState.LINKED
            extra = session.get(SeriesExtra, series_id)
            if extra is not None and not extra.manual:
                session.delete(extra)  # found for the old entry: look again
            self._event(session, "linked", f"Linked {s.library_title} to {idx.name}: {meta.title}"
                        + (f" ({event_note})" if event_note else ""), "info", s)
        # A hand-picked entry brings its cover; an automatic match keeps a cover already on disk.
        self._save_cover_async(series_id, replace=not event_note.startswith("matched automatically"))
        self.sidecars.mark(series_id)

    def unlink_indexer(self, series_id: int) -> None:
        """Use no indexer for this series: its details come from its download site from now on."""
        with self.Session.begin() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            s.indexer = s.indexer_id = s.url = None
            s.latest_chapter = None
            s.index_state = IndexState.NONE
            self._event(session, "linked", f"{s.title}: details now come from its download site", "info", s)
        self.sidecars.mark(series_id)
        try:
            self.refresh_series(series_id, force_metadata=True)
        except Exception as exc:
            log.warning("Refresh after unlinking series %s failed: %s", series_id, exc)

    # ------------------------------------------------------------ refreshing

    def refresh_series(self, series_id: int, queue_new: bool | None = None, search_sources: bool = False,
                       force_metadata: bool = False) -> int:
        """Re-index one series from the indexer and every site. Returns the new chapter count.

        New chapters are queued when the series is monitored (or when
        ``queue_new`` says so).
        """
        with self._series_lock(series_id):
            return self._refresh_series(series_id, queue_new, search_sources, force_metadata)

    def _refresh_series(self, series_id: int, queue_new: bool | None, search_sources: bool,
                        force_metadata: bool, *, linked_only: bool = False, maintenance: bool = False) -> int:
        hours = self.app_settings.metadata_refresh_hours
        with self.Session() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            state, ikey, iid, meta_at = s.index_state, s.indexer, s.indexer_id, s.metadata_at

        # 1. Metadata from the indexer. Series waiting for a hand-picked match
        # are looked up again now and then, a fallback indexer may know them.
        metadata_updated = False
        due = not maintenance and (force_metadata or _older_than(meta_at, hours))
        if (state == IndexState.PENDING and not maintenance) or (state == IndexState.REVIEW and due):
            try:
                self._try_link_indexer(series_id)
            except Exception as exc:
                log.warning("Indexer match failed for series %s: %s", series_id, exc)
        elif state == IndexState.LINKED and due:
            try:
                meta = self.indexer_for(ikey).get_series(iid)
                with self.Session.begin() as session:
                    self._apply_metadata(session.get(Series, series_id), meta)
                metadata_updated = True
            except Exception as exc:
                log.warning("Metadata refresh failed for series %s: %s", series_id, exc)

        # 1b. Artwork, cast, tags and chapter names (AniList, MangaDex), when due. In the
        # background when someone waits for this refresh (adding a series, Refresh in the UI).
        if not linked_only and self.app_settings.extra_metadata:
            if search_sources or force_metadata:
                self.extras.refresh_async(series_id, force=force_metadata)
            else:
                try:
                    self.extras.refresh(series_id)
                except Exception as exc:
                    log.warning("Extra metadata failed for series %s: %s", series_id, exc)

        # 2. Find the series on sites it is not linked to yet.
        with self.Session() as session:
            s = session.get(Series, series_id)
            title, alts, adult = s.title, list(s.alt_titles or []), bool(s.adult)
            links = {lk.source: (lk.source_series_id, lk.manual, lk.last_searched_at) for lk in s.links}
        available = sources.available()

        @discovery()
        def search(key):
            return self.match_source(self.source(key), title, alts)

        @discovery()
        def chapters(key, ssid):
            return self.source(key).get_series(ssid)

        searches = {}
        reads = {}
        new_link = False
        for key in self.enabled_sources():
            sid_, manual, searched = links.get(key, (None, False, None))
            if sid_:
                if not maintenance:
                    reads[key] = (sid_, self._lookup_pool(key).submit(chapters, key, sid_))
                continue
            if manual or linked_only:
                continue
            if available[key].adult and not adult:
                continue  # 18+ sites are only searched for 18+ series (a link can still be set by hand)
            if not (search_sources or force_metadata or _older_than(searched, hours)):
                continue
            searches[key] = self._lookup_pool(key).submit(search, key)

        for key, future in searches.items():
            try:
                hit, score = future.result()
            except Exception as exc:
                log.warning("Searching %s for %s failed: %s", key, title, exc)
                continue
            with self.Session.begin() as session:
                link = session.scalar(select(SeriesSource).where(SeriesSource.series_id == series_id,
                                                                 SeriesSource.source == key))
                if link is None:
                    link = SeriesSource(series_id=series_id, source=key)
                    session.add(link)
                if link.manual or link.source_series_id:
                    continue  # changed by hand meanwhile
                link.last_searched_at = utcnow()
                link.score = score
                if hit is not None and score >= AUTO_LINK:
                    link.source_series_id, link.title = hit.series_id, hit.title
                    link.url, link.cover_url = hit.url, hit.cover_url
                    new_link = True

        if maintenance and not new_link:
            return 0

        # 3. Chapter lists from every linked site.
        with self.Session() as session:
            s = session.get(Series, series_id)
            enabled = self.enabled_sources()
            linked = [(lk.source, lk.source_series_id) for lk in s.links
                      if lk.source_series_id and lk.source in enabled]
        fetched: dict[str, SeriesDetails] = {}
        errors: dict[str, str] = {}
        for key, ssid in linked:
            if key not in reads or reads[key][0] != ssid:
                reads[key] = (ssid, self._lookup_pool(key).submit(chapters, key, ssid))
        for key, ssid in linked:
            try:
                fetched[key] = reads[key][1].result()
            except Exception as exc:
                log.warning("%s: could not read %s: %s", key, ssid, exc)
                errors[key] = str(exc)[:500]

        # 4. Merge them into one chapter list.
        with self.Session.begin() as session:
            s = session.scalar(select(Series).where(Series.id == series_id).options(
                selectinload(Series.links),
                selectinload(Series.chapters).selectinload(Chapter.releases),
            ))
            for lk in s.links:
                if lk.source in fetched:
                    lk.last_checked_at, lk.error = utcnow(), None
                    lk.title = fetched[lk.source].title
                    lk.url = fetched[lk.source].url or lk.url
                elif lk.source in errors:
                    lk.error = errors[lk.source]
            if s.index_state != IndexState.LINKED and fetched:
                first = next(k for k in self.source_order(s.preferred_source) + list(fetched) if k in fetched)
                self._apply_site_metadata(s, fetched[first])
                metadata_updated = True
            new, unlocked = self._merge_chapters(session, s, fetched)
            s.last_checked_at = utcnow()
            if queue_new if queue_new is not None else s.monitored:
                for ch in new + unlocked:
                    if ch.state == DownloadState.MISSING:
                        ch.state, ch.queued_at, ch.retry_at = DownloadState.QUEUED, utcnow(), None
            if new and queue_new is None:
                nums = ", ".join(f"{c.number:g}" for c in new[:10]) + ("..." if len(new) > 10 else "")
                self._event(session, "refreshed", f"{s.title}: {len(new)} new chapter(s) ({nums})", "info", s)
            count = len(new)
            wake = any(c.state == DownloadState.QUEUED for c in new + unlocked)
        if metadata_updated:
            self.sidecars.mark(series_id)
        if wake:
            self._wake_worker.set()
        if linked and not fetched:
            raise SourceError("; ".join(f"{k}: {v}" for k, v in errors.items()))
        return count

    def _merge_chapters(self, session: Session, s: Series, fetched: dict[str, SeriesDetails]
                        ) -> tuple[list[Chapter], list[Chapter]]:
        by_number = {c.number: c for c in s.chapters}
        current = {lk.source: lk.source_series_id for lk in s.links}
        new: list[Chapter] = []
        # Releases from a site entry the series is no longer linked to go.
        for ch in s.chapters:
            for rel in list(ch.releases):
                if not rel.manual and not rel.blocked and current.get(rel.source) != rel.source_series_id:
                    ch.releases.remove(rel)
        # Sites only supply files: a chapter only one site lists, far past what the
        # indexer and the other sites know, is not added (see chaptercheck).
        verdict = self._chapter_verdict(s, fetched)
        for key, details in fetched.items():
            seen: set[float] = set()
            for info in details.chapters:
                if info.number in seen:
                    continue  # sites sometimes list a chapter twice
                seen.add(info.number)
                ch = by_number.get(info.number)
                if verdict.rejects(key, info.number) and not (
                        ch is not None and any(r.source == key and r.manual for r in ch.releases)):
                    continue
                if ch is None:
                    ch = Chapter(number=info.number, state=DownloadState.MISSING, locked=False, ignored=False)
                    s.chapters.append(ch)
                    by_number[info.number] = ch
                    new.append(ch)
                rel = next((r for r in ch.releases if r.source == key), None)
                if rel is None:
                    rel = ChapterRelease(source=key, manual=False, blocked=False)
                    ch.releases.append(rel)
                elif rel.manual or rel.blocked:
                    continue
                rel.source_series_id = details.series_id
                rel.source_chapter_id = info.chapter_id
                rel.number = info.number
                rel.title = info.title
                rel.url = info.url
                rel.published_at = info.published_at
                rel.locked = info.locked
                rel.free_at = info.free_at if info.locked else None
        dropped, _kept = self._apply_chapter_check(session, s, verdict)
        if dropped:
            self._event(session, "unconfirmed", f"{s.title}: removed {len(dropped)} chapter(s) only a suspect "
                        f"site lists ({_numbers(dropped)})", "warning", s)
        unlocked: list[Chapter] = []
        order = self.source_order(s.preferred_source)
        for ch in s.chapters:
            if self._update_chapter_from_releases(ch, order):
                unlocked.append(ch)
        session.flush()
        return new, unlocked

    # ------------------------------------------------------------ chapter check

    def _chapter_verdict(self, s: Series, fetched: dict[str, SeriesDetails] | None = None
                         ) -> chaptercheck.Verdict:
        """Judge each site's chapter list against the indexer and the other sites."""
        fetched = fetched or {}
        lists: dict[str, set[float]] = {}
        for ch in s.chapters:
            for rel in ch.releases:
                if not rel.blocked and rel.source not in fetched:
                    lists.setdefault(rel.source, set()).add(ch.number)
        for key, details in fetched.items():
            lists[key] = {c.number for c in details.chapters}
        available = sources.available()
        network = {k: available[k].network for k in lists if k in available and available[k].network}
        # A site linked by hand is the user's choice, not the site's: it is trusted too.
        trusted = {lk.source for lk in s.links if lk.source_series_id and (lk.trusted or lk.manual)}
        verdict = chaptercheck.check(s.latest_chapter, lists, network, trusted)
        if verdict.confirmed is not None:
            # A site found suspect on its full list stays suspect while only part of that list is
            # in the database (its downloaded extras, say), until a refresh reads it again.
            for lk in s.links:
                if (lk.warning and not lk.trusted and lk.source not in fetched and lk.source in lists
                        and lk.source not in verdict.suspect):
                    verdict.suspect[lk.source] = max(lists[lk.source])
        return verdict

    def _apply_chapter_check(self, session: Session, s: Series, verdict: chaptercheck.Verdict,
                             delete_files: bool = False, dry_run: bool = False, fresh: bool = True
                             ) -> tuple[list[float], list[float]]:
        """Drop the releases the verdict rejects, and the chapters left without a site.

        Returns (chapters removed, downloaded chapters kept). A downloaded
        chapter only goes with ``delete_files``, together with its file; one
        that is downloading right now is left alone. Releases picked by hand
        stay. Each suspect site gets a warning on its link; with ``fresh``
        (every site's list was just read) the other links lose theirs.
        """
        dropped: list[float] = []
        kept: list[float] = []
        for ch in list(s.chapters):
            bad = [r for r in ch.releases if not r.manual and not r.blocked and verdict.rejects(r.source, ch.number)]
            if not bad:
                continue
            left = [r for r in ch.releases if not r.blocked and r not in bad]
            if left:  # another site has this chapter: it stays, only the suspect copy goes
                if not dry_run:
                    for rel in bad:
                        ch.releases.remove(rel)
                continue
            if ch.state == DownloadState.DOWNLOADING:
                continue  # the next check takes it
            downloaded = ch.state == DownloadState.DOWNLOADED or bool(ch.file_path)
            if downloaded and not delete_files:
                kept.append(ch.number)
                continue
            dropped.append(ch.number)
            if dry_run:
                continue
            if downloaded:
                path = self._library_file(ch.file_path)
                if path:
                    path.unlink()
            s.chapters.remove(ch)
        if dropped and not dry_run:
            self.sidecars.mark(s.id)
        if not dry_run:
            name = None
            try:
                name = self.indexer_for(s.indexer).name if s.indexer else None
            except Exception:
                pass
            for lk in s.links:
                warning = verdict.warning(lk.source, name, s.latest_chapter) if lk.source_series_id else None
                if warning and not lk.warning:
                    site = sources.available().get(lk.source)
                    self._event(session, "unconfirmed", f"{s.title}: {site.name if site else lk.source} "
                                + warning[0].lower() + warning[1:], "warning", s)
                if fresh or (warning and not lk.warning):
                    lk.warning = warning
            session.flush()
        return dropped, kept

    def check_chapters(self, series_ids: list[int] | None = None, delete_files: bool = False,
                       dry_run: bool = True) -> dict:
        """Run the chapter check over the library as it is in the database, without asking any site.

        Finds chapters that only a suspect site lists (see chaptercheck). With
        ``dry_run`` (the default) nothing changes; otherwise they are removed,
        and downloaded ones too (with their files) when ``delete_files``.
        """
        report: list[dict] = []
        with self.Session() as session:
            ids = series_ids or list(session.scalars(select(Series.id).order_by(Series.id)))
        for sid in ids:
            with self._series_lock(sid), self.Session.begin() as session:
                s = session.get(Series, sid)
                if s is None:
                    continue
                verdict = self._chapter_verdict(s)
                if not verdict.suspect:
                    continue
                dropped, kept = self._apply_chapter_check(session, s, verdict, delete_files, dry_run, fresh=False)
                if not dropped and not kept:
                    continue
                report.append({
                    "id": s.id, "title": s.title, "latest_chapter": s.latest_chapter,
                    "confirmed": verdict.confirmed, "suspect": verdict.suspect,
                    "removed": dropped, "kept_downloaded": kept,
                })
                if not dry_run and (dropped or kept):
                    self._event(session, "unconfirmed",
                                f"{s.title}: chapter check removed {len(dropped)} chapter(s)"
                                + (f" ({_numbers(dropped)})" if dropped else "")
                                + (f", kept {len(kept)} downloaded ({_numbers(kept)})" if kept else ""),
                                "warning", s)
        return {
            "dry_run": dry_run, "delete_files": delete_files, "series": report,
            "removed": sum(len(r["removed"]) for r in report),
            "kept_downloaded": sum(len(r["kept_downloaded"]) for r in report),
        }

    def trust_source(self, series_id: int, source: str, trusted: bool = True) -> int:
        """Vouch for a site's chapter list for one series (or stop). Returns the new chapter count."""
        with self.Session.begin() as session:
            link = session.scalar(select(SeriesSource).where(SeriesSource.series_id == series_id,
                                                             SeriesSource.source == source))
            if link is None or not link.source_series_id:
                raise KeyError(f"{source} is not linked to series {series_id}")
            link.trusted = trusted
            if trusted:
                link.warning = None
            site = sources.available().get(source)
            self._event(session, "linked", f"{link.series.title}: {site.name if site else source} "
                        + ("trusted: all its chapters count" if trusted else "no longer trusted"), "info",
                        link.series)
        return self.refresh_series(series_id)

    @staticmethod
    def _update_chapter_from_releases(ch: Chapter, order: list[str]) -> bool:
        """Title, date and lock state from the releases. Returns True if the chapter just unlocked."""
        usable = [r for r in ch.releases if not r.blocked]
        if usable:
            rank = {k: i for i, k in enumerate(order)}
            ranked = sorted(usable, key=lambda r: (r.locked, rank.get(r.source, 99)))
            # The best site's name for it, else any site that names it: "Chapter 12" is no name.
            names = [chapter_name(r.title, ch.number) for r in ranked]
            ch.title = next((n for n in names if n), None) or chapter_name(ch.title, ch.number)
            dates = [_aware(r.published_at) for r in usable if r.published_at]
            ch.published_at = min(dates) if dates else ch.published_at
        was_locked = ch.locked
        ch.locked = bool(usable) and all(r.locked for r in usable)
        if ch.ignored:
            return False
        if ch.locked and ch.state == DownloadState.MISSING:
            ch.state = DownloadState.SKIPPED
        elif was_locked and not ch.locked and ch.state == DownloadState.SKIPPED:
            ch.state = DownloadState.MISSING  # early access ended
            return True
        return False

    # ------------------------------------------------------------ series settings

    def update_series(self, series_id: int, monitored: bool | None = None,
                      preferred_source: str | None = None, adult: bool | None = None) -> None:
        """Change a series. ``adult`` marks it 18+ (or not) by hand, over what the indexer says."""
        adult_changed = False
        with self.Session.begin() as session:
            series = session.get(Series, series_id)
            if series is None:
                raise KeyError(series_id)
            if monitored is not None:
                series.monitored = monitored
            if adult is not None and adult != bool(series.adult):
                series.adult, series.adult_manual = adult, True
                adult_changed = True
                self._event(session, "edited", f"{series.title}: {'marked' if adult else 'no longer marked'} as 18+",
                            series=series)
            if preferred_source is not None:
                if preferred_source and preferred_source not in sources.available():
                    raise ValueError(f"Unknown site: {preferred_source}")
                series.preferred_source = preferred_source or None
        if adult_changed:
            self.sidecars.mark(series_id)

    def set_source_link(self, series_id: int, source: str, source_series_id: str | None = None,
                        url: str | None = None) -> int:
        """Point a series at another entry on a site (fixes a wrong automatic match).

        Returns the number of new chapters found.
        """
        src = self.source(source)
        if url:
            source_series_id = src.series_id_from_url(url)
            if not source_series_id:
                raise ValueError(f"That is not a {src.name} series link")
        if not source_series_id:
            raise ValueError("Give a series id or a link")
        details = src.get_series(source_series_id)
        with self.Session.begin() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            link = next((lk for lk in s.links if lk.source == source), None)
            if link is None:
                link = SeriesSource(source=source)
                s.links.append(link)
            link.source_series_id, link.title = details.series_id, details.title
            link.url, link.cover_url = details.url, details.cover_url
            link.manual, link.score, link.error = True, None, None
            link.last_searched_at = utcnow()
            self._event(session, "linked", f"{s.title}: {src.name} set to {details.title}", "info", s)
        return self.refresh_series(series_id)

    def unlink_source(self, series_id: int, source: str) -> None:
        """Never use this site for this series (until linked again)."""
        with self.Session.begin() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            link = next((lk for lk in s.links if lk.source == source), None)
            if link is None:
                link = SeriesSource(source=source)
                s.links.append(link)
            link.source_series_id = link.title = link.url = link.cover_url = None
            link.manual = True
            for ch in s.chapters:
                for rel in list(ch.releases):
                    if rel.source == source:
                        ch.releases.remove(rel)
            session.flush()
            order = self.source_order(s.preferred_source)
            for ch in s.chapters:
                self._update_chapter_from_releases(ch, order)

    def research_source(self, series_id: int, source: str) -> None:
        """Forget a site link and let the next refresh search for it again."""
        with self.Session.begin() as session:
            link = session.scalar(select(SeriesSource).where(SeriesSource.series_id == series_id,
                                                             SeriesSource.source == source))
            if link is not None:
                session.delete(link)
        self.refresh_series(series_id, search_sources=True)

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
        with self._registry_lock:
            self._series_locks.pop(series_id, None)
        with self._claim_lock:
            self._series_site.pop(series_id, None)

    def _delete_series_files(self, folder: Path, files: list[str]) -> None:
        """Delete only what we downloaded: our chapter files and cover.

        The folder itself goes only if that leaves it empty, and the library
        root is never touched, so other tools' files are safe.
        """
        folder = folder.resolve()
        roots = [r.resolve() for r in self.settings.roots()]
        if folder in roots or not any(folder.is_relative_to(r) for r in roots) or not folder.is_dir():
            return
        for rel in files:
            path = self.settings.path(rel).resolve()
            if path.parent == folder and path.is_file():
                path.unlink()
        for cover in folder.glob("cover.*"):
            cover.unlink()
        (folder / sidecar.NAME).unlink(missing_ok=True)
        try:
            folder.rmdir()
        except OSError:
            log.info("Kept %s: it still holds files ManhuaScraper did not download", folder)

    def _library_file(self, rel: str | None) -> Path | None:
        """A file in the library we may touch, or None."""
        if not rel:
            return None
        path = self.settings.path(rel).resolve()
        for root in self.settings.roots():
            root = root.resolve()
            if path.is_relative_to(root) and path.parent != root and path.is_file():
                return path
        return None

    def merge_series(self, source_id: int, target_id: int) -> None:
        """Fold one series into another: chapters, site links and downloaded files.

        Files move into the target's folder under the target's naming. When
        both have the same chapter downloaded, the target's file is kept and
        the other one stays where it is.
        """
        if source_id == target_id:
            raise ValueError("Cannot merge a series into itself")
        moves: list[tuple[Path, Path]] = []
        with self.Session.begin() as session:
            src = session.get(Series, source_id)
            dst = session.get(Series, target_id)
            if src is None or dst is None:
                raise KeyError(source_id if src is None else target_id)
            dst_folder = self.downloader.series_dir(dst)
            have = {lk.source for lk in dst.links if lk.source_series_id}
            for lk in list(src.links):
                if lk.source_series_id and lk.source not in have:
                    old = next((x for x in dst.links if x.source == lk.source), None)
                    if old is not None:
                        dst.links.remove(old)
                        session.flush()
                    src.links.remove(lk)
                    dst.links.append(lk)
            by_number = {c.number: c for c in dst.chapters}
            for ch in list(src.chapters):
                target = by_number.get(ch.number)
                file = self._library_file(ch.file_path) if ch.state == DownloadState.DOWNLOADED else None
                if target is None:
                    src.chapters.remove(ch)
                    dst.chapters.append(ch)
                    target = ch
                else:
                    taken = {r.source for r in target.releases}
                    for rel in list(ch.releases):
                        if rel.source not in taken:
                            ch.releases.remove(rel)
                            target.releases.append(rel)
                    if target.state != DownloadState.DOWNLOADED and file:
                        target.state, target.page_count, target.file_size = DownloadState.DOWNLOADED, ch.page_count, ch.file_size
                        target.downloaded_from, target.error = ch.downloaded_from, None
                    elif file:
                        file = None  # target already has it
                if file:
                    new = dst_folder / chapter_filename(dst.file_title, ch.number)
                    if not new.exists() or new == file:
                        moves.append((file, new))
                        target.file_path = self.settings.rel(new)
            session.flush()
            order = self.source_order(dst.preferred_source)
            for ch in dst.chapters:
                self._update_chapter_from_releases(ch, order)
            src_folder = self.downloader.series_dir(src)
            self._event(session, "merged", f"Merged {src.title} into {dst.title}", "info", dst)
            # Import lists keep pointing at the series that is kept.
            session.execute(update(ImportListItem).where(ImportListItem.series_id == source_id)
                            .values(series_id=target_id))
            session.delete(src)
        dst_folder.mkdir(parents=True, exist_ok=True)
        for old, new in moves:
            if old != new:
                shutil.move(old, new)
        self._delete_series_files(src_folder, [])  # cover, and the folder if now empty
        with self._registry_lock:
            self._series_locks.pop(source_id, None)
        with self._claim_lock:
            self._series_site.pop(source_id, None)
        self.sidecars.mark(target_id)

    # ------------------------------------------------------------ chapters

    def set_chapters_state(self, chapter_ids: list[int], queue: bool) -> int:
        """Queue chapters for download, or un-queue them."""
        with self.Session.begin() as session:
            chapters = session.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))).all()
            n = 0
            for ch in chapters:
                if queue and ch.state in (DownloadState.MISSING, DownloadState.FAILED, DownloadState.SKIPPED,
                                          DownloadState.DOWNLOADED) and not ch.locked:
                    ch.state, ch.queued_at, ch.error, ch.ignored = DownloadState.QUEUED, utcnow(), None, False
                    ch.retry_at = None
                    self._retries.pop(ch.id, None)
                    n += 1
                elif not queue and ch.state == DownloadState.QUEUED:
                    ch.state = DownloadState.MISSING
                    n += 1
        if queue:
            self._wake_worker.set()
        return n

    def set_ignored(self, chapter_ids: list[int], ignored: bool) -> int:
        """Ignore chapters (never downloaded automatically), or stop ignoring them."""
        with self.Session.begin() as session:
            n = 0
            for ch in session.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))):
                if ignored and ch.state in (DownloadState.MISSING, DownloadState.QUEUED, DownloadState.FAILED,
                                            DownloadState.SKIPPED):
                    ch.ignored, ch.state = True, DownloadState.SKIPPED
                    n += 1
                elif not ignored and ch.ignored:
                    ch.ignored = False
                    ch.state = DownloadState.SKIPPED if ch.locked else DownloadState.MISSING
                    n += 1
        return n

    def delete_chapter_files(self, chapter_ids: list[int], ignore: bool = False) -> int:
        """Delete downloaded CBZ files. The chapters become missing (or ignored)."""
        n = 0
        with self.Session.begin() as session:
            for ch in session.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))):
                path = self._library_file(ch.file_path)
                if path:
                    path.unlink()
                    n += 1
                if ch.file_path or ch.state == DownloadState.DOWNLOADED:
                    ch.file_path = ch.file_size = ch.page_count = ch.downloaded_from = None
                    ch.state = DownloadState.SKIPPED if ch.locked else DownloadState.MISSING
                if ignore:
                    ch.ignored, ch.state = True, DownloadState.SKIPPED
                series = ch.series
                self.sidecars.mark(series.id)
                self._event(session, "deleted", f"{series.title} Chapter {ch.number:g}: deleted the file"
                            + (" and ignored the chapter" if ignore else ""), "warning", series, ch)
        return n

    def pin_source(self, chapter_id: int, source: str | None) -> None:
        with self.Session.begin() as session:
            ch = session.get(Chapter, chapter_id)
            if ch is None:
                raise KeyError(chapter_id)
            if source and source not in sources.available():
                raise ValueError(f"Unknown site: {source}")
            ch.pinned_source = source or None

    def chapter_options(self, chapter_id: int, nearby: int = 12) -> dict:
        """Everything to fix one chapter: each site's current release and its chapters around that number."""
        with self.Session() as session:
            ch = session.get(Chapter, chapter_id)
            if ch is None:
                raise KeyError(chapter_id)
            s = ch.series
            number = ch.number
            links = {lk.source: lk for lk in s.links}
            releases = {r.source: r for r in ch.releases}
            order = self.source_order(s.preferred_source, ch.pinned_source)
            out = []
            for key in order:
                lk = links.get(key)
                rel = releases.get(key)
                entry = {
                    "source": key,
                    "name": sources.available()[key].name,
                    "linked": bool(lk and lk.source_series_id),
                    "series_title": lk.title if lk else None,
                    "series_url": lk.url if lk else None,
                    "release": _release_json(rel) if rel else None,
                    "candidates": [],
                    "error": None,
                }
                if lk and lk.source_series_id:
                    try:
                        chapters = self.source(key).get_chapters(lk.source_series_id)
                        chapters.sort(key=lambda c: (abs(c.number - number), c.number))
                        entry["candidates"] = [{"chapter_id": c.chapter_id, "number": c.number, "title": c.title,
                                                "url": c.url, "locked": c.locked} for c in chapters[:nearby]]
                        entry["candidates"].sort(key=lambda c: c["number"])
                    except Exception as exc:
                        entry["error"] = str(exc)[:300]
                out.append(entry)
            return {"chapter_id": chapter_id, "number": number, "pinned_source": ch.pinned_source, "sources": out}

    def set_release(self, chapter_id: int, source: str, source_chapter_id: str | None = None,
                    url: str | None = None, redownload: bool = True) -> None:
        """Use a specific chapter of a site for this chapter (picked from the list or a pasted link).

        The choice is kept across refreshes and the site is tried first.
        """
        src = self.source(source)
        with self.Session() as session:
            ch = session.get(Chapter, chapter_id)
            if ch is None:
                raise KeyError(chapter_id)
            link = next((lk for lk in ch.series.links if lk.source == source), None)
            series_sid = link.source_series_id if link else None
        info: ChapterInfo | None = None
        if url:
            parsed = src.chapter_from_url(url)
            if not parsed:
                raise ValueError(f"That is not a {src.name} chapter link")
            series_sid, number = parsed
            info = next((c for c in src.get_chapters(series_sid) if c.number == number), None)
            if info is None:
                raise ValueError(f"{src.name} has no chapter {number:g} in {series_sid}")
            info.url = url
        elif source_chapter_id and series_sid:
            info = next((c for c in src.get_chapters(series_sid) if c.chapter_id == source_chapter_id), None)
        if info is None:
            raise ValueError("Chapter not found on the site")
        with self.Session.begin() as session:
            ch = session.get(Chapter, chapter_id)
            rel = next((r for r in ch.releases if r.source == source), None)
            if rel is None:
                rel = ChapterRelease(source=source)
                ch.releases.append(rel)
            rel.source_series_id, rel.source_chapter_id = info.series_id, info.chapter_id
            rel.number, rel.title, rel.url = info.number, info.title, info.url
            rel.published_at, rel.locked = info.published_at, info.locked
            rel.free_at = info.free_at if info.locked else None
            rel.manual, rel.blocked = True, False
            ch.pinned_source = source
            self._update_chapter_from_releases(ch, self.source_order(ch.series.preferred_source, source))
            self._event(session, "fixed", f"{ch.series.title} Chapter {ch.number:g}: using {src.name} "
                        f"chapter {info.number:g}" + (f" ({info.url})" if info.url else ""), "info", ch.series, ch)
        if redownload:
            self.set_chapters_state([chapter_id], True)

    def block_release(self, chapter_id: int, source: str, blocked: bool = True) -> None:
        """Mark a site's copy of a chapter as wrong (never used), or undo that."""
        with self.Session.begin() as session:
            ch = session.get(Chapter, chapter_id)
            if ch is None:
                raise KeyError(chapter_id)
            rel = next((r for r in ch.releases if r.source == source), None)
            if rel is None:
                raise KeyError(source)
            rel.blocked = blocked
            if not blocked:
                rel.manual = False  # back to automatic
            if blocked and ch.pinned_source == source:
                ch.pinned_source = None
            self._update_chapter_from_releases(ch, self.source_order(ch.series.preferred_source))

    def queue_missing(self, series_id: int) -> int:
        with self.Session() as session:
            ids = session.scalars(select(Chapter.id).where(
                Chapter.series_id == series_id,
                Chapter.state.in_([DownloadState.MISSING, DownloadState.FAILED]),
                Chapter.locked.is_(False),
                Chapter.ignored.is_(False),
                Chapter.releases.any(ChapterRelease.blocked.is_(False)),  # no site has it: nothing to download
            )).all()
        return self.set_chapters_state(list(ids), True)

    # ------------------------------------------------------------ root folders (4.8.0)

    def _sync_roots(self) -> None:
        """Fill ``settings.extra_roots`` (shared with the downloader) from settings.json."""
        roots = self.settings.extra_roots
        roots.clear()
        for r in self.app_settings.root_folders:
            try:
                roots[int(r["id"])] = Path(r["path"])
            except (KeyError, TypeError, ValueError):
                log.warning("Ignored a broken root folder in settings.json: %r", r)

    def _check_root(self, root: int, fallback: bool = False) -> int:
        """A root folder id that exists (0 is the library). ``fallback``: a gone default means the library."""
        root = int(root or 0)
        if root and root not in self.settings.extra_roots:
            if fallback:
                return 0
            raise ValueError("That root folder isn't set up any more")
        return root

    def root_folders(self) -> list[dict]:
        """The library and every root folder: where, how many series, free space, and which is the default."""
        counts: dict[int, int] = {}
        with self.Session() as session:
            for folder in session.scalars(select(Series.folder)):
                if not (folder or "").startswith(LATEST_PREFIX):
                    counts[root_of(folder)] = counts.get(root_of(folder), 0) + 1
        out = []
        for rid, path in [(0, self.settings.library_dir), *sorted(self.settings.extra_roots.items())]:
            free = total = None
            try:
                usage = shutil.disk_usage(path)
                free, total = usage.free, usage.total
            except OSError:
                pass
            out.append({"id": rid, "path": str(path), "main": rid == 0, "default": rid == self.app_settings.default_root,
                        "series": counts.get(rid, 0), "exists": path.is_dir(),
                        "writable": path.is_dir() and os.access(path, os.W_OK), "free_bytes": free, "total_bytes": total})
        if not any(r["default"] for r in out):
            out[0]["default"] = True
        return out

    def _root_paths(self) -> list[Path]:
        return [p for p in self.settings.roots()]

    def folder_places(self) -> list[Path]:
        """Where the folder browser starts: the mounted folders and the folders already in use."""
        return folder_picker.places(folder_picker.read_mounts(self.mountinfo), self._root_paths(),
                                    [self.settings.data_dir])

    def browse_folders(self, path: str | None = None) -> dict:
        """The folder browser behind Settings › Root folders: the places, or the folders in ``path``."""
        starts = self.folder_places()
        in_use = {str(p.resolve()): rid for rid, p in [(0, self.settings.library_dir), *self.settings.extra_roots.items()]}

        def root_id(p: Path) -> int | None:
            return in_use.get(str(p.resolve()))

        place_list = [{"path": str(p), "root_id": root_id(p)} for p in starts]
        if not (path or "").strip():
            return {"places": place_list, "path": None, "parent": None, "folders": [], "more": False}
        p = Path(os.path.abspath(path.strip()))
        if not p.exists():
            raise ValueError(folder_picker.not_mounted(str(p), starts))
        if not folder_picker.allowed(p, starts, [self.settings.data_dir]):
            raise ValueError(f"Only folders in {' or '.join(map(str, starts))} can be root folders: "
                             "the folders mounted into ManhuaScraper.")
        if not p.is_dir():
            raise ValueError(f"{p} is a file, not a folder")
        found, more = folder_picker.list_folders(p)
        place = next((s for s in starts if folder_picker.inside(p, s)), None)
        parent = None if place is None or p == place else p.parent
        return {"places": place_list, "path": str(p), "parent": str(parent) if parent else None,
                "root_id": root_id(p), "overlaps": [str(r) for r in self._root_paths()
                                                     if r.resolve() != p.resolve() and (folder_picker.inside(p.resolve(), r.resolve())
                                                                                        or folder_picker.inside(r.resolve(), p.resolve()))],
                "folders": [{**f, "root_id": root_id(Path(f["path"]))} for f in found
                            if folder_picker.allowed(Path(f["path"]), starts, [self.settings.data_dir])],
                "more": more}

    def add_root_folder(self, path: str) -> dict:
        """Add a folder series can be downloaded into. It must be mounted, writable and apart from the others."""
        if not (path or "").strip():
            raise ValueError("Choose a folder, or type it as ManhuaScraper sees it, like /manga2")
        p = Path(os.path.abspath(path.strip()))
        starts = self.folder_places()
        if not p.exists():
            raise ValueError(folder_picker.not_mounted(str(p), starts))
        if not p.is_dir():
            raise ValueError(f"{p} is a file, not a folder")
        if not folder_picker.allowed(p, starts, [self.settings.data_dir]):
            raise ValueError(f"Root folders must be in {' or '.join(map(str, starts))}: the folders mounted into "
                             f"ManhuaScraper. {folder_picker.mount_how(str(p))}")
        for r in self._root_paths():
            if folder_picker.inside(p.resolve(), r.resolve()) or folder_picker.inside(r.resolve(), p.resolve()):
                raise ValueError(f"{p} overlaps {r}, which is already in use: series would be in two places at once. "
                                 "Pick a folder beside it.")
        if not os.access(p, os.W_OK):
            raise ValueError(f"ManhuaScraper can't write in {p}. Mount it writable (not :ro) and give the app's user "
                             "write access to the dataset.")
        rid = max([0, *self.settings.extra_roots]) + 1
        self.app_settings.root_folders = [*self.app_settings.root_folders, {"id": rid, "path": str(p)}]
        self.app_settings.save(self.app_settings_path)
        self._sync_roots()
        with self.Session.begin() as session:
            self._event(session, "settings", f"Added root folder {p}", "success")
        return next(r for r in self.root_folders() if r["id"] == rid)

    def remove_root_folder(self, root_id: int) -> None:
        """Forget a root folder. Only an empty one: its series have to move first. Files are never touched."""
        if root_id == 0:
            raise ValueError("The library folder is set with MANHUASCRAPER_LIBRARY and can't be removed here")
        if root_id not in self.settings.extra_roots:
            raise KeyError(f"root folder {root_id}")
        n = next(r["series"] for r in self.root_folders() if r["id"] == root_id)
        if n:
            raise ValueError(f"{n} series are kept in it. Move them to another root folder first "
                             "(on a series: Edit, Root folder), then remove it.")
        path = self.settings.extra_roots[root_id]
        self.app_settings.root_folders = [r for r in self.app_settings.root_folders if int(r.get("id", -1)) != root_id]
        if self.app_settings.default_root == root_id:
            self.app_settings.default_root = 0
        self.app_settings.save(self.app_settings_path)
        self._sync_roots()
        with self.Session.begin() as session:
            self._event(session, "settings", f"Removed root folder {path} (its files stay)", "info")

    def set_default_root(self, root_id: int) -> None:
        self.app_settings.default_root = self._check_root(root_id)
        self.app_settings.save(self.app_settings_path)

    def move_series_to_root(self, series_id: int, root_id: int) -> int:
        """Move a series' folder (chapters, cover, manhua.json) into another root folder. Returns the files moved.

        The folder gets a free name there; stored paths follow. Can be run again: it picks up what
        a download wrote meanwhile. Other tools' files stay in the old folder, which is kept then.
        """
        root_id = self._check_root(root_id)
        target = self.settings.library_dir if root_id == 0 else self.settings.extra_roots[root_id]
        if not target.is_dir() or not os.access(target, os.W_OK):
            raise ValueError(f"ManhuaScraper can't write in {target}: is it still mounted?")
        n = 0
        with self._series_lock(series_id), self.Session.begin() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(f"series {series_id}")
            if s.folder and root_of(s.folder) == root_id and not s.folder.startswith(LATEST_PREFIX):
                old_dir = None  # already there: only stray files (from an earlier, cut short move) follow
            else:
                old_dir = self.settings.path(s.folder) if s.folder else self.downloader.series_dir(s)
                s.folder = self._unique_folder(session, s.file_title, False, root_id)
            new_dir = self.settings.path(s.folder)
            new_dir.mkdir(parents=True, exist_ok=True)
            for ch in s.chapters:
                if not ch.file_path:
                    continue
                src = self.settings.path(ch.file_path)
                if src.parent == new_dir:
                    continue
                dst = new_dir / src.name
                if src.is_file():
                    if dst.exists():
                        dst = new_dir / f"{src.stem} ({ch.id}){src.suffix}"
                    shutil.move(str(src), str(dst))
                    n += 1
                elif not dst.is_file():
                    continue  # gone: leave the path, the normal file check deals with it
                ch.file_path = self.settings.rel(dst)
            if old_dir is not None and old_dir != new_dir and old_dir.is_dir():
                for cover in old_dir.glob("cover.*"):
                    if not (new_dir / cover.name).exists():
                        shutil.move(str(cover), str(new_dir / cover.name))
                self._delete_series_files(old_dir, [])  # the sidecar, and the folder once empty
            where = "the library" if root_id == 0 else str(target)
            self._event(session, "moved", f"Moved {s.title} to {where} ({n} files)", "success", s)
        self.sidecars.mark(series_id)
        return n

    def save_app_settings(self, **changes) -> AppSettings:
        for k, v in changes.items():
            if v is not None and k in AppSettings.__dataclass_fields__:
                setattr(self.app_settings, k, v)
        if changes.get("download_limits") is not None:
            self._drop_default_limits()
        self.app_settings.save(self.app_settings_path)
        self._apply_download_limits()
        self._wake_monitor.set()
        self.import_lists.wake()
        self.latest.wake()
        self.sidecars.wake()
        return self.app_settings

    def _apply_download_limits(self) -> None:
        limits = self.download_limits()
        with self._registry_lock:
            for key, src in self._sources.items():
                if key in limits:
                    lim = limits[key]
                    src.configure_downloads(lim["chapters"], lim["pages"], lim["images_per_second"])
        if self._threads:  # running: add workers if the limits went up
            self._ensure_workers()
        self._wake_worker.set()

    # ------------------------------------------------------------ worker

    def _primary_source(self, pinned: str | None, preferred: str | None, releases: list[tuple[str, bool, bool]]
                        ) -> str | None:
        """The site a chapter will be downloaded from first, or None if no enabled site has it."""
        return next(iter(self._usable_sources(pinned, preferred, releases)), None)

    def _usable_sources(self, pinned: str | None, preferred: str | None, releases: list[tuple[str, bool, bool]]
                        ) -> list[str]:
        """The enabled sites that have a chapter, best first."""
        usable = {src for src, locked, blocked in releases if not locked and not blocked}
        return [k for k in self.source_order(preferred, pinned) if k in usable]

    def _claim(self, ready_only: bool = True, respect_limits: bool = True):
        """Mark the next queued chapter as downloading and return it.

        Picks the newest released queued chapter whose first site has a free download
        slot, so one busy site never holds up the others. With ``use_free_sites`` (4.9.0) a
        chapter whose first site is full starts from the next site that has it and a free slot,
        unless it is pinned to a site.
        """
        with self._claim_lock:
            limits = self.download_limits()
            enabled = self.enabled_sources()
            free_sites = {k for k in enabled if self._busy[k] < limits.get(k, {}).get("chapters", 1)}
            pick, primary, pick_series = None, None, None
            if respect_limits and not free_sites:
                # Every site is at its chapter limit: only look for a chapter with no usable release
                # so it can fail immediately, instead of scanning CLAIM_WINDOW rows and releases.
                has_usable = exists().where(
                    ChapterRelease.chapter_id == Chapter.id,
                    ChapterRelease.blocked.is_(False),
                    ChapterRelease.locked.is_(False),
                    ChapterRelease.source.in_(enabled),
                ) if enabled else false()
                with self.Session() as session:
                    q = (select(Chapter.id, Chapter.series_id)
                         .where(Chapter.state == DownloadState.QUEUED, ~has_usable)
                         .order_by(*queue_order()).limit(1))
                    if ready_only:
                        q = q.where(or_(Chapter.retry_at.is_(None), Chapter.retry_at <= utcnow()))
                    dead = session.execute(q).first()
                if dead is None:
                    return None
                pick, primary, pick_series = dead[0], None, dead[1]
            else:
                with self.Session() as session:
                    q = (select(Chapter.id, Chapter.pinned_source, Series.preferred_source, Chapter.series_id).join(Series)
                         .where(Chapter.state == DownloadState.QUEUED)
                         .order_by(*queue_order()).limit(CLAIM_WINDOW))
                    if ready_only:
                        q = q.where(or_(Chapter.retry_at.is_(None), Chapter.retry_at <= utcnow()))
                    rows = session.execute(q).all()
                    if not rows:
                        return None
                    rels: dict[int, list[tuple[str, bool, bool]]] = {}
                    ids = [r[0] for r in rows]
                    for i in range(0, len(ids), 500):
                        for cid, src, locked, blocked in session.execute(
                                select(ChapterRelease.chapter_id, ChapterRelease.source, ChapterRelease.locked,
                                       ChapterRelease.blocked).where(ChapterRelease.chapter_id.in_(ids[i:i + 500]))):
                            rels.setdefault(cid, []).append((src, locked, blocked))
                    homes = self._home_sites(session, {r[3] for r in rows}) if self.app_settings.one_site_per_series else {}
                spill = self.app_settings.use_free_sites
                for cid, pinned, preferred, sid in rows:
                    sites = self._usable_sources(pinned, preferred, rels.get(cid, []))
                    if not sites or not respect_limits:
                        pick, primary, pick_series = cid, (sites[0] if sites else None), sid
                        break
                    home = (homes.get(sid) or self._series_site.get(sid)) if self.app_settings.one_site_per_series else None
                    if pinned:  # a pinned chapter only ever starts from its pinned site (or the first one)
                        tries = sites[:1]
                    elif home in sites:  # the series' own site: wait for it, even when others are free
                        tries = [home]
                    else:
                        tries = sites if spill else sites[:1]
                    for site in tries:
                        if site in free_sites:
                            pick, primary, pick_series = cid, site, sid
                            break
                    if pick is not None:
                        break
            if pick is None:
                return None
            with self.Session.begin() as session:
                ch = session.scalar(select(Chapter).options(
                    selectinload(Chapter.series).selectinload(Series.links), selectinload(Chapter.releases))
                    .where(Chapter.id == pick, Chapter.state == DownloadState.QUEUED))
                if ch is None:  # un-queued meanwhile
                    return None
                ch.state = DownloadState.DOWNLOADING
                series = ch.series
                releases = [r for r in ch.releases if not r.blocked]
                session.flush()
                session.expunge_all()
            if primary:
                self._busy[primary] += 1
                # A series with nothing downloaded yet: its next chapters follow this one's site.
                self._series_site.setdefault(series.id, primary)
            self.active[ch.id] = Progress(ch.id, series.title, f"Chapter {ch.number:g}", series_id=series.id)
            return ch, series, releases, primary

    def _home_sites(self, session: Session, series_ids: set[int]) -> dict[int, str]:
        """The site each series downloaded most of its chapters from."""
        counts: dict[int, Counter[str]] = {}
        ids = list(series_ids)
        for i in range(0, len(ids), 500):
            for sid, src, n in session.execute(
                    select(Chapter.series_id, Chapter.downloaded_from, func.count())
                    .where(Chapter.series_id.in_(ids[i:i + 500]), Chapter.downloaded_from.is_not(None))
                    .group_by(Chapter.series_id, Chapter.downloaded_from)):
                counts.setdefault(sid, Counter())[src] = n
        return {sid: c.most_common(1)[0][0] for sid, c in counts.items()}

    def process_one(self) -> bool:
        """Download the next queued chapter now. Returns False if the queue is empty."""
        job = self._claim(ready_only=False, respect_limits=False)
        if job is None:
            return False
        self._run_download(*job)
        return True

    def _run_download(self, ch: Chapter, series: Series, releases: list[ChapterRelease], primary: str | None) -> None:
        name = f"Chapter {ch.number:g}"
        prog = self.active[ch.id]

        def progress(done: int, total: int, size: int = 0) -> None:
            prog.done, prog.total, prog.bytes = done, total, size

        order = self.source_order(series.preferred_source, ch.pinned_source)
        rank = {k: i for i, k in enumerate(order)}
        with self.Session() as session:  # MangaDex's chapter name and volume, for ComicInfo.xml
            names = session.scalar(select(SeriesExtra.chapter_names).where(SeriesExtra.series_id == series.id)) or {}
        md_name, md_volume = sidecar.chapter_title(ch, names), sidecar.chapter_volume(ch, names)
        # The site the chapter was started from goes first (with free sites on, that can be a later
        # one); the others follow in the usual order if it fails.
        candidates = sorted((r for r in releases if r.source in rank and not r.locked),
                            key=lambda r: (r.source != primary, rank[r.source]))
        errors: list[str] = []
        result = None
        try:
            for index, rel in enumerate(candidates):
                src = self.source(rel.source)
                prog.source = src.name
                if rel.source != primary:
                    self._adjust_busy(rel.source, 1)  # a fallback site: count it while we use it
                try:
                    # A blocked page list should yield to another available release immediately.
                    with discovery() if index + 1 < len(candidates) else nullcontext():
                        result = (*self.downloader.download_chapter(
                            src, series, ch, rel.info(), progress, name=md_name, volume=md_volume), rel.source)
                    break
                except Exception as exc:
                    log.warning("Download failed: %s %s from %s: %s", series.title, name, src.name, exc)
                    errors.append(f"{src.name}: {exc}")
                finally:
                    if rel.source != primary:
                        self._adjust_busy(rel.source, -1)
            if result is None:
                if not candidates:
                    errors.append("all sites have it locked" if releases else "no site has this chapter")
                self._download_failed(ch, series, name, "; ".join(errors), retry=bool(candidates))
            else:
                self._download_done(ch, series, name, *result)
                self._finished.append((time.monotonic(), prog.bytes))
        finally:
            self.active.pop(ch.id, None)
            if primary:
                self._adjust_busy(primary, -1)
            self._wake_worker.wake_one()  # one slot is free: wake one worker, not all of them

    def _adjust_busy(self, key: str, delta: int) -> None:
        with self._claim_lock:
            self._busy[key] += delta

    def download_speed(self, window: float = 600.0) -> dict:
        """Recent throughput: chapters per hour and bytes per second over the last ``window`` seconds."""
        now = time.monotonic()
        recent = [(t, b) for t, b in list(self._finished) if now - t <= window]
        if not recent:
            return {"chapters_per_hour": 0.0, "bytes_per_second": 0.0}
        span = max(60.0, now - recent[0][0]) if len(recent) > 1 else window
        return {"chapters_per_hour": round(len(recent) * 3600 / span, 1),
                "bytes_per_second": round(sum(b for _, b in recent) / span)}

    def _download_failed(self, ch: Chapter, series: Series, name: str, error: str, retry: bool) -> None:
        tries = self._retries.get(ch.id, 0) + 1
        self._retries[ch.id] = tries
        with self.Session.begin() as session:
            row = session.get(Chapter, ch.id)
            if row is None:
                return
            retry = retry and self.app_settings.retry_failed and tries < self.app_settings.max_retries
            row.state = DownloadState.QUEUED if retry else DownloadState.FAILED
            # A retry waits a little, but keeps the chapter's place in the queue: with a long
            # backlog, going to the back would put it days behind.
            row.retry_at = utcnow() + timedelta(minutes=5 * tries) if retry else None
            row.error = error[:1000]
            if not retry:
                self._retries.pop(ch.id, None)
                self._event(session, "failed", f"{series.title} {name}: {error}", "error",
                            session.get(Series, series.id), row)

    def _download_done(self, ch: Chapter, series: Series, name: str, path: Path, pages: int, used: str) -> None:
        self._retries.pop(ch.id, None)
        rel_path = self.settings.rel(path)
        old = self._library_file(ch.file_path) if ch.file_path and ch.file_path != rel_path else None
        if old:
            old.unlink()  # re-downloaded under the current naming
        try:
            file_size: int | None = path.stat().st_size
        except OSError:
            file_size = None
        with self.Session.begin() as session:
            row = session.get(Chapter, ch.id)
            if row:
                row.state = DownloadState.DOWNLOADED
                row.retry_at = None
                row.file_path = rel_path
                row.file_size = file_size
                row.page_count = pages
                row.error = None
                row.downloaded_from = used
                site = sources.available()[used].name if used in sources.available() else used
                self._event(session, "downloaded", f"{series.title} {name} from {site} ({pages} pages)", "success",
                            session.get(Series, series.id), row)
        if not self.cover_path(series):
            self._save_cover_async(series.id)
        self.sidecars.mark(series.id)
        webhook.send_async(self.app_settings.webhook_url, self.app_settings.webhook_secret, {
            "event": "chapter.downloaded",
            "series": {"id": series.id, "title": series.title,
                       "folder": self.settings.rel(path.parent)},
            "chapter": {"id": ch.id, "number": ch.number, "file": rel_path},
        })

    def wanted_workers(self) -> int:
        """Download threads to run: the sum of every enabled site's chapter limit."""
        limits = self.download_limits()
        return max(1, min(MAX_WORKERS, sum(limits[k]["chapters"] for k in self.enabled_sources() if k in limits)))

    def _ensure_workers(self) -> None:
        with self._workers_lock:
            self._threads = [t for t in self._threads if t.is_alive()]
            while self._worker_count < self.wanted_workers():
                self._worker_count += 1
                t = threading.Thread(target=self._worker_loop, name=f"download-worker-{self._worker_count}",
                                     daemon=True)
                t.start()
                self._threads.append(t)

    def _worker_loop(self) -> None:
        while not self._stop.is_set():
            with self._workers_lock:
                if self._worker_count > self.wanted_workers():  # limits went down
                    self._worker_count -= 1
                    return
            epoch = self._wake_worker.epoch()
            try:
                # Retried chapters have a retry_at in the future; they are skipped until then.
                job = self._claim()
                if job:
                    self._run_download(*job)
            except Exception:
                log.exception("Worker error")
                job = None
            if not job:
                self._wake_worker.wait(epoch, timeout=30)

    # ------------------------------------------------------------ monitor

    def _maintenance_loop(self) -> None:
        """Search for additional links and artwork off the chapter monitor's critical path."""
        while not self._stop.is_set():
            with self._maintenance:
                self._maintenance.wait_for(lambda: self._maintenance_ids or self._stop.is_set())
                if self._stop.is_set():
                    return
                sid = next(iter(self._maintenance_ids))
                del self._maintenance_ids[sid]
            try:
                with self._series_lock(sid):
                    self._refresh_series(sid, None, False, False, maintenance=True)
            except KeyError:
                continue  # removed since the scan
            except Exception as exc:
                log.warning("Additional sources for series %s failed: %s", sid, exc)

    def _monitor_series(self, sid: int) -> int:
        with self._series_lock(sid):
            with self.Session() as session:
                linked = session.scalar(select(SeriesSource.id).where(
                    SeriesSource.series_id == sid, SeriesSource.source.in_(self.enabled_sources()),
                    SeriesSource.source_series_id.is_not(None)).limit(1))
            if not linked:
                return self._refresh_series(sid, None, False, False)
            try:
                return self._refresh_series(sid, None, False, False, linked_only=True)
            finally:
                # A failed source is a particularly good reason to look for alternatives.
                with self._maintenance:
                    self._maintenance_ids[sid] = None
                    self._maintenance.notify()

    def refresh_all(self, series_ids: list[int] | None = None, *, scheduled: bool = False) -> int:
        """Check series for new chapters: the given ones, or every monitored (or not yet matched) one."""
        with self.Session() as session:
            q = select(Series.id)
            if series_ids is None:
                # Resume at the oldest checks after a restart, never at the same first title.
                q = q.order_by(Series.last_checked_at.asc().nulls_first(), Series.id)
                q = q.where((Series.monitored.is_(True)) | (Series.index_state == IndexState.PENDING))
                # Series added from the sites' latest releases are checked when a site's feed shows them,
                # and otherwise once a week (4.4.0), wherever their folder is.
                week_ago = utcnow() - timedelta(days=LATEST_RECHECK_DAYS)
                q = q.where(Series.id.not_in(feed_series_ids())
                            | Series.last_checked_at.is_(None) | (Series.last_checked_at < week_ago))
            else:
                q = q.where(Series.id.in_(series_ids)).order_by(Series.id)
            ids = session.scalars(q).all()

        def check(sid: int) -> int:
            try:
                return self._monitor_series(sid) if scheduled else self.refresh_series(sid)
            except Exception as exc:
                log.warning("Refresh failed for series %s: %s", sid, exc)
                with self.Session.begin() as session:
                    s = session.get(Series, sid)
                    self._event(session, "failed", f"Could not check {s.title if s else sid} for new chapters: {exc}",
                                "warning", s)
                return 0

        total = 0
        self.monitor_progress = (0, len(ids))
        try:
            if scheduled:
                # Keep just three series in flight. Per-site workers still serialize requests.
                remaining = iter(ids)
                pending = set()
                completed = 0
                with ThreadPoolExecutor(max_workers=3, thread_name_prefix="monitor") as pool:
                    while True:
                        while len(pending) < 3 and not self._stop.is_set():
                            sid = next(remaining, None)
                            if sid is None:
                                break
                            pending.add(pool.submit(check, sid))
                        if not pending:
                            break
                        done, pending = wait(pending, return_when=FIRST_COMPLETED)
                        total += sum(job.result() for job in done)
                        completed += len(done)
                        self.monitor_progress = (completed, len(ids))
            else:
                for i, sid in enumerate(ids):
                    if self._stop.is_set():
                        break
                    total += check(sid)
                    self.monitor_progress = (i + 1, len(ids))
        finally:
            self.monitor_progress = None
        # A check of a few series (Update Filtered) does not push back the next check of the whole library.
        self.last_monitor_run = datetime.now(timezone.utc) if series_ids is None else self._last_full_run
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
            only, self._monitor_only = self._monitor_only, None
            try:
                self.refresh_all(only, scheduled=only is None)
            except Exception:
                log.exception("Monitor error")

    def run_monitor_now(self, series_ids: list[int] | None = None) -> None:
        """Run the monitor now: for the given series only (Update Filtered), or for the whole library."""
        if series_ids is None:
            self._monitor_only = None
        elif self._monitor_only is None:
            self._monitor_only = list(series_ids)
            self._last_full_run = self.last_monitor_run
        else:  # asked again before the first one started: check both lists
            self._monitor_only = sorted(set(self._monitor_only) | set(series_ids))
        self.last_monitor_run = datetime.now(timezone.utc) - timedelta(days=1)
        self._wake_monitor.set()

    # ------------------------------------------------------------ housekeeping

    def housekeep(self, max_idle: float | None = None) -> dict[str, int]:
        """Release idle HTTP sessions, stale caches, and fragmented C heap pages."""
        closed_sessions = 0
        pruned_caches = 0
        with self._registry_lock:
            srcs = list(self._sources.values())
            idxs = list(self._indexers.values())
            hooks = list(self._idle_hooks)
        for src in srcs:
            if hasattr(src, "prune_idle"):
                closed_sessions += src.prune_idle(max_idle)
            if hasattr(src, "prune_cache") and src.prune_cache():
                pruned_caches += 1
        for idx in idxs:
            if hasattr(idx.http, "prune_idle"):
                closed_sessions += idx.http.prune_idle(max_idle)
        closed_sessions += self.import_lists.prune_idle(max_idle)
        closed_sessions += self.extras.prune_idle(max_idle)
        pruned_caches += stats.evict_idle()
        for hook in hooks:
            try:
                if hook():
                    pruned_caches += 1
            except Exception:
                log.debug("Idle hook failed", exc_info=True)
        # Reclaim freed Python/C heap pages back to the OS when idle or after pruning.
        if closed_sessions or pruned_caches or not self.active:
            memory.trim()
        return {"closed_sessions": closed_sessions, "pruned_caches": pruned_caches}

    def _housekeep_loop(self) -> None:
        while not self._stop.wait(timeout=HOUSEKEEP_SECONDS):
            try:
                self.housekeep()
            except Exception:
                log.exception("Housekeeping error")

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        _raise_open_files_limit()
        memory.configure_allocator()
        # Chapters left "downloading" by a crash or restart go back in the queue.
        with self.Session.begin() as session:
            session.execute(update(Chapter).where(Chapter.state == DownloadState.DOWNLOADING)
                            .values(state=DownloadState.QUEUED))
        for target, name in ((self._maintenance_loop, "maintenance"), (self._monitor_loop, "monitor"), (self.import_lists.loop, "import-lists"),
                             (self.latest.loop, "latest-releases"),
                             (lambda: self.sidecars.loop(self._stop), "sidecars"),
                             (self._housekeep_loop, "housekeep")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self._ensure_workers()

    def stop(self) -> None:
        self._stop.set()
        with self._maintenance:
            self._maintenance.notify_all()
        self._wake_worker.set()
        self._wake_monitor.set()
        self.import_lists.wake()
        self.latest.wake()
        self.sidecars.wake()
        for t in self._threads:
            t.join(timeout=10)
        for pool in list(self._lookups.values()):
            pool.shutdown(wait=True, cancel_futures=True)
        for src in self._sources.values():
            src.close()
        for idx in self._indexers.values():
            idx.close()
        self.import_lists.close()
        self.extras.close()
        stats.close(self)


def _raise_open_files_limit(want: int = 65536) -> None:
    """Allow more open files than the usual 1,024 (4.9.0): every download keeps connections open."""
    try:
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = want if hard == resource.RLIM_INFINITY else min(want, hard)
        if soft != resource.RLIM_INFINITY and soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
            log.info("Open files limit raised from %s to %s", soft, target)
    except (ImportError, ValueError, OSError) as exc:  # Windows, or not allowed
        log.debug("Could not raise the open files limit: %s", exc)


def _numbers(nums: list[float], limit: int = 10) -> str:
    """"17, 18, 19 ... 145" for an event."""
    nums = sorted(nums)
    if len(nums) <= limit:
        return ", ".join(f"{n:g}" for n in nums)
    return ", ".join(f"{n:g}" for n in nums[:limit - 1]) + f" ... {nums[-1]:g}"


def _release_json(r: ChapterRelease) -> dict:
    return {
        "source": r.source,
        "series_id": r.source_series_id,
        "chapter_id": r.source_chapter_id,
        "number": r.number,
        "title": r.title,
        "url": r.url,
        "published_at": r.published_at,
        "locked": r.locked,
        "manual": r.manual,
        "blocked": r.blocked,
    }
