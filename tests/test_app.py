"""End-to-end tests of the library, downloader and web API with a fake site."""

import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from manhuascraper import sources
from manhuascraper.config import Settings
from manhuascraper.db import Chapter, DownloadState
from manhuascraper.downloader import chapter_filename, unscramble
from manhuascraper.service import Library, MonitorMode
from manhuascraper.sources.base import (
    ChapterInfo,
    PageInfo,
    SeriesDetails,
    SeriesStatus,
    SeriesSummary,
    Source,
    TileLayout,
)
from manhuascraper.web import create_app


def png(color, size=(40, 60)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class FakeResp:
    def __init__(self, content):
        self.content = content
        self.status_code = 200


class FakeHttp:
    def __init__(self):
        self.fail_urls = set()

    def get(self, url, **kw):
        if url in self.fail_urls:
            raise RuntimeError("boom")
        return FakeResp(png((10, 20, 30)))

    def close(self):
        pass


class FakeSite(Source):
    key = "fake"
    name = "Fake Site"
    base_url = "https://fake.example"
    chapter_count = 3

    def __init__(self, http=None):
        super().__init__(http or FakeHttp())

    def search(self, query, page=1):
        return [SeriesSummary(self.key, "tower", "The Tower", "https://fake.example/c.png", "https://fake.example/tower")]

    def get_series(self, series_id):
        return SeriesDetails(
            source=self.key, series_id=series_id, title="The Tower: Return?", url="https://fake.example/tower",
            cover_url="https://fake.example/c.png", description="A story", authors=["A"], artists=["B"],
            genres=["Action"], status=SeriesStatus.ONGOING,
            chapters=[ChapterInfo(self.key, series_id, str(n), float(n), f"Ch {n}") for n in range(1, FakeSite.chapter_count + 1)]
            + [ChapterInfo(self.key, series_id, "99", 99.0, "Premium", locked=True)],
        )

    def get_pages(self, chapter):
        return [PageInfo(i, f"https://fake.example/{chapter.chapter_id}/{i}.png") for i in range(3)]


@pytest.fixture
def lib(tmp_path, monkeypatch):
    sources.available()  # load built-ins first
    sources._registry["fake"] = FakeSite
    FakeSite.chapter_count = 3
    library = Library(Settings(data_dir=tmp_path, library_dir=tmp_path / "library"))
    yield library
    library.stop()
    sources._registry.pop("fake", None)


def drain(lib):
    while lib.process_one():
        pass


def test_add_download_and_monitor(lib):
    sid = lib.add_series("fake", "tower", MonitorMode.ALL)
    with lib.Session() as s:
        states = {c.number: c.state for c in s.scalars(__import__("sqlalchemy").select(Chapter))}
    assert states[1.0] == DownloadState.QUEUED and states[99.0] == DownloadState.SKIPPED

    drain(lib)
    folder = lib.settings.library_dir / "The Tower Return"
    cbz = folder / chapter_filename("The Tower: Return?", 1)
    assert cbz.exists()
    with zipfile.ZipFile(cbz) as zf:
        names = zf.namelist()
        assert names == ["001.png", "002.png", "003.png", "ComicInfo.xml"]
        xml = zf.read("ComicInfo.xml").decode()
        assert "<Series>The Tower: Return?</Series>" in xml and "<Number>1</Number>" in xml
        assert "<Writer>A</Writer>" in xml

    # A new chapter appears on the site: the monitor queues and downloads it.
    FakeSite.chapter_count = 4
    assert lib.refresh_all() == 1
    drain(lib)
    assert (folder / chapter_filename("The Tower: Return?", 4)).exists()


def test_future_mode_and_failures(lib):
    sid = lib.add_series("fake", "tower", MonitorMode.FUTURE)
    assert not lib.process_one()  # nothing queued
    src = lib.source("fake")
    src.http.fail_urls.add("https://fake.example/1/0.png")
    lib.app_settings.max_retries = 1
    assert lib.queue_missing(sid) == 3
    drain(lib)
    with lib.Session() as s:
        ch1 = s.scalar(__import__("sqlalchemy").select(Chapter).where(Chapter.number == 1.0))
        assert ch1.state == DownloadState.FAILED and "boom" in ch1.error


def test_web_api(lib):
    client = TestClient(create_app(lib, start_background=False))
    assert any(s["key"] == "fake" for s in client.get("/api/sources").json())
    res = client.get("/api/search", params={"source": "fake", "q": "tower"}).json()
    assert res[0]["series_id"] == "tower" and res[0]["library_id"] is None

    r = client.post("/api/series", json={"source": "fake", "series_id": "tower", "monitor": "all"})
    assert r.status_code == 201
    sid = r.json()["id"]
    assert client.get("/api/search", params={"source": "fake", "q": "tower"}).json()[0]["library_id"] == sid
    assert client.get("/api/queue").json()["total"] == 3

    drain(lib)
    series = client.get("/api/series").json()[0]
    assert series["downloaded_count"] == 3 and series["locked_count"] == 1
    detail = client.get(f"/api/series/{sid}").json()
    assert detail["chapters"][0]["number"] == 99.0  # newest first
    time.sleep(0.2)  # cover is saved in the background
    assert client.get(f"/api/series/{sid}/cover").status_code == 200

    assert client.patch(f"/api/series/{sid}", json={"monitored": False}).json()["monitored"] is False
    assert client.put("/api/settings", json={"check_interval_minutes": 30}).json()["check_interval_minutes"] == 30
    assert client.put("/api/settings", json={"check_interval_minutes": 1}).status_code == 400
    assert any(e["kind"] == "downloaded" for e in client.get("/api/history").json())
    assert "ManhuaScraper" in client.get("/").text
    assert client.get("/api/nope").status_code == 404

    folder = lib.settings.library_dir / "The Tower Return"
    (folder / "from another tool.cbz").write_bytes(b"x")
    assert client.delete(f"/api/series/{sid}", params={"delete_files": True}).status_code == 204
    assert [p.name for p in folder.iterdir()] == ["from another tool.cbz"]


def test_unscramble_restores_tiles():
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    original = Image.new("RGB", (20, 20))
    for i, c in enumerate(colors):
        original.paste(Image.new("RGB", (10, 10), c), ((i % 2) * 10, (i // 2) * 10))
    order = [2, 0, 3, 1]  # source tile i goes to position order[i]
    scrambled = Image.new("RGB", (20, 20))
    for src_i, dst in enumerate(order):
        tile = original.crop(((dst % 2) * 10, (dst // 2) * 10, (dst % 2) * 10 + 10, (dst // 2) * 10 + 10))
        scrambled.paste(tile, ((src_i % 2) * 10, (src_i // 2) * 10))
    buf = io.BytesIO()
    scrambled.save(buf, "PNG")
    out = Image.open(io.BytesIO(unscramble(buf.getvalue(), TileLayout(2, 2, order)))).convert("RGB")
    for i, c in enumerate(colors):
        px = out.getpixel(((i % 2) * 10 + 5, (i // 2) * 10 + 5))
        assert all(abs(a - b) < 8 for a, b in zip(px, c)), (i, px, c)


def test_delete_files_removes_own_folder_but_never_the_library(lib):
    sid = lib.add_series("fake", "tower", MonitorMode.ALL)
    drain(lib)
    folder = lib.settings.library_dir / "The Tower Return"
    assert folder.exists()
    lib.delete_series(sid, delete_files=True)
    assert not folder.exists()
    (lib.settings.library_dir / "other.cbz").write_bytes(b"x")
    lib._delete_series_files(lib.settings.library_dir, ["other.cbz"])
    assert (lib.settings.library_dir / "other.cbz").exists()


def test_new_series_never_reuses_an_existing_folder(lib):
    (lib.settings.library_dir / "The Tower Return").mkdir(parents=True)
    sid = lib.add_series("fake", "tower", MonitorMode.NONE)
    with lib.Session() as s:
        from manhuascraper.db import Series
        assert s.get(Series, sid).folder == "The Tower Return (2)"
