"""Shared test helpers: a fake site that never touches the network.

``DemoSite`` is a full :class:`~manhuascraper.sources.Source` whose answers
the tests can change on the fly (chapter list, locked chapters, failing
pages), so the library, downloader, monitor and API can be tested end to end
without the internet.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import pytest
from PIL import Image

from manhuascraper import indexers, sources
from manhuascraper.config import Settings
from manhuascraper.indexers.base import Indexer, IndexerSeries, IndexerSummary
from manhuascraper.service import Library
from manhuascraper.sources.base import (
    ChapterInfo,
    PageInfo,
    SeriesDetails,
    SeriesStatus,
    SeriesSummary,
    Source,
    SourceError,
)


def image_bytes(color=(10, 20, 30), size=(40, 60), fmt="PNG") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, fmt)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, content: bytes = b"", status_code: int = 200, data=None):
        self.content = content
        self.status_code = status_code
        self._data = data
        self.text = content.decode(errors="replace")
        self.headers: dict[str, str] = {}

    def json(self):
        return self._data


class ImageHttp:
    """Serves a small PNG for every URL, except the ones told to fail."""

    def __init__(self):
        self.fail_urls: set[str] = set()
        self.html_urls: set[str] = set()
        self.requests: list[tuple[str, dict]] = []

    def get(self, url, headers=None, **kw):
        self.requests.append((url, headers or {}))
        if url in self.fail_urls:
            raise RuntimeError(f"boom: {url}")
        if url in self.html_urls:
            return FakeResponse(b"<html>Just a moment...</html>")
        return FakeResponse(image_bytes())

    def close(self):
        pass


@dataclass
class SiteState:
    """What the fake site currently shows. Tests change it between calls."""

    title: str = "The Tower: Return?"
    chapters: list[float] = field(default_factory=lambda: [1.0, 2.0, 3.0, 99.0])
    locked: set[float] = field(default_factory=lambda: {99.0})  # subset of chapters
    pages_per_chapter: int = 3
    broken: bool = False  # get_series raises


class DemoSite(Source):
    key = "demo"
    name = "Demo Site"
    base_url = "https://demo.example"
    rate_limit = 0
    state = SiteState()

    def __init__(self, http=None):
        super().__init__(http or ImageHttp())

    def search(self, query, page=1):
        return [SeriesSummary(self.key, "tower", DemoSite.state.title, f"{self.base_url}/c.png", f"{self.base_url}/series/tower")]

    def get_series(self, series_id):
        st = DemoSite.state
        if st.broken:
            raise SourceError("site is down")
        numbers = sorted(set(st.chapters))
        return SeriesDetails(
            source=self.key, series_id=series_id, title=st.title, url=f"{self.base_url}/series/{series_id}",
            cover_url=f"{self.base_url}/c.png", description="A <story> & more", authors=["A"], artists=["B"],
            genres=["Action"], status=SeriesStatus.ONGOING,
            chapters=[ChapterInfo(self.key, series_id, f"{n:g}", n, f"Ch {n:g}", locked=n in st.locked)
                      for n in numbers],
        )

    def get_pages(self, chapter):
        n = DemoSite.state.pages_per_chapter
        return [PageInfo(i, f"{self.base_url}/{chapter.chapter_id}/{i}.png", {"Referer": self.base_url + "/"})
                for i in range(n)]

    def series_id_from_url(self, url):
        prefix = f"{self.base_url}/series/"
        if not url.startswith(prefix):
            return None
        return url[len(prefix):].strip("/") or None


class DemoSite2(DemoSite):
    """A second site with its own chapter list, to test merging and fallback."""

    key = "demo2"
    name = "Demo Two"
    base_url = "https://two.example"
    state2 = SiteState(title="Tower Return", chapters=[2.0, 3.0, 4.0], locked=set())

    def search(self, query, page=1):
        st = DemoSite2.state2
        return [SeriesSummary(self.key, "tower-two", st.title, f"{self.base_url}/c.png", f"{self.base_url}/series/tower-two")]

    def get_series(self, series_id):
        saved = DemoSite.state
        DemoSite.state = DemoSite2.state2
        try:
            d = super().get_series(series_id)
        finally:
            DemoSite.state = saved
        return d


@dataclass
class IndexState:
    title: str = "The Tower: Return?"
    alt_titles: list[str] = field(default_factory=lambda: ["Tower Return"])
    latest_chapter: float | None = 100.0
    results: list[IndexerSummary] | None = None  # None: one hit built from the fields above
    broken: bool = False
    searches: list[str] = field(default_factory=list)


class DemoIndexer(Indexer):
    key = "demoidx"
    name = "Demo Index"
    base_url = "https://index.example"
    rate_limit = 0
    state = IndexState()

    def __init__(self, http=None):
        super().__init__(http or ImageHttp())

    def _summary(self):
        st = DemoIndexer.state
        return IndexerSummary(self.key, "1", st.title, f"{self.base_url}/cover.png", f"{self.base_url}/series/1",
                              "2020", "Manhwa", st.latest_chapter, list(st.alt_titles))

    def search(self, query):
        st = DemoIndexer.state
        st.searches.append(query)
        if st.broken:
            raise SourceError("index is down")
        return list(st.results) if st.results is not None else [self._summary()]

    def get_series(self, indexer_id):
        st = DemoIndexer.state
        if st.broken:
            raise SourceError("index is down")
        hit = next((r for r in (st.results or [self._summary()]) if r.indexer_id == indexer_id), None)
        if hit is None:
            raise SourceError(f"no series {indexer_id}")
        return IndexerSeries(self.key, hit.indexer_id, hit.title, hit.url, hit.cover_url, "From the index",
                             ["Writer"], ["Painter"], ["Action", "Fantasy"], hit.alt_titles, SeriesStatus.ONGOING,
                             hit.type, hit.year, hit.latest_chapter, adult=hit.adult)

    def id_from_url(self, url):
        prefix = f"{self.base_url}/series/"
        return url[len(prefix):] if url.startswith(prefix) else None


@pytest.fixture
def demo_indexer():
    indexers.available()
    DemoIndexer.state = IndexState()
    indexers._registry["demoidx"] = DemoIndexer
    yield DemoIndexer
    indexers._registry.pop("demoidx", None)


@pytest.fixture
def second_site(library):
    """Registers and enables DemoSite2 (key ``demo2``), tried after ``demo``."""
    DemoSite2.state2 = SiteState(title="Tower Return", chapters=[2.0, 3.0, 4.0], locked=set())
    sources._registry["demo2"] = DemoSite2
    library.app_settings.source_order = ["demo", "demo2"]
    yield DemoSite2
    sources._registry.pop("demo2", None)


@pytest.fixture
def demo_site():
    """Registers DemoSite under the key ``demo`` and resets its state."""
    sources.available()  # load the built-in sources first
    DemoSite.state = SiteState()
    sources._registry["demo"] = DemoSite
    yield DemoSite
    sources._registry.pop("demo", None)


def offline_library(tmp_path, only: list[str]) -> Library:
    """A Library that uses the demo indexer and never the real sites."""
    (tmp_path / "config").mkdir(exist_ok=True)
    lib = Library(Settings(data_dir=tmp_path / "config", library_dir=tmp_path / "library"), indexer_key="demoidx")
    lib.app_settings.disabled_sources = [k for k in sources.available() if k not in only and not k.startswith("demo")]
    lib.app_settings.source_order = list(only)
    lib.app_settings.fallback_indexers = []  # tests that want one register their own
    lib.app_settings.extra_metadata = False  # AniList and MangaDex: tests that want them use fakes
    return lib


@pytest.fixture
def library(tmp_path, demo_site, demo_indexer):
    """A Library in a temp folder, without background threads."""
    lib = offline_library(tmp_path, ["demo"])
    yield lib
    lib.stop()


def drain(lib: Library) -> None:
    """Run the download worker until the queue is empty."""
    while lib.process_one():
        pass
