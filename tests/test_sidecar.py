"""manhua.json in every series folder, the download webhook, and ComicInfo's 18+ rating (4.0.0)."""

from __future__ import annotations

import json
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import drain
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import sidecar, webhook
from manhuascraper.db import Chapter, Series, SeriesExtra
from manhuascraper.service import MonitorMode
from manhuascraper.web import create_app


def folder(lib, sid):
    with lib.Session() as s:
        return sidecar.folder_of(lib.settings.library_dir, s.get(Series, sid))


def read(lib, sid):
    return json.loads((folder(lib, sid) / sidecar.NAME).read_text())


def test_written_after_downloads_with_ids_and_chapters(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    with library.Session.begin() as s:
        series = s.get(Series, sid)
        series.indexer, series.indexer_id, series.alt_titles = "mangaupdates", "123456", ["Tap Return", "The Tower Return"]
        s.add(SeriesExtra(series_id=sid, anilist_id="111", mal_id="222", mangadex_id="md-uuid",
                          chapter_names={"1": {"title": "The Weakest Hunter", "volume": "1"}}))
    assert library.sidecars.write() == 1
    d = read(library, sid)
    assert d["format"] == "manhua-series/1" and d["written_by"].startswith("ManhuaScraper ")
    assert d["updated_at"].endswith("Z")
    assert d["title"] == "The Tower: Return?" and d["alt_titles"] == ["Tap Return", "The Tower Return"]
    assert d["ids"] == {"anilist": 111, "mal": 222, "mangadex": "md-uuid", "mangaupdates": 123456}
    assert d["adult"] is False and d["status"] == "ongoing" and d["scraper"] == {"series_id": sid}
    with library.Session() as s:
        ids = {c.number: c.id for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}
    first = d["chapters"][0]
    assert first == {"file": "The Tower Return - Ch. 0001.cbz", "number": 1, "title": "The Weakest Hunter",
                     "volume": "1", "published_at": None, "scraper_chapter_id": ids[1.0]}
    assert [c["number"] for c in d["chapters"]] == [1, 2, 3]
    # nothing changed: the file is left alone
    before = (folder(library, sid) / sidecar.NAME).stat().st_mtime_ns
    assert library.sidecars.write() == 0
    assert (folder(library, sid) / sidecar.NAME).stat().st_mtime_ns == before
    assert not list(folder(library, sid).glob(".manhua.*"))


def test_no_folder_no_file_and_switch_off(library):
    library._save_cover_async = lambda *a, **k: None  # a cover arriving late would refill the folder emptied below
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    for p in folder(library, sid).glob("*") if folder(library, sid).exists() else []:
        p.unlink()
    if folder(library, sid).exists():
        folder(library, sid).rmdir()
    assert library.sidecars.write() == 0
    assert not folder(library, sid).exists()  # never creates a folder just for the file
    library.app_settings.write_sidecars = False
    library.sidecars.mark(sid)
    assert not library.sidecars._dirty


def test_deleting_a_file_and_the_series(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    library.sidecars.write()
    with library.Session() as s:
        ch = s.scalars(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0)).one()
    library.delete_chapter_files([ch.id])
    assert sid in library.sidecars._dirty
    library.sidecars.write([sid])
    assert [c["number"] for c in read(library, sid)["chapters"]] == [1, 2]
    path = folder(library, sid)
    library.delete_series(sid, delete_files=True)
    assert not path.exists()  # manhua.json does not keep the folder alive


def test_comicinfo_has_18plus_and_mangadex_names(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session.begin() as s:
        s.get(Series, sid).adult = True
        s.add(SeriesExtra(series_id=sid, chapter_names={"1": {"title": "Named", "volume": "2"}}))
        first = s.scalars(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 1.0)).one()
        first.title = None
        cid = first.id
    library.set_chapters_state([cid], True)
    drain(library)
    with library.Session() as s:
        path = library.settings.library_dir / s.get(Chapter, cid).file_path
    xml = zipfile.ZipFile(path).read("ComicInfo.xml").decode()
    assert "<AgeRating>Adults Only 18+</AgeRating>" in xml
    assert "<Title>Named</Title>" in xml and "<Volume>2</Volume>" in xml


class Hook(BaseHTTPRequestHandler):
    got: list = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Hook.got.append((self.headers.get("Authorization"), body))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def hook():
    Hook.got = []
    server = HTTPServer(("127.0.0.1", 0), Hook)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_port}/hook"
    server.shutdown()


def test_webhook_after_download(library, hook):
    library.app_settings.webhook_url, library.app_settings.webhook_secret = hook, "s3cret"
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session() as s:
        cid = s.scalars(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 2.0)).one().id
    library.set_chapters_state([cid], True)
    drain(library)
    for _ in range(100):
        if Hook.got:
            break
        threading.Event().wait(0.05)
    auth, body = Hook.got[0]
    assert auth == "Bearer s3cret"
    assert body["event"] == "chapter.downloaded" and body["app"] == "ManhuaScraper"
    assert body["series"] == {"id": sid, "title": "The Tower: Return?", "folder": "The Tower Return"}
    assert body["chapter"] == {"id": cid, "number": 2.0, "file": "The Tower Return/The Tower Return - Ch. 0002.cbz"}


def test_webhook_settings_and_test_button(library, hook):
    client = TestClient(create_app(library, start_background=False, auth=False))
    assert client.put("/api/settings", json={"webhook_url": "ftp://x"}).status_code == 400
    r = client.put("/api/settings", json={"webhook_url": f" {hook} ", "webhook_secret": " k ", "write_sidecars": False})
    assert r.status_code == 200 and r.json()["webhook_url"] == hook and r.json()["webhook_secret"] == "k"
    assert r.json()["write_sidecars"] is False
    t = client.post("/api/settings/webhook/test", json={"url": hook, "secret": "k"}).json()
    assert t == {"ok": True, "message": "Answered 204"} and Hook.got[-1] == ("Bearer k", {**Hook.got[-1][1], "event": "test"})
    bad = client.post("/api/settings/webhook/test", json={"url": "http://127.0.0.1:9/nothing"}).json()
    assert bad["ok"] is False
    assert client.post("/api/settings/sidecars/write").status_code == 400
    client.put("/api/settings", json={"write_sidecars": True})
    assert client.post("/api/settings/sidecars/write").json() == {"written": 0}


def test_content_api_is_gone(library):
    client = TestClient(create_app(library, start_background=False, auth=False))
    assert client.get("/api/content/server").status_code == 404
    assert client.get("/api/content/series").status_code == 404


def test_check_url():
    assert webhook.check_url("") == ""
    with pytest.raises(ValueError):
        webhook.check_url("javascript:alert(1)")
