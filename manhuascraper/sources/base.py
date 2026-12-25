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
    #: When a locked chapter turns free, if the site says (early access).
    free_at: datetime | None = None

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
    #: 18+ according to the site. Genres such as "Adult" or "Smut" count too
    #: (see :mod:`manhuascraper.adult`), so most sites need not set it.
    adult: bool = False


@dataclass
class LatestUpdate:
    """One series on a site's latest-updates page, with the chapters it shows as new (4.4.0).

    ``numbers`` may be empty when the feed only says "updated" (WEBTOON, Asura): the
    series' own chapter list then tells which chapters came out since.
    """

    source: str
    series_id: str
    title: str
    numbers: list[float] = field(default_factory=list)
    #: When the newest of those chapters came out, when the feed says.
    updated_at: datetime | None = None
    alt_titles: list[str] = field(default_factory=list)
    url: str | None = None
    cover_url: str | None = None
    #: 18+ according to the site (None: the site does not say).
    adult: bool | None = None
    #: Untranslated uploads and machine translations are never downloaded.
    raw: bool = False
    machine_translated: bool = False
    #: "manga", "manhwa" or "manhua", when the site says.
    kind: str | None = None
    #: Ids the site knows on metadata indexers, e.g. ``{"mangadex": "...", "mangaupdates": "..."}``.
    ids: dict[str, str] = field(default_factory=dict)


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
    #: A site for 18+ series. Hidden in the UI while "Show 18+ content" is off.
    adult: bool = False
    #: Also return 18+ series in searches, for sites that leave them out by
    #: default. The library sets this from the "Show 18+ content" setting.
    include_adult: bool = True
    #: Sister sites that share their software and uploads name the same network
    #: here: they are not independent witnesses of which chapters a series has.
    network: str | None = None
    #: Max requests per second this source should make to its site or API.
    rate_limit: float = 2.0
    #: The browser whose TLS fingerprint the requests carry (see :class:`HttpClient`).
    #: ``None`` makes a plain client, for sites that turn away browser look-alikes
    #: but let in tools that say who they are (set ``user_agent`` then).
    impersonate: str | None = "chrome"
    #: Sent as ``User-Agent`` instead of the browser's, when set.
    user_agent: str | None = None
    #: Download defaults (the user can change them in Settings): chapters
    #: downloaded at the same time, page images fetched at the same time per
    #: chapter, and page images per second in total. Images usually come from
    #: a CDN, which takes far more traffic than the site itself. Raised in 4.9.0 from 3, 4 and 10:
    #: big libraries outgrew them, and a site that answers "too many requests" still slows us down.
    download_chapters: int = 5
    download_pages: int = 6
    image_rate_limit: float = 20.0

    def __init__(self, http: HttpClient | None = None) -> None:
        self._own_http = http is None
        self.http = http or self._identified(HttpClient(rate_limit=self.rate_limit, impersonate=self.impersonate))
        self._image_http: HttpClient | None = None

    def _identified(self, client: HttpClient) -> HttpClient:
        if self.user_agent:
            client.session.headers["User-Agent"] = self.user_agent
        return client

    @property
    def image_http(self):
        """Client for page images: its own rate limit and a pool of connections.

        A source made with a given client (tests, custom setups) uses that one.
        """
        if not self._own_http:
            return self.http
        if self._image_http is None:
            self._image_http = self._identified(HttpClient(
                rate_limit=self.image_rate_limit, impersonate=self.impersonate,
                pool_size=self.download_chapters * self.download_pages))
        return self._image_http

    def configure_downloads(self, chapters: int, pages: int, images_per_second: float) -> None:
        """Apply the user's download limits for this site."""
        self.download_chapters, self.download_pages, self.image_rate_limit = chapters, pages, images_per_second
        if self._image_http is not None:
            self._image_http.set_rate(images_per_second)
            self._image_http.set_pool_size(chapters * pages)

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

    #: The site has a latest-updates page or API that :meth:`latest` reads (4.4.0).
    has_latest: bool = False

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """Series updated since ``since``, newest first, from the site's latest-updates page or API.

        Feeds that carry no dates (MangaHub, Hentai20) return the first few pages; the caller
        tells new chapters from ones it saw before.
        """
        raise NotImplementedError(f"{self.name} has no latest-updates feed")

    def get_chapters(self, series_id: str) -> list[ChapterInfo]:
        return self.get_series(series_id).chapters

    def prune_idle(self, max_idle: float | None = None) -> int:
        """Close extra idle sessions in this source's HTTP clients without creating unused ones."""
        closed = 0
        for client in (self.http, self._image_http):
            if client is not None and hasattr(client, "prune_idle"):
                closed += client.prune_idle(max_idle)
        return closed

    def close(self) -> None:
        self.http.close()
        if self._image_http is not None:
            self._image_http.close()
