"""HTTP API: status codes, error handling and the JSON the UI relies on."""

from __future__ import annotations

import pytest
from conftest import drain
from fastapi.testclient import TestClient

from manhuascraper.web import create_app


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


def add(client, monitor="all", series_id="tower"):
    r = client.post("/api/series", json={"source": "demo", "series_id": series_id, "monitor": monitor})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def chapter_ids(client, sid):
    return {c["number"]: c["id"] for c in client.get(f"/api/series/{sid}").json()["chapters"]}


# ------------------------------------------------------------------ sources and search


def test_sources_lists_builtins_and_plugins(client):
    keys = {s["key"]: s for s in client.get("/api/sources").json()}
    assert {"mangahub", "asurascans", "demo"} <= set(keys)
    assert keys["demo"] == {"key": "demo", "name": "Demo Site", "url": "https://demo.example", "lang": "en",
                            "enabled": True, "adult": False}
    assert keys["mangahub"]["enabled"] is False  # switched off in the tests


def test_search_unknown_source_is_404(client):
    assert client.get("/api/search", params={"source": "nope", "q": "x"}).status_code == 404


def test_search_site_error_is_502(client, monkeypatch, library):
    def broken(*a, **k):
        raise RuntimeError("cloudflare says no")

    monkeypatch.setattr(library.source("demo"), "search", broken)
    r = client.get("/api/search", params={"source": "demo", "q": "x"})
    assert r.status_code == 502 and "cloudflare says no" in r.json()["detail"]


def test_search_sends_mangadex_covers_through_the_app(client, monkeypatch, library):
    from manhuascraper.sources import SeriesSummary

    cover = "https://uploads.mangadex.org/covers/abc/def.jpg"
    monkeypatch.setattr(library.source("demo"), "search", lambda q, page=1: [
        SeriesSummary("demo", "a", "A", cover, None), SeriesSummary("demo", "b", "B", "https://demo.example/c.png", None)])
    res = client.get("/api/search", params={"source": "demo", "q": "x"}).json()
    assert res[0]["cover_url"].startswith("/api/indexer/image?indexer=mangadex&url=")
    assert res[1]["cover_url"] == "https://demo.example/c.png"


def test_search_by_url(client):
    res = client.get("/api/search", params={"source": "demo", "q": "https://demo.example/series/tower"}).json()
    assert res[0]["series_id"] == "tower" and res[0]["title"] == "The Tower: Return?"


# ------------------------------------------------------------------ series


def test_add_series_validation(client, demo_site):
    bad = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "sometimes"})
    assert bad.status_code == 400
    assert client.post("/api/series", json={"source": "nope", "series_id": "x"}).status_code == 404
    assert client.post("/api/series", json={"source": "demo"}).status_code == 400
    assert client.post("/api/series", json={}).status_code == 400
    demo_site.state.broken = True
    r = client.post("/api/series", json={"source": "demo", "series_id": "tower"})
    assert r.status_code == 502 and "site is down" in r.json()["detail"]


def test_add_defaults_to_monitor_all(client):
    r = client.post("/api/series", json={"source": "demo", "series_id": "tower"})
    assert client.get("/api/queue").json()["total"] == 3
    assert client.get(f"/api/series/{r.json()['id']}").json()["monitored"] is True


def test_series_detail(client):
    sid = add(client)
    d = client.get(f"/api/series/{sid}").json()
    assert d["title"] == "The Tower: Return?" and d["status"] == "ongoing"
    # Metadata comes from the indexer, chapters from the site.
    assert d["authors"] == ["Writer"] and d["artists"] == ["Painter"] and d["genres"] == ["Action", "Fantasy"]
    assert d["index_state"] == "linked" and d["indexer_id"] == "1" and d["latest_chapter"] == 100
    assert d["sources"] == ["demo"] and d["links"][0]["series_id"] == "tower"
    assert d["cover"] == f"/api/series/{sid}/cover"
    assert d["folder"] == "The Tower Return"
    assert [c["number"] for c in d["chapters"]] == [99.0, 3.0, 2.0, 1.0]  # newest first
    ch99 = d["chapters"][0]
    assert ch99["locked"] is True and ch99["state"] == "skipped"
    assert set(ch99) >= {"id", "number", "title", "published_at", "state", "file_path", "page_count", "error",
                         "releases", "ignored", "downloaded_from"}
    assert ch99["releases"][0]["url"] == "https://demo.example/series/tower" or ch99["releases"][0]["source"] == "demo"


def test_series_list_counts(client, library):
    sid = add(client)
    library.source("demo").http.fail_urls.add("https://demo.example/3/0.png")
    library.app_settings.retry_failed = False
    drain(library)
    s = next(x for x in client.get("/api/series").json() if x["id"] == sid)
    assert s["chapter_count"] == 4
    assert s["downloaded_count"] == 2
    assert s["failed_count"] == 1
    assert s["locked_count"] == 1
    assert s["queued_count"] == 0


def test_series_list_is_sorted_by_title_ignoring_case(client, demo_site):
    demo_site.state.title = "beta"
    add(client, series_id="b")
    demo_site.state.title = "Alpha"
    add(client, series_id="a")
    assert [s["title"] for s in client.get("/api/series").json()] == ["Alpha", "beta"]


def test_missing_series_is_404_everywhere(client):
    assert client.get("/api/series/999").status_code == 404
    assert client.patch("/api/series/999", json={"monitored": False}).status_code == 404
    assert client.delete("/api/series/999").status_code == 404
    assert client.post("/api/series/999/refresh").status_code == 404
    assert client.get("/api/series/999/cover").status_code == 404


def test_patch_monitored(client):
    sid = add(client)
    assert client.patch(f"/api/series/{sid}", json={"monitored": False}).json()["monitored"] is False
    # An empty patch changes nothing.
    assert client.patch(f"/api/series/{sid}", json={}).json()["monitored"] is False


def test_refresh_endpoint(client, demo_site):
    sid = add(client, monitor="future")
    demo_site.state.chapters.append(4.0)
    assert client.post(f"/api/series/{sid}/refresh").json() == {"new_chapters": 1}
    assert client.get("/api/queue").json()["total"] == 1
    demo_site.state.broken = True
    assert client.post(f"/api/series/{sid}/refresh").status_code == 502


def test_cover_redirects_to_site_until_downloaded(client, library, monkeypatch):
    monkeypatch.setattr(library, "_save_cover_async", lambda *a, **k: None)
    sid = add(client, monitor="none")
    folder = library.settings.library_dir / "The Tower Return"
    r = client.get(f"/api/series/{sid}/cover", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "https://index.example/cover.png"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "cover.png").write_bytes(b"\x89PNG fake")
    r = client.get(f"/api/series/{sid}/cover")
    assert r.status_code == 200 and r.content == b"\x89PNG fake"


def test_delete_keeps_files_unless_asked(client, library):
    sid = add(client)
    drain(library)
    folder = library.settings.library_dir / "The Tower Return"
    assert client.delete(f"/api/series/{sid}").status_code == 204
    assert len(list(folder.glob("*.cbz"))) == 3
    assert client.get("/api/series").json() == []


# ------------------------------------------------------------------ chapters and queue


def test_queue_and_unqueue_chapters(client):
    sid = add(client, monitor="none")
    ids = chapter_ids(client, sid)
    assert client.post("/api/chapters/queue", json={"ids": [ids[1.0], ids[2.0]]}).json() == {"changed": 2}
    q = client.get("/api/queue").json()
    assert q["total"] == 2 and q["current"] is None
    item = q["items"][0]
    assert item["series_id"] == sid and item["series_title"] == "The Tower: Return?" and item["state"] == "queued"
    assert client.post("/api/chapters/queue", json={"ids": [ids[2.0]], "queue": False}).json() == {"changed": 1}
    assert client.get("/api/queue").json()["total"] == 1


def test_download_missing_endpoint(client):
    sid = add(client, monitor="none")
    assert client.post(f"/api/series/{sid}/download-missing").json() == {"queued": 3}
    assert client.post(f"/api/series/{sid}/download-missing").json() == {"queued": 0}


def test_queue_lists_failed_chapters(client, library):
    sid = add(client, monitor="none")
    library.source("demo").http.fail_urls.add("https://demo.example/2/0.png")
    library.app_settings.retry_failed = False
    client.post(f"/api/series/{sid}/download-missing")
    drain(library)
    failed = client.get("/api/queue").json()["failed"]
    assert [f["number"] for f in failed] == [2.0]
    assert "boom" in failed[0]["error"]


def test_history_filters_and_limits(client, library, demo_site):
    a = add(client)
    demo_site.state.title = "Other"
    b = add(client, series_id="other", monitor="none")
    drain(library)
    all_events = client.get("/api/history").json()
    assert all_events[0]["id"] > all_events[-1]["id"]  # newest first
    assert {e["series_id"] for e in client.get("/api/history", params={"series_id": b}).json()} == {b}
    assert len(client.get("/api/history", params={"limit": 2}).json()) == 2
    assert client.get("/api/history", params={"limit": 5000}).status_code == 422
    assert any(e["kind"] == "downloaded" and e["series_id"] == a for e in all_events)


# ------------------------------------------------------------------ system


def test_settings(client, library):
    s = client.get("/api/settings").json()
    assert s["check_interval_minutes"] == 60 and s["retry_failed"] is True and s["max_retries"] == 3
    assert s["library_dir"] == str(library.settings.library_dir)
    r = client.put("/api/settings", json={"retry_failed": False, "max_retries": 5}).json()
    assert (r["retry_failed"], r["max_retries"], r["check_interval_minutes"]) == (False, 5, 60)
    assert client.put("/api/settings", json={"check_interval_minutes": 4}).status_code == 400
    assert library.app_settings_path.exists()


def test_status_and_check_now(client, library):
    st = client.get("/api/status").json()
    assert st["version"] and st["downloading"] is None
    assert client.post("/api/system/check-now").json() == {"ok": True}
    assert library._wake_monitor.is_set()


def test_ui_is_served_for_unknown_paths_but_not_files_outside_static(client):
    index = client.get("/").text
    assert "ManhuaScraper" in index
    assert client.get("/series/12").text == index  # client-side routes
    assert client.get("/app.css").status_code == 200
    for evil in ("/..%2fweb.py", "/%2e%2e/web.py", "/../../pyproject.toml"):
        r = client.get(evil)
        assert "create_app" not in r.text and "[project]" not in r.text


def test_unknown_api_path_is_404(client):
    assert client.get("/api/does-not-exist").status_code == 404
