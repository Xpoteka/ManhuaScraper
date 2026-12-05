"""The plugin interface for metadata indexers.

An indexer is the single source of truth for *what* a series is: its title,
alternative titles, authors and artists, cover, description, status and how
many chapters exist. It plays the role TVDB plays for Sonarr. Download sites
(:mod:`manhuascraper.sources`) only provide the chapter files.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field

from ..sources.base import SeriesStatus
from ..sources.http import HttpClient


@dataclass
class IndexerSummary:
    """A search result."""

    indexer: str
    indexer_id: str
    title: str
    cover_url: str | None = None
    url: str | None = None
    year: str | None = None
    type: str | None = None  # Manhua, Manhwa, Manga, Novel ...
    latest_chapter: float | None = None
    alt_titles: list[str] = field(default_factory=list)
    description: str | None = None
    adult: bool = False  # 18+ (see manhuascraper.adult)


@dataclass
class IndexerSeries:
    indexer: str
    indexer_id: str
    title: str
    url: str | None = None
    cover_url: str | None = None
    description: str | None = None
    authors: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    alt_titles: list[str] = field(default_factory=list)
    status: SeriesStatus = SeriesStatus.UNKNOWN
    type: str | None = None
    year: str | None = None
    latest_chapter: float | None = None
    adult: bool = False  # 18+ (see manhuascraper.adult)
    tags: list[str] = field(default_factory=list)  # finer than genres, best first
    rating: float | None = None  # out of 10
    publishers: list[dict] = field(default_factory=list)  # {"name", "type"}
    related: list[dict] = field(default_factory=list)  # {"relation", "indexer_id", "title", "url"}


class Indexer(abc.ABC):
    key: str
    name: str
    base_url: str
    rate_limit: float = 1.0
    #: Also return 18+ series in searches. The library sets this from the
    #: "Show 18+ content" setting, for indexers that leave them out by default.
    include_adult: bool = True
    #: Hosts whose images browsers can't load directly (hotlink protection);
    #: the web UI fetches covers from these through the app instead.
    proxied_image_hosts: tuple[str, ...] = ()

    def __init__(self, http: HttpClient | None = None) -> None:
        self.http = http or HttpClient(rate_limit=self.rate_limit)

    @abc.abstractmethod
    def search(self, query: str) -> list[IndexerSummary]:
        """Search by title."""

    @abc.abstractmethod
    def get_series(self, indexer_id: str) -> IndexerSeries:
        """Full metadata of one series."""

    def id_from_url(self, url: str) -> str | None:
        """Turn a link to the indexer's site into an id, so users can paste URLs."""
        return None

    def close(self) -> None:
        self.http.close()
