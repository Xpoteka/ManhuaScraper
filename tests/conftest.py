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

from manhuascraper import sources
from manhuascraper.config import Settings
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
        return [SeriesSummary(self.key, "tower", "The Tower", f"{self.base_url}/c.png", f"{self.base_url}/series/tower")]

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


@pytest.fixture
def demo_site():
    """Registers DemoSite under the key ``demo`` and resets its state."""
    sources.available()  # load the built-in sources first
    DemoSite.state = SiteState()
    sources._registry["demo"] = DemoSite
    yield DemoSite
    sources._registry.pop("demo", None)


@pytest.fixture
def library(tmp_path, demo_site):
    """A Library in a temp folder, without background threads."""
    (tmp_path / "config").mkdir()
    lib = Library(Settings(data_dir=tmp_path / "config", library_dir=tmp_path / "library"))
    yield lib
    lib.stop()


def drain(lib: Library) -> None:
    """Run the download worker until the queue is empty."""
    while lib.process_one():
        pass
