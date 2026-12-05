"""The reader API for ManhuaReader (2.1.0): tokens, CORS, library, pages and reading progress."""

from __future__ import annotations

import io
import zipfile

import pytest
from conftest import drain
from fastapi.testclient import TestClient
from PIL import Image

from manhuascraper import auth as authmod
from manhuascraper import reader
from manhuascraper.db import Chapter, Series
from manhuascraper.web import create_app

PASSWORD = "correct horse"
ORIGIN = "http://10.10.10.47:8788"  # the reader's web app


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
    return {c["number"]: c["id"] for c in client.get(f"/api/reader/series/{sid}").json()["chapter_list"]}


# ------------------------------------------------------------------ sign in, tokens and CORS


@pytest.fixture
def secured(library):
    """An app with logins on, a login created, seen from outside the home network."""
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("reader", PASSWORD)
    return TestClient(app, client=("93.184.216.34", 50000))


def test_login_gives_a_token_that_opens_the_reader_api(secured):
    assert secured.get("/api/reader/library").status_code == 401
    server = secured.get("/api/reader/server").json()
    assert server["app"] == "ManhuaScraper" and server["auth"] is True and server["authenticated"] is False
    assert secured.post("/api/reader/login", json={"username": "reader", "password": "nope"}).status_code == 401
    r = secured.post("/api/reader/login", json={"username": "READER", "password": PASSWORD, "device": "Pixel"})
    assert r.status_code == 200
    token = r.json()["token"]
    assert r.json()["expires_in"] == authmod.DEVICE_SECONDS
    headers = {"Authorization": f"Bearer {token}"}
    assert secured.get("/api/reader/library", headers=headers).status_code == 200
    assert secured.get("/api/reader/me", headers=headers).json()["via"] == "token"
    assert secured.get("/api/reader/server", headers=headers).json()["authenticated"] is True
    # images can't send headers: ?token= works for GET only
    assert secured.get(f"/api/reader/library?token={token}").status_code == 200
    assert secured.post(f"/api/reader/progress?token={token}", json={}).status_code == 401
    # the token also works on the rest of the API, like a cookie
    assert secured.get("/api/status", headers=headers).status_code == 200


def test_log_out_everywhere_and_new_password_end_device_tokens(secured):
    token = secured.post("/api/reader/login", json={"username": "reader", "password": PASSWORD}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    secured.app.state.auth.log_out_everywhere()
    assert secured.get("/api/reader/me", headers=headers).status_code == 401


def test_api_key_works_as_a_token(secured):
    key = secured.app.state.auth.config.api_key
    assert secured.get("/api/reader/me", headers={"Authorization": f"Bearer {key}"}).status_code == 200


def test_login_before_any_login_exists_says_so(library):
    c = TestClient(create_app(library, start_background=False, auth=True))
    r = c.post("/api/reader/login", json={"username": "a", "password": "b" * 8})
    assert r.status_code == 409 and "Create a login" in r.json()["detail"]


def test_wrong_passwords_lock_out(secured, monkeypatch):
    monkeypatch.setattr(authmod, "MAX_FAILURES", 2)
    for _ in range(2):
        secured.post("/api/reader/login", json={"username": "reader", "password": "nope"})
    r = secured.post("/api/reader/login", json={"username": "reader", "password": PASSWORD})
    assert r.status_code == 429 and "Retry-After" in r.headers


def test_without_app_logins_no_token_is_needed(client):
    assert client.post("/api/reader/login", json={}).json()["token"] is None
    assert client.get("/api/reader/library").status_code == 200


def test_cors_preflight_and_headers_on_reader_paths_only(secured):
    r = secured.options("/api/reader/library", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET",
                                                        "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 204
    assert r.headers["access-control-allow-origin"] == "*"
    assert "Authorization" in r.headers["access-control-allow-headers"]
    assert "access-control-allow-credentials" not in r.headers
    r = secured.get("/api/reader/library", headers={"Origin": ORIGIN})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "*"  # readable error
    assert "access-control-allow-origin" not in secured.get("/api/status", headers={"Origin": ORIGIN}).headers


def test_other_sites_never_ride_on_the_cookie_or_the_home_network(library):
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("reader", PASSWORD, required=authmod.REQUIRED_NOT_LOCAL)
    home = TestClient(app, client=("192.168.1.20", 50000))
    assert home.get("/api/reader/library").status_code == 200  # same origin, home network: let in
    assert home.get("/api/reader/library", headers={"Origin": "http://evil.example"}).status_code == 401
    assert home.get("/api/reader/library", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 401
    # same-origin requests from ManhuaScraper's own page still work
    assert home.get("/api/reader/library", headers={"Origin": "http://testserver"}).status_code == 200
    browser = TestClient(app, client=("93.184.216.34", 50000))
    browser.post("/api/auth/login", json={"username": "reader", "password": PASSWORD})
    assert browser.get("/api/reader/library").status_code == 200
    assert browser.get("/api/reader/library", headers={"Origin": "http://evil.example"}).status_code == 401


def test_request_token_and_cross_origin_helpers():
    from starlette.requests import Request

    def req(headers, method="GET", query=b""):
        return Request({"type": "http", "method": method, "path": "/", "query_string": query,
                        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})

    assert reader.request_token(req({"Authorization": "Bearer abc"})) == "abc"
    assert reader.request_token(req({"Authorization": "Basic abc"})) is None
    assert reader.request_token(req({}, query=b"token=xyz")) == "xyz"
    assert reader.request_token(req({}, "PUT", b"token=xyz")) is None
    assert reader.is_cross_origin(req({"Origin": "http://a:1", "Host": "a:1"})) is False
    assert reader.is_cross_origin(req({"Origin": "http://b", "Host": "a:1"})) is True
    assert reader.is_cross_origin(req({"Host": "a"})) is False
    assert reader.cors_headers(req({})) == {}


# ------------------------------------------------------------------ library and series


def test_library_lists_series_with_downloads(client, series):
    lib = client.get("/api/reader/library").json()
    assert len(lib) == 1
    s = lib[0]
    assert s["id"] == series and s["chapters"] == 3 and s["unread"] == 3 and s["read"] == 0
    assert s["latest_chapter"] == 3.0 and s["cover"] == f"/api/reader/series/{series}/cover"
    assert s["next"]["number"] == 1.0 and s["next"]["label"] == "Chapter 1"


def test_library_hides_series_without_downloads_unless_asked(client):
    client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"})
    assert client.get("/api/reader/library").json() == []
    assert len(client.get("/api/reader/library?all=true").json()) == 1


def test_series_lists_only_downloaded_chapters_oldest_first(client, series):
    s = client.get(f"/api/reader/series/{series}").json()
    assert [c["number"] for c in s["chapter_list"]] == [1.0, 2.0, 3.0]
    assert s["total_chapters"] == 4  # 99 is locked, not downloaded
    assert s["chapter_list"][0]["pages"] == 3 and s["chapter_list"][0]["progress"] is None
    assert s["description"] and s["authors"]
    assert client.get("/api/reader/series/999").status_code == 404


def test_cover(client, series, library):
    r = client.get(f"/api/reader/series/{series}/cover")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    with library.Session() as session:
        for p in library.cover_path(session.get(Series, series)).parent.glob("cover.*"):
            p.unlink()
    assert client.get(f"/api/reader/series/{series}/cover").status_code == 404


# ------------------------------------------------------------------ chapters and pages


def test_chapter_pages_and_neighbours(client, series):
    ids = chapters(client, series)
    ch = client.get(f"/api/reader/chapters/{ids[2.0]}").json()
    assert ch["series_title"] and ch["number"] == 2.0
    assert [p["index"] for p in ch["pages"]] == [0, 1, 2]
    assert ch["pages"][0]["width"] == 40 and ch["pages"][0]["height"] == 60
    assert ch["pages"][0]["url"] == f"/api/reader/chapters/{ids[2.0]}/pages/0?v={ch['version']}"
    assert ch["prev"]["id"] == ids[1.0] and ch["next"]["id"] == ids[3.0]
    first = client.get(f"/api/reader/chapters/{ids[1.0]}").json()
    last = client.get(f"/api/reader/chapters/{ids[3.0]}").json()
    assert first["prev"] is None and last["next"] is None


def test_page_images_are_cacheable(client, series):
    ids = chapters(client, series)
    url = client.get(f"/api/reader/chapters/{ids[1.0]}").json()["pages"][1]["url"]
    r = client.get(url)
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    assert Image.open(io.BytesIO(r.content)).size == (40, 60)
    assert "immutable" in r.headers["cache-control"]
    again = client.get(url, headers={"If-None-Match": r.headers["etag"]})
    assert again.status_code == 304 and again.content == b""
    assert client.get(f"/api/reader/chapters/{ids[1.0]}/pages/3").status_code == 404
    assert client.get(f"/api/reader/chapters/{ids[1.0]}/pages/-1").status_code == 404


def test_cbz_download(client, series):
    ids = chapters(client, series)
    r = client.get(f"/api/reader/chapters/{ids[1.0]}/file")
    assert r.status_code == 200
    assert "ComicInfo.xml" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_not_downloaded_chapters_are_404(client, series, library):
    with library.Session() as session:
        locked = session.query(Chapter).filter_by(series_id=series, number=99.0).one().id
    assert client.get(f"/api/reader/chapters/{locked}").status_code == 404
    assert client.get("/api/reader/chapters/12345").status_code == 404


def test_page_order_is_natural_and_skips_other_files(tmp_path):
    path = tmp_path / "c.cbz"
    png = io.BytesIO()
    Image.new("RGB", (5, 7)).save(png, "PNG")
    with zipfile.ZipFile(path, "w") as zf:
        for name in ["10.png", "2.png", "1.png", "ComicInfo.xml", "__MACOSX/._1.png", ".hidden.png", "dir/"]:
            zf.writestr(name, png.getvalue())
        zf.writestr("broken.jpg", b"not an image")
    pages = reader.chapter_pages(path)
    assert [p[0] for p in pages] == ["1.png", "2.png", "10.png", "broken.jpg"]
    assert pages[0][1:] == (5, 7) and pages[-1][1:] == (None, None)


def test_damaged_cbz_is_a_clear_error(client, series, library):
    ids = chapters(client, series)
    with library.Session() as session:
        path = library._library_file(session.get(Chapter, ids[1.0]).file_path)
    path.write_bytes(b"garbage")
    r = client.get(f"/api/reader/chapters/{ids[1.0]}")
    assert r.status_code == 500 and "damaged" in r.json()["detail"]


# ------------------------------------------------------------------ progress


def test_progress_is_saved_and_finishing_marks_read(client, series):
    ids = chapters(client, series)
    p = client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 1}).json()
    assert p["page"] == 1 and p["pages"] == 3 and p["completed"] is False
    lib = client.get("/api/reader/library").json()[0]
    assert lib["next"]["id"] == ids[1.0] and lib["next"]["progress"]["page"] == 1 and lib["last_read_at"]
    p = client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 50}).json()  # clamped to the last page
    assert p["page"] == 2 and p["completed"] is True
    # opening a finished chapter again keeps it read
    assert client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 0}).json()["completed"] is True
    lib = client.get("/api/reader/library").json()[0]
    assert lib["read"] == 1 and lib["unread"] == 2 and lib["next"]["id"] == ids[2.0]
    assert client.put(f"/api/reader/progress/{ids[2.0]}", json={"page": 0, "completed": True}).json()["completed"]
    assert client.put("/api/reader/progress/9999", json={"page": 0}).status_code == 404


def test_mark_read_and_unread(client, series):
    ids = chapters(client, series)
    assert client.post("/api/reader/progress", json={"series_id": series, "up_to": 2}).json() == {"changed": 2}
    s = client.get(f"/api/reader/series/{series}").json()
    assert [c["progress"] and c["progress"]["completed"] for c in s["chapter_list"]] == [True, True, None]
    assert s["next"]["id"] == ids[3.0]
    client.post("/api/reader/progress", json={"chapter_ids": [ids[1.0]], "read": False})
    s = client.get(f"/api/reader/series/{series}").json()
    assert s["chapter_list"][0]["progress"] is None and s["read"] == 1
    client.post("/api/reader/progress", json={"series_id": series})
    assert client.get(f"/api/reader/series/{series}").json()["next"] is None  # all read
    assert client.post("/api/reader/progress", json={"series_id": 999}).status_code == 404


def test_continue_reading(client, series):
    assert client.get("/api/reader/continue").json() == []
    ids = chapters(client, series)
    client.put(f"/api/reader/progress/{ids[2.0]}", json={"page": 1})
    cont = client.get("/api/reader/continue").json()
    assert [c["id"] for c in cont] == [series] and cont[0]["next"]["id"] == ids[2.0]
    client.post("/api/reader/progress", json={"series_id": series})
    assert client.get("/api/reader/continue").json() == []  # nothing left to read


def test_updates_lists_recent_downloads(client, series):
    ups = client.get("/api/reader/updates").json()
    assert sorted(u["number"] for u in ups) == [1.0, 2.0, 3.0]
    assert ups[0]["series_id"] == series and ups[0]["downloaded_at"] and ups[0]["cover"]


def test_progress_goes_with_the_series(client, series, library):
    ids = chapters(client, series)
    client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 1})
    client.delete(f"/api/series/{series}")
    from manhuascraper.db import ReadProgress

    with library.Session() as session:
        assert session.query(ReadProgress).count() == 0


# ------------------------------------------------------------------ 18+


def test_hidden_adult_series_are_hidden_from_the_reader(client, series, library):
    ids = chapters(client, series)
    client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 1})
    client.patch(f"/api/series/{series}", json={"adult": True})
    assert client.get("/api/reader/library").json()[0]["adult"] is True  # shown while 18+ is on
    client.put("/api/settings", json={"show_adult": False})
    assert client.get("/api/reader/library").json() == []
    assert client.get("/api/reader/continue").json() == []
    assert client.get("/api/reader/updates").json() == []
    for path in (f"/api/reader/series/{series}", f"/api/reader/series/{series}/cover",
                 f"/api/reader/chapters/{ids[1.0]}", f"/api/reader/chapters/{ids[1.0]}/pages/0",
                 f"/api/reader/chapters/{ids[1.0]}/file"):
        assert client.get(path).status_code == 404, path
    assert client.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 0}).status_code == 404
    assert client.post("/api/reader/progress", json={"chapter_ids": [ids[1.0]]}).json() == {"changed": 0}
    assert client.get("/api/reader/me").json()["show_adult"] is False


# ------------------------------------------------------------------ the user's own library (2.4.0)


def test_own_library_is_separate_from_the_server_library(client, series):
    server = client.get("/api/reader/library").json()
    assert [s["id"] for s in server] == [series] and server[0]["in_library"] is False
    assert client.get("/api/reader/library?scope=mine").json() == []
    assert client.get("/api/reader/library?scope=nope").status_code == 422

    r = client.put(f"/api/reader/shelf/{series}")
    assert r.status_code == 200 and r.json()["in_library"] is True and r.json()["added_at"]
    assert client.put(f"/api/reader/shelf/{series}").json()["added_at"] == r.json()["added_at"]  # adding twice is fine
    mine = client.get("/api/reader/library?scope=mine").json()
    assert [s["id"] for s in mine] == [series] and mine[0]["in_library"] is True
    assert client.get("/api/reader/library").json()[0]["in_library"] is True
    assert client.get(f"/api/reader/series/{series}").json()["in_library"] is True

    assert client.delete(f"/api/reader/shelf/{series}").json()["in_library"] is False
    assert client.get("/api/reader/library?scope=mine").json() == []
    assert client.get(f"/api/reader/series/{series}").json()["in_library"] is False
    assert client.put("/api/reader/shelf/9999").status_code == 404


def test_own_library_keeps_series_without_downloads(client, series, library):
    r = client.post("/api/series", json={"source": "demo", "series_id": "lotus", "monitor": "none"})
    assert r.status_code == 201, r.text
    other = r.json()["id"]
    client.put(f"/api/reader/shelf/{other}")
    assert other not in [s["id"] for s in client.get("/api/reader/library").json()]
    mine = client.get("/api/reader/library?scope=mine").json()
    assert [s["id"] for s in mine] == [other] and mine[0]["chapters"] == 0


def test_updates_for_the_own_library_only(client, series):
    everything = client.get("/api/reader/updates").json()
    assert everything and all(u["in_library"] is False for u in everything)
    assert client.get("/api/reader/updates?scope=mine").json() == []
    client.put(f"/api/reader/shelf/{series}")
    mine = client.get("/api/reader/updates?scope=mine").json()
    assert [u["id"] for u in mine] == [u["id"] for u in everything] and mine[0]["in_library"] is True


def test_deleting_a_series_empties_its_shelf_entry(client, series, library):
    client.put(f"/api/reader/shelf/{series}")
    assert client.delete(f"/api/series/{series}").status_code in (200, 204)
    assert client.get("/api/reader/library?scope=mine").json() == []
