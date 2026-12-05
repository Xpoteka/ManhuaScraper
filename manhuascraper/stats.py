"""Library statistics for the Statistics page (``GET /api/stats``)."""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections import Counter
from collections.abc import Collection
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select

from . import filters
from .db import Chapter, DownloadState, Event, IndexState, Series, SeriesSource

#: How long the measured size of the CBZ files is reused, in seconds. Measuring
#: means one ``stat`` per downloaded chapter, which is slow on big libraries.
SIZE_TTL = 600

_size_lock = threading.Lock()
_size_cache: dict[str, tuple[float, dict]] = {}


def _measure_files(library_dir: Path, rows: list[tuple[int, str]]) -> dict:
    """Total and per-series size of the downloaded CBZ files that still exist."""
    total, per_series, missing = 0, Counter(), 0
    for series_id, rel in rows:
        try:
            size = os.stat(library_dir / rel).st_size
        except OSError:
            missing += 1
            continue
        total += size
        per_series[series_id] += size
    return {"total": total, "per_series": dict(per_series), "missing_files": missing,
            "measured_at": datetime.now(timezone.utc).isoformat()}


def file_sizes(lib, refresh: bool = False) -> dict:
    key = str(lib.settings.library_dir)
    with _size_lock:
        hit = _size_cache.get(key)
        if hit and not refresh and time.monotonic() - hit[0] < SIZE_TTL:
            return hit[1]
        with lib.Session() as session:
            rows = session.execute(
                select(Chapter.series_id, Chapter.file_path)
                .where(Chapter.state == DownloadState.DOWNLOADED, Chapter.file_path.is_not(None))
            ).all()
        data = _measure_files(lib.settings.library_dir, rows)
        _size_cache[key] = (time.monotonic(), data)
        return data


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
    since = (now - timedelta(days=days - 1)).date()
    with lib.Session() as session:
        series = session.execute(
            select(Series.id, Series.title, Series.status, Series.monitored, Series.series_type, Series.genres,
                   Series.index_state)
        ).all()
        states = dict(session.execute(select(Chapter.state, func.count()).group_by(Chapter.state)).all())
        locked = session.scalar(select(func.count()).select_from(Chapter).where(Chapter.locked.is_(True))) or 0
        ignored = session.scalar(select(func.count()).select_from(Chapter).where(Chapter.ignored.is_(True))) or 0
        pages = session.scalar(select(func.sum(Chapter.page_count)).where(Chapter.state == DownloadState.DOWNLOADED)) or 0
        by_series = filters.chapter_counts(session)
        downloaded_from = dict(session.execute(
            select(Chapter.downloaded_from, func.count())
            .where(Chapter.state == DownloadState.DOWNLOADED).group_by(Chapter.downloaded_from)
        ).all())
        linked = dict(session.execute(
            select(SeriesSource.source, func.count())
            .where(SeriesSource.source_series_id.is_not(None)).group_by(SeriesSource.source)
        ).all())
        day = func.date(Event.at)
        activity = session.execute(
            select(day, Event.kind, func.count())
            .where(Event.kind.in_(["downloaded", "failed"]), Event.at >= datetime.combine(since, datetime.min.time(), timezone.utc))
            .group_by(day, Event.kind)
        ).all()
        added = session.execute(select(func.date(Series.added_at), func.count()).group_by(func.date(Series.added_at))).all()

    sizes = file_sizes(lib, refresh_sizes)
    titles = {sid: title for sid, title, *_ in series}
    monitored = {s.id: s.monitored for s in series}

    per_day = {(since + timedelta(days=i)).isoformat(): {"downloaded": 0, "failed": 0} for i in range(days)}
    for d, kind, n in activity:
        if d in per_day:
            per_day[d][kind] = n

    genres = Counter(g for sid, *_, gs, _ in series if sid not in hidden for g in (gs or []))
    sites = sorted(set(linked) | {k for k in downloaded_from if k})
    downloaded = states.get(DownloadState.DOWNLOADED, 0)

    largest = sorted(((sid, n) for sid, n in sizes["per_series"].items() if sid not in hidden),
                     key=lambda kv: kv[1], reverse=True)[:10]
    return {
        "series": {
            "total": len(series),
            "monitored": sum(1 for s in series if s.monitored),
            "by_status": dict(Counter(s.status.value for s in series)),
            "by_type": dict(Counter((s.series_type or "unknown") for s in series)),
            "needs_match": sum(1 for s in series if s.index_state == IndexState.REVIEW),
            "matching": sum(1 for s in series if s.index_state == IndexState.PENDING),
            "complete": sum(1 for c in by_series.values() if filters.all_downloaded(c)),
        },
        "chapters": {
            "total": sum(states.values()),
            "by_state": {s.value: states.get(s, 0) for s in DownloadState},
            "locked": locked,
            "ignored": ignored,
            # What Wanted > Missing lists: downloadable chapters of monitored series, not queued yet.
            "missing": sum(c["missing_count"] for sid, c in by_series.items() if monitored.get(sid)),
            # Chapters a complete library has: not locked, ignored or gone from every site.
            "available": sum(c["available_count"] for c in by_series.values()),
            "pages": int(pages),
        },
        "sites": [{"source": k, "series": linked.get(k, 0), "downloaded": downloaded_from.get(k, 0)} for k in sites],
        "unknown_site_downloads": downloaded_from.get(None, 0),
        "files": {
            "size": sizes["total"],
            "average_chapter": sizes["total"] // downloaded if downloaded else 0,
            "missing_files": sizes["missing_files"],
            "measured_at": sizes["measured_at"],
            "largest": [{"series_id": sid, "title": titles.get(sid, "?"), "size": size,
                         "chapters": by_series.get(sid, {}).get("downloaded_count", 0)} for sid, size in largest],
        },
        "disk": _disk(lib.settings.library_dir),
        "activity": [{"date": d, **v} for d, v in per_day.items()],
        "added": sorted(({"date": d, "count": n} for d, n in added if d), key=lambda x: x["date"]),
        "genres": [{"genre": g, "count": n} for g, n in genres.most_common(12)],
    }
