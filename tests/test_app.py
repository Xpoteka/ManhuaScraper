"""End-to-end runs of the library, downloader and web API with the demo site."""

import io
import time
import zipfile

from conftest import drain
from fastapi.testclient import TestClient
from PIL import Image

from manhuascraper.db import Series
from manhuascraper.downloader import chapter_filename, unscramble
from manhuascraper.service import MonitorMode
from manhuascraper.sources.base import TileLayout
from manhuascraper.web import create_app


def test_add_download_and_monitor(library, demo_site):
    library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    folder = library.settings.library_dir / "The Tower Return"
    cbz = folder / chapter_filename("The Tower: Return?", 1)
    with zipfile.ZipFile(cbz) as zf:
        assert zf.namelist() == ["001.png", "002.png", "003.png", "ComicInfo.xml"]
        xml = zf.read("ComicInfo.xml").decode()
        assert "<Series>The Tower: Return?</Series>" in xml and "<Number>1</Number>" in xml
        assert "<Summary>From the index</Summary>" in xml  # metadata from the indexer
    assert not (folder / chapter_filename("The Tower: Return?", 99)).exists()  # locked

    # A new chapter appears on the site: the monitor queues and downloads it.
    demo_site.state.chapters.append(4.0)
    assert library.refresh_all() == 1
    drain(library)
    assert (folder / chapter_filename("The Tower: Return?", 4)).exists()


def test_web_api_walkthrough(library):
    client = TestClient(create_app(library, start_background=False, auth=False))
    res = client.get("/api/search", params={"source": "demo", "q": "tower"}).json()
    assert res[0]["series_id"] == "tower" and res[0]["library_id"] is None

    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"}).json()["id"]
    assert client.get("/api/search", params={"source": "demo", "q": "tower"}).json()[0]["library_id"] == sid
    assert client.get("/api/queue").json()["total"] == 3

    drain(library)
    series = client.get("/api/series").json()[0]
    assert series["downloaded_count"] == 3 and series["locked_count"] == 1
    for _ in range(50):  # the cover is saved in the background
        if client.get(f"/api/series/{sid}/cover", follow_redirects=False).status_code == 200:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("cover was never saved")
    assert any(e["kind"] == "downloaded" for e in client.get("/api/history").json())

    folder = library.settings.library_dir / "The Tower Return"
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


def test_new_series_never_reuses_an_existing_folder(library):
    (library.settings.library_dir / "The Tower Return").mkdir(parents=True)
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session() as s:
        assert s.get(Series, sid).folder == "The Tower Return (2)"
