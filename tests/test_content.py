"""The content API for ManhuaReader (3.0.0): read-only, with the API key; and the export of 2.x reader state."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile

import pytest
from conftest import drain
from fastapi.testclient import TestClient
from PIL import Image

from manhuascraper import auth as authmod
from manhuascraper import content
from manhuascraper.auth import Auth
from manhuascraper.db import Chapter, Series
from manhuascraper.migrations import _reader_state_to_legacy, migrate
from manhuascraper.web import create_app

PASSWORD = "correct horse"


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch):
    monkeypatch.setattr(authmod, "ITERATIONS", 1000)


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


@pytest.fixture
def series(client, library):
    """A series with chapters 1, 2 and 3 downloaded (3 pages each); 99 is locked."""
    r = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"})
    assert r.status_code == 201, r.text
    drain(library)
    return r.json()["id"]


def chapters(client, sid) -> dict[float, int]:
    return {c["number"]: c["id"] for c in client.get(f"/api/content/series/{sid}").json()["chapter_list"]}


# ------------------------------------------------------------------ access


def test_content_api_needs_the_api_key(library):
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("owner", PASSWORD)
    c = TestClient(app)
    assert c.get("/api/content/server").status_code == 401
    assert c.get("/api/content/series").status_code == 401
    key = app.state.auth.config.api_key
    r = c.get("/api/content/server", headers={"X-Api-Key": key})
    assert r.status_code == 200 and r.json()["app"] == "ManhuaScraper" and r.json()["api"] == content.API_VERSION
    assert c.get("/api/content/series", headers={"X-Api-Key": key}).json() == []
    assert c.get("/api/content/series", headers={"X-Api-Key": "wrong"}).status_code == 401


def test_the_reader_api_and_its_logins_are_gone(library):
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("owner", PASSWORD)
    c = TestClient(app)
    key = {"X-Api-Key": app.state.auth.config.api_key}
    assert c.post("/api/reader/login", json={"username": "owner", "password": PASSWORD}).status_code == 401
    assert c.get("/api/reader/library", headers=key).status_code == 404
    assert c.get("/api/users", headers=key).status_code == 404
    # no CORS: only ManhuaReader's server calls this API, never a browser on another site
    r = c.get("/api/content/server", headers={**key, "Origin": "http://elsewhere"})
    assert "access-control-allow-origin" not in r.headers


def test_updates_newest_first_and_per_series(client, series):
    ups = client.get("/api/content/updates").json()
    assert len(ups) == 3 and {u["series_id"] for u in ups} == {series}
    assert ups[0]["downloaded_at"] and ups[0]["series_title"] and ups[0]["adult"] is False
    assert client.get(f"/api/content/updates?series={series}").json() == ups
    assert client.get("/api/content/updates?series=").json() == []
    assert client.get("/api/content/updates?series=x").status_code == 422


# ------------------------------------------------------------------ library and series


def test_library_lists_series_with_downloads(client, series):
    lib = client.get("/api/content/series").json()
    assert len(lib) == 1
    s = lib[0]
    assert s["id"] == series and [c["number"] for c in s["chapter_list"]] == [1.0, 2.0, 3.0]
    assert s["latest_chapter"] == 3.0 and s["cover"] == f"/api/content/series/{series}/cover"
    assert s["chapter_list"][0]["label"] == "Chapter 1" and s["chapter_list"][0]["pages"] == 3
    assert s["adult"] is False and "progress" not in s and "next" not in s  # no reading state here


def test_library_hides_series_without_downloads_unless_asked(client):
    client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"})
    assert client.get("/api/content/series").json() == []
    assert len(client.get("/api/content/series?all=true").json()) == 1


def test_series_lists_only_downloaded_chapters_oldest_first(client, series):
    s = client.get(f"/api/content/series/{series}").json()
    assert [c["number"] for c in s["chapter_list"]] == [1.0, 2.0, 3.0]
    assert s["total_chapters"] == 4  # 99 is locked, not downloaded
    assert s["chapter_list"][0]["pages"] == 3 and "progress" not in s["chapter_list"][0]
    assert s["description"] and s["authors"]
    assert client.get("/api/content/series/999").status_code == 404


def test_cover(client, series, library):
    r = client.get(f"/api/content/series/{series}/cover")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    with library.Session() as session:
        for p in library.cover_path(session.get(Series, series)).parent.glob("cover.*"):
            p.unlink()
    assert client.get(f"/api/content/series/{series}/cover").status_code == 404


# ------------------------------------------------------------------ chapters and pages


def test_chapter_pages_and_neighbours(client, series):
    ids = chapters(client, series)
    ch = client.get(f"/api/content/chapters/{ids[2.0]}").json()
    assert ch["series_title"] and ch["number"] == 2.0
    assert ch["pages"] == 3 and [p["index"] for p in ch["page_list"]] == [0, 1, 2]
    assert ch["page_list"][0]["width"] == 40 and ch["page_list"][0]["height"] == 60
    assert ch["page_list"][0]["url"] == f"/api/content/chapters/{ids[2.0]}/pages/0?v={ch['version']}"
    assert ch["prev"]["id"] == ids[1.0] and ch["next"]["id"] == ids[3.0]
    first = client.get(f"/api/content/chapters/{ids[1.0]}").json()
    last = client.get(f"/api/content/chapters/{ids[3.0]}").json()
    assert first["prev"] is None and last["next"] is None


def test_page_images_are_cacheable(client, series):
    ids = chapters(client, series)
    url = client.get(f"/api/content/chapters/{ids[1.0]}").json()["page_list"][1]["url"]
    r = client.get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    assert Image.open(io.BytesIO(r.content)).size == (40, 60)
    assert "immutable" in r.headers["cache-control"]
    again = client.get(url, headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert client.get(f"/api/content/chapters/{ids[1.0]}/pages/3").status_code == 404
    assert client.get(f"/api/content/chapters/{ids[1.0]}/pages/-1").status_code == 404


def test_cbz_download(client, series):
    ids = chapters(client, series)
    r = client.get(f"/api/content/chapters/{ids[1.0]}/file")
    assert r.status_code == 200
    assert "ComicInfo.xml" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_not_downloaded_chapters_are_404(client, series, library):
    with library.Session() as session:
        locked = session.query(Chapter).filter_by(series_id=series, number=99.0).one().id
    assert client.get(f"/api/content/chapters/{locked}").status_code == 404
    assert client.get("/api/content/chapters/12345").status_code == 404


def test_page_order_is_natural_and_skips_other_files(tmp_path):
    path = tmp_path / "c.cbz"
    png = io.BytesIO()
    Image.new("RGB", (5, 7)).save(png, "PNG")
    with zipfile.ZipFile(path, "w") as zf:
        for name in ["10.png", "2.png", "1.png", "ComicInfo.xml", "__MACOSX/._1.png", ".hidden.png", "dir/"]:
            zf.writestr(name, png.getvalue())
        zf.writestr("broken.jpg", b"not an image")
    pages = content.chapter_pages(path)
    assert [p[0] for p in pages] == ["1.png", "2.png", "10.png", "broken.jpg"]
    assert pages[0][1:] == (5, 7) and pages[-1][1:] == (None, None)


def test_damaged_cbz_is_a_clear_error(client, series, library):
    ids = chapters(client, series)
    with library.Session() as session:
        path = library._library_file(session.get(Chapter, ids[1.0]).file_path)
    path.write_bytes(b"garbage")
    r = client.get(f"/api/content/chapters/{ids[1.0]}")
    assert r.status_code == 500 and "damaged" in r.json()["detail"]


# ------------------------------------------------------------------ 2.x reader state: kept, exported


def _v24_install(data):
    """auth.json and a database as ManhuaScraper 2.4.1 left them: two users, progress and shelves."""
    data.mkdir(parents=True, exist_ok=True)
    owner_hash = authmod.hash_password(PASSWORD)
    reader_hash = authmod.hash_password("alice password")
    (data / "auth.json").write_text(json.dumps({
        "username": "owner", "password_hash": owner_hash, "api_key": "k" * 32, "secret": "s" * 64,
        "required": "enabled", "next_user_id": 3,
        "users": [
            {"id": 1, "username": "owner", "password_hash": owner_hash, "role": "admin", "allow_adult": True,
             "show_adult": None, "session_nonce": "", "created_at": "2026-12-01T00:00:00+00:00"},
            {"id": 2, "username": "alice", "password_hash": reader_hash, "role": "reader", "allow_adult": True,
             "show_adult": False, "session_nonce": "ab", "created_at": "2026-12-05T00:00:00+00:00"},
        ]}))
    con = sqlite3.connect(data / "manhuascraper.db")
    con.executescript("""
        PRAGMA user_version=1;
        CREATE TABLE series (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE chapters (id INTEGER PRIMARY KEY, series_id INTEGER);
        CREATE TABLE read_progress (user_id INTEGER NOT NULL, chapter_id INTEGER NOT NULL, series_id INTEGER,
            page INTEGER, pages INTEGER, completed BOOLEAN, updated_at DATETIME, PRIMARY KEY (user_id, chapter_id));
        CREATE TABLE reader_shelf (user_id INTEGER NOT NULL, series_id INTEGER NOT NULL, added_at DATETIME,
            PRIMARY KEY (user_id, series_id));
        INSERT INTO series VALUES (7, 'Tower');
        INSERT INTO chapters VALUES (70, 7), (71, 7);
        INSERT INTO read_progress VALUES (1, 70, 7, 11, 12, 1, '2026-12-04 10:00:00.000000'),
                                         (1, 71, 7, 3, 12, 0, '2026-12-05 10:00:00.000000'),
                                         (2, 70, 7, 5, 12, 0, '2026-12-05 11:00:00.000000');
        INSERT INTO reader_shelf VALUES (1, 7, '2026-12-05 09:00:00.000000'), (2, 7, '2026-12-05 09:30:00.000000');
    """)
    con.commit()
    con.close()
    return owner_hash, reader_hash


def test_2x_users_become_one_login_and_are_kept_for_the_reader(tmp_path):
    owner_hash, reader_hash = _v24_install(tmp_path)
    guard = Auth(tmp_path / "auth.json")
    assert guard.owner.username == "owner" and guard.owner.id == 1 and guard.configured
    assert guard.verify("owner", PASSWORD) and not guard.verify("alice", "alice password")
    assert [u["username"] for u in guard.former_users] == ["owner", "alice"]
    saved = json.loads((tmp_path / "auth.json").read_text())
    # a downgrade to 2.4.x still finds its admin
    assert saved["username"] == "owner" and saved["password_hash"] == owner_hash
    assert saved["users"] == [{"id": 1, "username": "owner", "password_hash": owner_hash, "session_nonce": "",
                               "created_at": "2026-12-01T00:00:00+00:00", "role": "admin", "allow_adult": True,
                               "show_adult": None}]
    # read again: nothing moves twice
    again = Auth(tmp_path / "auth.json")
    assert [u["username"] for u in again.former_users] == ["owner", "alice"] and again.owner.username == "owner"


def test_2x_sessions_of_the_owner_keep_working(tmp_path):
    _v24_install(tmp_path)
    old = Auth(tmp_path / "auth.json")
    cookie = old.make_session(remember=True)
    assert Auth(tmp_path / "auth.json").session_user(cookie).username == "owner"


def test_progress_and_shelves_become_legacy_tables_and_are_exported(tmp_path):
    owner_hash, reader_hash = _v24_install(tmp_path)
    db = tmp_path / "manhuascraper.db"
    con = sqlite3.connect(db)
    assert _reader_state_to_legacy(con)
    assert not _reader_state_to_legacy(con)  # once
    con.close()
    tables = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"legacy_read_progress", "legacy_reader_shelf"} <= tables
    assert not {"read_progress", "reader_shelf"} & tables
    out = content.reader_export(db, Auth(tmp_path / "auth.json"))
    users = {u["username"]: u for u in out["users"]}
    assert users["owner"]["password_hash"] == owner_hash and users["owner"]["role"] == "admin"
    assert users["alice"] == {"id": 2, "username": "alice", "password_hash": reader_hash, "role": "reader",
                              "allow_adult": True, "show_adult": False, "created_at": "2026-12-05T00:00:00+00:00"}
    assert [(p["user_id"], p["chapter_id"], p["page"], p["completed"]) for p in out["progress"]] == [
        (1, 70, 11, True), (1, 71, 3, False), (2, 70, 5, False)]
    assert out["progress"][0]["series_id"] == 7 and out["progress"][0]["updated_at"].startswith("2026-12-04")
    assert [(s["user_id"], s["series_id"]) for s in out["shelf"]] == [(1, 7), (2, 7)]


def test_export_of_a_one_user_install(tmp_path, library):
    """Before 2.3.0: one login, progress without user_id. Everything is the login's."""
    with library.Session() as session:
        session.connection().exec_driver_sql(
            "CREATE TABLE legacy_read_progress (chapter_id INTEGER PRIMARY KEY, series_id INTEGER, page INTEGER, "
            "pages INTEGER, completed BOOLEAN, updated_at DATETIME)")
        session.connection().exec_driver_sql(
            "INSERT INTO legacy_read_progress VALUES (5, 1, 2, 9, 0, '2026-12-01 00:00:00')")
        session.commit()
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("owner", PASSWORD)
    c = TestClient(app)
    out = c.get("/api/content/reader-export", headers={"X-Api-Key": app.state.auth.config.api_key}).json()
    assert [u["username"] for u in out["users"]] == ["owner"] and out["users"][0]["role"] == "admin"
    assert out["progress"] == [{"user_id": 1, "chapter_id": 5, "series_id": 1, "page": 2, "pages": 9,
                                "completed": False, "updated_at": "2026-12-01 00:00:00"}]
    assert out["shelf"] == []


def test_start_up_renames_the_2x_tables(library):
    """The real start-up path: a 2.4.x database gets its reader tables renamed by migrate()."""
    with library.Session() as session:
        session.connection().exec_driver_sql("CREATE TABLE read_progress (user_id INTEGER, chapter_id INTEGER, "
                                             "series_id INTEGER, page INTEGER, pages INTEGER, completed BOOLEAN, "
                                             "updated_at DATETIME, PRIMARY KEY (user_id, chapter_id))")
        session.connection().exec_driver_sql("INSERT INTO read_progress VALUES (1, 1, 1, 0, 3, 0, NULL)")
        session.commit()
    assert migrate(library.settings.db_path)
    tables = {r[0] for r in sqlite3.connect(library.settings.db_path).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "legacy_read_progress" in tables and "read_progress" not in tables


def test_fresh_install_exports_nothing(client, library):
    out = client.get("/api/content/reader-export").json()
    assert out["users"] == [] and out["progress"] == [] and out["shelf"] == []
    # nor does an install with a login but no reader state
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("owner", PASSWORD)
    c = TestClient(app)
    out = c.get("/api/content/reader-export", headers={"X-Api-Key": app.state.auth.config.api_key}).json()
    assert out["users"] == []


# ------------------------------------------------------------------ ids for list sync (3.1.0)


def test_ids_for_list_sync(client, series, library):
    from manhuascraper.db import SeriesExtra
    r = client.get("/api/content/ids").json()
    assert len(r) == 1 and r[0]["id"] == series and r[0]["title"]
    assert r[0]["ids"] == {"anilist": None, "mal": None, "mangadex": None, "mangaupdates": None}
    with library.Session.begin() as session:
        s = session.get(Series, series)
        s.indexer, s.indexer_id = "mangaupdates", "15180124327"
        s.alt_titles = ["Tower Climber"]
        session.add(SeriesExtra(series_id=series, anilist_id="105398", mal_id="none", mangadex_id="32d76d19-8a05-4db0-9fc2-e0b0648fe9d0"))
    r = client.get("/api/content/ids").json()[0]
    assert r["ids"] == {"anilist": 105398, "mal": None, "mangadex": "32d76d19-8a05-4db0-9fc2-e0b0648fe9d0", "mangaupdates": 15180124327}
    assert r["alt_titles"] == ["Tower Climber"] and r["adult"] is False
