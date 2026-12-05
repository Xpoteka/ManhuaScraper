"""Per-series chapter counts and the library filters built on them.

Every number the library shows (progress bars, filters, sorts, footer totals,
statistics) comes from :func:`chapter_counts`, so they all agree on what
"missing" means:

* **missing**: not downloaded, not queued, not failed, and at least one site
  offers it for free right now, so it can be downloaded. Chapters waiting in
  the download queue are *queued*, not missing.
* **unavailable**: known, but no site offers it any more (the site entry was
  unlinked, or its copy blocked). It cannot be downloaded, so it never counts
  as missing and is left out of the progress total.
* **queued**: waiting in the download queue (or downloading right now).
  **retrying** is the part of it that failed once and waits for another try;
  those series show under "Has failures" too.
* **locked** / **ignored**: early access on every site, or skipped by the user.
* **available**: what a complete series has on disk: everything except locked,
  ignored and unavailable chapters.
"""

from __future__ import annotations

from typing import Callable

from sqlalchemy import case, exists, func, select

from .db import Chapter, ChapterRelease, DownloadState


def chapter_counts(session, series_id: int | None = None) -> dict[int, dict[str, int]]:
    """Chapter counts per series id. Series without chapters are absent."""
    on_site = exists().where(ChapterRelease.chapter_id == Chapter.id, ChapterRelease.blocked.is_(False))
    has_release = case((on_site, 1), else_=0)
    had_error = case((Chapter.error.is_not(None), 1), else_=0)
    keys = (Chapter.series_id, Chapter.state, Chapter.locked, Chapter.ignored, has_release, had_error)
    q = select(*keys, func.count()).group_by(*keys)
    if series_id is not None:
        q = q.where(Chapter.series_id == series_id)
    out: dict[int, dict[str, int]] = {}
    for sid, state, locked, ignored, released, error, n in session.execute(q):
        c = out.setdefault(sid, dict.fromkeys(COUNT_KEYS, 0))
        c["chapter_count"] += n
        if state == DownloadState.DOWNLOADED:
            c["downloaded_count"] += n
        elif ignored:
            c["ignored_count"] += n
        elif locked or state == DownloadState.SKIPPED:
            c["locked_count"] += n
        elif not released:
            c["unavailable_count"] += n
        elif state == DownloadState.MISSING:
            c["missing_count"] += n
        if state in (DownloadState.QUEUED, DownloadState.DOWNLOADING):
            c["queued_count"] += n
            if error and state == DownloadState.QUEUED:
                c["retrying_count"] += n  # failed, and queued again for another try
        elif state == DownloadState.FAILED:
            c["failed_count"] += n
    for c in out.values():
        c["available_count"] = c["chapter_count"] - c["ignored_count"] - c["locked_count"] - c["unavailable_count"]
    return out


COUNT_KEYS = ("chapter_count", "downloaded_count", "missing_count", "queued_count", "retrying_count", "failed_count",
              "locked_count", "ignored_count", "unavailable_count", "available_count")
EMPTY_COUNTS = dict.fromkeys(COUNT_KEYS, 0)


def all_downloaded(s: dict) -> bool:
    """Every chapter that can be downloaded is on disk (and there is at least one)."""
    return s["available_count"] > 0 and s["downloaded_count"] >= s["available_count"]


#: Library filters: key -> (label, test on a series as /api/series returns it).
LIBRARY_FILTERS: dict[str, tuple[str, Callable[[dict], bool]]] = {
    "all": ("All", lambda s: True),
    "monitored": ("Monitored", lambda s: s["monitored"]),
    "unmonitored": ("Unmonitored", lambda s: not s["monitored"]),
    "ongoing": ("Ongoing", lambda s: s["status"] == "ongoing"),
    "completed": ("Completed", lambda s: s["status"] == "completed"),
    "hiatus": ("On hiatus", lambda s: s["status"] == "hiatus"),
    "cancelled": ("Cancelled", lambda s: s["status"] == "cancelled"),
    "missing": ("Missing chapters", lambda s: s["monitored"] and s["missing_count"] > 0),
    "queued": ("Downloading", lambda s: s["queued_count"] > 0),
    "failed": ("Has failures", lambda s: s["failed_count"] + s["retrying_count"] > 0),
    "downloaded": ("All downloaded", all_downloaded),
    "review": ("Needs a metadata match", lambda s: s["index_state"] == "review"),
    "nosite": ("Not on any site", lambda s: not s["sources"]),
}


def matching_filters(s: dict) -> list[str]:
    """Keys of the library filters a series shows up in."""
    return [k for k, (_, test) in LIBRARY_FILTERS.items() if test(s)]
