"""The library list, kept ready between requests.

Listing the library means counting every chapter of every series. On a library
of a thousand series that is the slow part of the web UI, and the library page
used to ask for it twice per visit (``/api/series`` and ``/api/filters``) and
again every 30 seconds.

:class:`LibraryList` builds the list once and keeps it, with the JSON it is
sent as (plain and gzipped), until the database changes. SQLite tells when
that is: ``PRAGMA data_version`` moves whenever another connection commits, so
a kept list is never out of date, and an idle library costs nothing to list.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import threading
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select

from . import filters, indexers
from .db import CustomFilter, Series, SeriesSource

#: Lists rebuild at least this often (seconds) even when nothing was written: the
#: date filters ("added in the last 7 days") move with the clock.
MAX_AGE = 60.0
#: Drop cached library snapshots from RAM after this many seconds without a request.
IDLE_EVICT = 180.0
#: Maximum distinct (filter, fields) payloads kept per snapshot.
MAX_PAYLOADS = 4

#: What the web UI's lists show, search and sort by. ``GET /api/series?fields=`` takes any keys;
#: the UI asks for these, which is a sixth of the full list (no descriptions, tags or links).
LIST_FIELDS = ("id", "title", "library_title", "alt_titles", "cover", "status", "type", "monitored", "adult",
               "index_state", "sources", "authors", "added_at", "latest_chapter_at", *filters.COUNT_KEYS, "filters")

#: Every column of ``series`` the list shows (``related`` and ``metadata_at`` are not in it).
_COLUMNS = [c for c in Series.__table__.c if c.name not in ("related", "metadata_at")]


def _indexer_name(key: str | None) -> str | None:
    cls = indexers.available().get(key) if key else None
    return cls.name if cls else key


def series_item(s: Any, sources: list[str], stats: dict | None = None) -> dict:
    """A series as the API lists it. ``s`` is a :class:`~manhuascraper.db.Series` or a row with its columns."""
    return {
        "id": s.id,
        "indexer": s.indexer,
        "indexer_id": s.indexer_id,
        "indexer_name": _indexer_name(s.indexer),
        "index_state": s.index_state.value,
        "title": s.title,
        "library_title": s.library_title or s.title,
        "url": s.url,
        "cover": f"/api/series/{s.id}/cover",
        "cover_url": s.cover_url,
        "description": s.description,
        "authors": s.authors or [],
        "artists": s.artists or [],
        "genres": s.genres or [],
        "tags": s.tags or [],
        "rating": s.rating,
        "publishers": s.publishers or [],
        "alt_titles": s.alt_titles or [],
        "status": s.status.value,
        "type": s.series_type,
        "year": s.year,
        "latest_chapter": s.latest_chapter,
        "monitored": s.monitored,
        "preferred_source": s.preferred_source,
        "adult": bool(s.adult),
        "adult_source": "manual" if s.adult_manual else "auto",
        "folder": s.folder,
        "added_at": s.added_at,
        "last_checked_at": s.last_checked_at,
        "sources": sources,
        **(stats or {}),
    }


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime):
        return o.isoformat()  # as FastAPI writes them
    raise TypeError(f"Cannot write {type(o).__name__} as JSON")


def to_json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=_json_default).encode("utf-8")


@dataclass
class Payload:
    """One answer, ready to send. Stored gzipped in RAM (~5x smaller); plain JSON is decoded on demand."""

    _gzip: bytes
    etag: str

    @classmethod
    def of(cls, data: Any) -> "Payload":
        body = to_json(data)
        etag = 'W/"' + hashlib.blake2b(body, digest_size=10).hexdigest() + '"'
        return cls(gzip.compress(body, compresslevel=6, mtime=0), etag)

    @property
    def gzipped(self) -> bytes:
        return self._gzip

    @property
    def body(self) -> bytes:
        return gzip.decompress(self._gzip)


@dataclass
class Snapshot:
    """The library at one moment: every series the way ``/api/series`` returns it."""

    version: int
    built: float
    items: list[dict]
    custom: list[dict]  # the custom filters, as /api/customfilter returns them
    _payloads: dict[tuple, Payload] = field(default_factory=dict)
    _filter_info: dict | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def fields(self) -> set[str]:
        return set(self.items[0]) if self.items else set()

    def payload(self, filter_key: str | int | None = None, fields: tuple[str, ...] | None = None) -> Payload:
        """The list as JSON: one filter's series only, and only some keys, when asked."""
        key = (filter_key, fields)
        with self._lock:
            hit = self._payloads.get(key)
            if hit is None:
                rows = self.items if filter_key is None else [x for x in self.items if filter_key in x["filters"]]
                if fields is not None:
                    rows = [{k: x[k] for k in fields if k in x} for x in rows]
                if len(self._payloads) >= MAX_PAYLOADS:  # an API client trying many field sets
                    self._payloads.pop(next(iter(self._payloads)))
                hit = self._payloads[key] = Payload.of(rows)
            return hit

    def filter_info(self) -> dict:
        """What ``/api/filters`` adds to the fixed description of the filters."""
        with self._lock:
            if self._filter_info is None:
                counts: dict[str, int] = {}
                for s in self.items:
                    for k in s["filters"]:
                        counts[str(k)] = counts.get(str(k), 0) + 1
                self._filter_info = {"options": filters.field_options(self.items), "custom": self.custom,
                                     "counts": counts, "total": len(self.items)}
            return self._filter_info


class LibraryList:
    """Builds the library list when the database changed since the last one, and hands out the kept one otherwise."""

    def __init__(self, lib) -> None:
        self.lib = lib
        self._lock = threading.Lock()
        self._snaps: dict[bool, Snapshot] = {}
        self._watch: sqlite3.Connection | None = None
        self._last_access = 0.0
        self.builds = 0  # how many times the list was built (for the tests and the curious)

    def _data_version(self) -> int:
        """A number that moves when any other connection commits to the database."""
        if self._watch is None:
            # Its own connection, kept open: the number only compares within one connection.
            self._watch = sqlite3.connect(str(self.lib.settings.db_path), check_same_thread=False, timeout=30)
            weakref.finalize(self, self._watch.close)
        # fetchall, not fetchone: the statement must finish, or it keeps a read open on the database.
        return self._watch.execute("PRAGMA data_version").fetchall()[0][0]

    def close(self) -> None:
        with self._lock:
            if self._watch is not None:
                self._watch.close()
                self._watch = None
            self._snaps.clear()

    def evict_idle(self, max_idle: float = IDLE_EVICT) -> bool:
        """Drop cached snapshots when nobody has read the library list recently."""
        with self._lock:
            if self._snaps and time.monotonic() - self._last_access >= max_idle:
                self._snaps.clear()
                return True
            return False

    def get(self, hide_adult: bool = False) -> Snapshot:
        """The current list; without the 18+ series when ``hide_adult``."""
        with self._lock:  # a second request waits for the first one's list instead of building its own
            now = time.monotonic()
            self._last_access = now
            version = self._data_version()
            snap = self._snaps.get(hide_adult)
            if snap is None or snap.version != version or now - snap.built > MAX_AGE:
                # Free any previous snapshot before allocating the new one so peak RAM never doubles.
                self._snaps.clear()
                snap = self._snaps[hide_adult] = self._build(hide_adult, version)
                self.builds += 1
            return snap

    def _build(self, hide_adult: bool, version: int) -> Snapshot:
        with self.lib.Session() as session:
            counts, latest = filters.chapter_counts_and_latest(session)
            custom = list(session.scalars(select(CustomFilter).where(CustomFilter.type == "series")
                                          .order_by(CustomFilter.id)))
            sites: dict[int, list[str]] = {}
            for sid, source in session.execute(
                    select(SeriesSource.series_id, SeriesSource.source)
                    .where(SeriesSource.source_series_id.is_not(None))
                    .order_by(SeriesSource.series_id, SeriesSource.source)):
                sites.setdefault(sid, []).append(source)
            # Columns, not Series objects: a thousand of those (and their site links) took as long as the counting.
            q = select(*_COLUMNS).order_by(func.lower(Series.title))
            if hide_adult:
                q = q.where(Series.adult.is_not(True))
            rows = session.execute(q).all()
        conds = [(f.id, f.filters) for f in custom]
        now = datetime.now(timezone.utc)
        items = []
        for s in rows:
            item = series_item(s, sites.get(s.id, []),
                               {**counts.get(s.id, filters.EMPTY_COUNTS), "latest_chapter_at": latest.get(s.id)})
            item["filters"] = filters.matching_filters(item, conds, now)
            items.append(item)
        return Snapshot(version, time.monotonic(), items,
                        [{"id": f.id, "type": f.type, "label": f.label, "filters": f.filters} for f in custom])
