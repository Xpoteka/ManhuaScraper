"""The plugin interface every site scraper implements.

A source only knows how to talk to one website. It turns that site's pages or
API into the plain data classes below. Everything else (the database, the
download queue, the UI) works with these classes and never with a site
directly, so adding a site means adding one module and nothing more.
"""

from __future__ import annotations

import abc
import enum
import re
from dataclasses import dataclass, field
from datetime import datetime

from .http import HttpClient

_CHAPTER_IN_URL = re.compile(r"chapter[-_/ ]?(\d+(?:\.\d+)?)$", re.I)


class SeriesStatus(str, enum.Enum):
    ONGOING = "ongoing"
    COMPLETED = "completed"
    HIATUS = "hiatus"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"

    @classmethod
    def parse(cls, value: str | None) -> "SeriesStatus":
        v = (value or "").strip().lower()
        if v in ("ongoing", "on going", "publishing"):
            return cls.ONGOING
        if v in ("completed", "complete", "finished", "ended"):
            return cls.COMPLETED
        if v in ("hiatus", "on hiatus", "on-hold"):
            return cls.HIATUS
        if v in ("dropped", "axed", "cancelled", "canceled"):
            return cls.CANCELLED
        return cls.UNKNOWN


@dataclass
class SeriesSummary:
    """A search result: just enough to show in a list and to look up details."""

    source: str
    series_id: str  # stable id inside the source (usually the slug)
    title: str
    cover_url: str | None = None
    url: str | None = None


@dataclass
class ChapterInfo:
    source: str
    series_id: str
    chapter_id: str  # stable id inside the source, used to fetch pages
    number: float
    title: str | None = None
    published_at: datetime | None = None
    url: str | None = None
    locked: bool = False  # premium / early-access, cannot be downloaded

    @property
    def number_str(self) -> str:
        n = self.number
        return str(int(n)) if float(n).is_integer() else f"{n:g}"

    @property
    def display_name(self) -> str:
        name = f"Chapter {self.number_str}"
        if self.title and self.title.strip() and self.title.strip().lower() != name.lower():
            name += f" - {self.title.strip()}"
        return name


@dataclass
class SeriesDetails:
    source: str
    series_id: str
    title: str
    url: str | None = None
    cover_url: str | None = None
    description: str | None = None
    authors: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    alt_titles: list[str] = field(default_factory=list)
    status: SeriesStatus = SeriesStatus.UNKNOWN
    chapters: list[ChapterInfo] = field(default_factory=list)


@dataclass
class TileLayout:
    """Some sites scramble images into tiles. ``order[i]`` is where source tile i goes."""

    cols: int
    rows: int
    order: list[int]


@dataclass
class PageInfo:
    index: int
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    tiles: TileLayout | None = None


class SourceError(Exception):
    """Raised when a site answers with something we cannot understand."""


class Source(abc.ABC):
    """Base class for a site scraper.

    Subclasses set the class attributes and implement the four methods.
    """

    #: Short unique key, used in the database and the CLI, e.g. ``"mangahub"``.
    key: str
    #: Human readable name shown in the UI.
    name: str
    #: Homepage of the site.
    base_url: str
    lang: str = "en"
    #: Max requests per second this source should make.
    rate_limit: float = 2.0

    def __init__(self, http: HttpClient | None = None) -> None:
        self.http = http or HttpClient(rate_limit=self.rate_limit)

    @abc.abstractmethod
    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        """Search the site. An empty query should return popular series."""

    @abc.abstractmethod
    def get_series(self, series_id: str) -> SeriesDetails:
        """Fetch full metadata and the complete chapter list of one series."""

    @abc.abstractmethod
    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        """Return every page image of a chapter, in reading order."""

    def series_id_from_url(self, url: str) -> str | None:
        """Turn a link to the site into a series id, so users can paste URLs."""
        return None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        """Turn a link to a chapter page into ``(series_id, chapter number)``.

        The default works for links that end in ``chapter-12``,
        ``chapter/12`` or ``chapter_12.5``; override it for other layouts.
        """
        series_id = self.series_id_from_url(url)
        m = _CHAPTER_IN_URL.search(url.split("?")[0].split("#")[0].rstrip("/"))
        if not series_id or not m:
            return None
        return series_id, float(m.group(1))

    def get_chapters(self, series_id: str) -> list[ChapterInfo]:
        return self.get_series(series_id).chapters

    def close(self) -> None:
        self.http.close()
