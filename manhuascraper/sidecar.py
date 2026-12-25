"""``manhua.json``: what ManhuaScraper knows about a series, written into its folder (4.0.0).

ManhuaScraper only downloads. Reader apps (ManhuaReader, or anything else) read the
library folder on their own; this small file next to the CBZ files spares them the
guessing ManhuaScraper already did: the series' ids on AniList, MyAnimeList,
MangaDex and MangaUpdates, its other titles, 18+, status, and per chapter file
its number, name, volume and release date. Every field is optional and readers
ignore fields they do not know, so the file never becomes a dependency::

    <library>/<Series>/manhua.json

    {"format": "manhua-series/1", "written_by": "ManhuaScraper 4.0.0",
     "updated_at": "...", "title": "...", "alt_titles": [...],
     "ids": {"anilist": 1, "mal": 2, "mangadex": "uuid", "mangaupdates": 3},
     "adult": false, "status": "ongoing", "type": "Manhwa", "year": "2018",
     "latest_chapter": 120, "scraper": {"series_id": 42},
     "chapters": [{"file": "X - Ch. 0001.cbz", "number": 1, "title": null, "volume": null,
                   "published_at": "2018-03-04", "scraper_chapter_id": 901}]}

The ``scraper`` ids only let a reader app carry over state it keyed by
ManhuaScraper's ids before 4.0.0, and link a series to the optional requests and
calendar API.

Files are written atomically (temp file, then rename) and only when something
other than ``updated_at`` changed, so a sweep over the whole library is cheap
and other tools (Komga, Kavita) see no churn. A folder is never created just
for this file: series without a folder (nothing downloaded yet) get none.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from . import __version__, memory
from .config import stored_path
from .db import Chapter, DownloadState, Series, SeriesExtra
from .downloader import safe_name
from .extras import number_key
from .matching import chapter_name

if TYPE_CHECKING:
    from .service import Library

log = logging.getLogger(__name__)

NAME = "manhua.json"
FORMAT = "manhua-series/1"
#: How often every folder is checked (safety sweep for missed writes; active changes mark series directly).
SWEEP_SECONDS = 6 * 3600
#: Series processed per batch during a sweep so memory stays flat on large libraries.
_WRITE_BATCH = 100

_SERIES_COLS = (
    Series.id, Series.title, Series.alt_titles, Series.indexer, Series.indexer_id,
    Series.adult, Series.status, Series.series_type, Series.year, Series.latest_chapter, Series.folder,
)
_EXTRA_COLS = (
    SeriesExtra.series_id, SeriesExtra.anilist_id, SeriesExtra.mal_id,
    SeriesExtra.mangadex_id, SeriesExtra.chapter_names,
)
_CHAPTER_COLS = (
    Chapter.series_id, Chapter.id, Chapter.number, Chapter.title,
    Chapter.published_at, Chapter.state, Chapter.file_path,
)


def _int_id(value: Any) -> int | None:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else None


def _date(dt: datetime | str | None) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt[:10] or None
    return dt.date().isoformat()


def _number(n: float) -> int | float:
    return int(n) if float(n).is_integer() else n


def series_ids(series: Series, extra: SeriesExtra | None) -> dict[str, Any]:
    """The series' ids on the list sites (None when unknown or set to "none")."""
    mangadex = (extra.mangadex_id if extra else None) or None
    if not mangadex and series.indexer == "mangadex":
        mangadex = series.indexer_id
    if mangadex == "none":
        mangadex = None
    ids = {
        "anilist": _int_id(extra.anilist_id if extra else None),
        "mal": _int_id(extra.mal_id if extra else None),
        "mangadex": mangadex,
        "mangaupdates": _int_id(series.indexer_id) if series.indexer == "mangaupdates" else None,
    }
    if series.indexer == "pornhwadb":
        # Only on the series it applies to, so the files of all the others stay as they are.
        ids["pornhwadb"] = _int_id(series.indexer_id)
    return ids


def chapter_volume(c: Chapter, names: dict | None) -> str | None:
    return ((names or {}).get(number_key(c.number)) or {}).get("volume")


def chapter_title(c: Chapter, names: dict | None) -> str | None:
    """The chapter's name from its sites, else from MangaDex. Never just "Chapter 12"."""
    return chapter_name(c.title, c.number) or ((names or {}).get(number_key(c.number)) or {}).get("title")


def folder_of(library_dir: Path, series: Series, latest_dir: Path | None = None,
              extra_roots: dict[int, Path] | None = None) -> Path:
    return stored_path(library_dir, latest_dir, series.folder or safe_name(series.title), extra_roots)


def build(series: Series, extra: SeriesExtra | None, chapters: list[Chapter], folder: Path,
          library_dir: Path, latest_dir: Path | None = None,
          extra_roots: dict[int, Path] | None = None) -> dict[str, Any]:
    """The file's content for ``series`` (without ``updated_at``)."""
    names = (extra.chapter_names if extra else None) or {}
    out_chapters = []
    for c in sorted(chapters, key=lambda c: c.number):
        if c.state != DownloadState.DOWNLOADED or not c.file_path:
            continue
        try:
            rel = stored_path(library_dir, latest_dir, c.file_path, extra_roots).relative_to(folder)
        except ValueError:
            continue  # a file outside the series folder (never written so, but be safe)
        out_chapters.append({
            "file": rel.as_posix(), "number": _number(c.number), "title": chapter_title(c, names),
            "volume": chapter_volume(c, names), "published_at": _date(c.published_at),
            "scraper_chapter_id": c.id,
        })
    status = getattr(series.status, "value", series.status)
    return {
        "format": FORMAT,
        "written_by": f"ManhuaScraper {__version__}",
        "title": series.title,
        "alt_titles": [t for t in (series.alt_titles or []) if t and t != series.title],
        "ids": series_ids(series, extra),
        "adult": bool(series.adult),
        "status": str(status) if status else None,
        "type": series.series_type,
        "year": series.year,
        "latest_chapter": _number(series.latest_chapter) if series.latest_chapter is not None else None,
        "scraper": {"series_id": series.id},
        "chapters": out_chapters,
    }


def write_if_changed(folder: Path, data: dict[str, Any]) -> bool:
    """Write ``data`` (plus ``updated_at``) to ``folder/manhua.json`` when it differs. True if written."""
    path = folder / NAME
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        old.pop("updated_at", None)
        old.pop("written_by", None)
        if old == {k: v for k, v in data.items() if k != "written_by"}:
            return False
    except (OSError, ValueError):
        pass
    body = {"format": data["format"], "written_by": data["written_by"],
            "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            **{k: v for k, v in data.items() if k not in ("format", "written_by")}}
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".manhua.", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True


class Sidecars:
    """Keeps every series folder's ``manhua.json`` up to date, in a background thread."""

    def __init__(self, lib: "Library") -> None:
        self.lib = lib
        self._dirty: set[int] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.last_sweep: datetime | None = None
        self.written = 0  # files written since start

    @property
    def enabled(self) -> bool:
        return bool(self.lib.app_settings.write_sidecars)

    def mark(self, series_id: int) -> None:
        """Write this series' file soon (after a download, a rename ...)."""
        if not self.enabled:
            return
        with self._lock:
            self._dirty.add(series_id)
        self._wake.set()

    def write(self, series_ids: list[int] | None = None) -> int:
        """Write the files of these series (None: every series). Returns how many changed."""
        with self._lock:
            if series_ids is None:
                self._dirty.clear()
            else:
                self._dirty.difference_update(series_ids)
        library_dir, latest_dir = self.lib.settings.library_dir, self.lib.settings.latest_dir
        roots = self.lib.settings.extra_roots
        # First pass: only 3 columns to find which series actually have a folder on disk.
        with self.lib.Session() as session:
            q = select(Series.id, Series.folder, Series.title)
            if series_ids is not None:
                q = q.where(Series.id.in_(series_ids))
            targets: list[tuple[int, Path]] = []
            for sid, folder_rel, title in session.execute(q):
                folder = stored_path(library_dir, latest_dir, folder_rel or safe_name(title), roots)
                if folder.is_dir():
                    targets.append((sid, folder))

        changed = 0
        for i in range(0, len(targets), _WRITE_BATCH):
            batch = targets[i:i + _WRITE_BATCH]
            batch_ids = [sid for sid, _ in batch]
            folders = dict(batch)
            with self.lib.Session() as session:
                series_rows = session.execute(
                    select(*_SERIES_COLS).where(Series.id.in_(batch_ids))
                ).all()
                extras_by_id = {
                    row.series_id: row
                    for row in session.execute(select(*_EXTRA_COLS).where(SeriesExtra.series_id.in_(batch_ids)))
                }
                chapters_by_id: dict[int, list] = {}
                for ch in session.execute(
                    select(*_CHAPTER_COLS)
                    .where(Chapter.series_id.in_(batch_ids),
                           Chapter.state == DownloadState.DOWNLOADED,
                           Chapter.file_path.is_not(None))
                    .order_by(Chapter.series_id, Chapter.number)
                ):
                    chapters_by_id.setdefault(ch.series_id, []).append(ch)
            for s in series_rows:
                folder = folders[s.id]
                try:
                    if write_if_changed(
                        folder,
                        build(s, extras_by_id.get(s.id), chapters_by_id.get(s.id, []), folder,
                              library_dir, latest_dir, roots),
                    ):
                        changed += 1
                except OSError as exc:
                    log.warning("Could not write %s in %s: %s", NAME, folder, exc)
        self.written += changed
        return changed

    def loop(self, stop: threading.Event) -> None:
        """Sweep every folder at start and every few hours; write marked series right away."""
        next_sweep = 0.0
        while not stop.is_set():
            now = datetime.now(timezone.utc).timestamp()
            if self.enabled:
                try:
                    if now >= next_sweep:
                        with self._lock:
                            self._dirty.clear()
                        n = self.write()
                        if n:
                            log.info("Wrote %d %s file(s)", n, NAME)
                        self.last_sweep = datetime.now(timezone.utc)
                        next_sweep = now + SWEEP_SECONDS
                        memory.trim()
                    else:
                        with self._lock:
                            ids, self._dirty = list(self._dirty), set()
                        if ids:
                            self.write(ids)
                except Exception:
                    log.exception("Writing %s failed", NAME)
            timeout = max(1.0, next_sweep - datetime.now(timezone.utc).timestamp()) if self.enabled else 60.0
            if self._wake.wait(timeout=timeout):
                self._wake.clear()
                stop.wait(2)  # let a burst of downloads settle into one write

    def wake(self) -> None:
        self._wake.set()
