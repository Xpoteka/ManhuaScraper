"""HTTP API for the indexer, site links and per-chapter actions."""

from __future__ import annotations

import pytest
from conftest import drain
from fastapi.testclient import TestClient

from manhuascraper.db import IndexState, Series
from manhuascraper.web import create_app


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


def ids(client, sid):
    return {c["number"]: c["id"] for c in client.get(f"/api/series/{sid}").json()["chapters"]}


def test_indexer_info_and_search(client):
    info = client.get("/api/indexer").json()
    optional = info.pop("optional")
    assert info == {"key": "demoidx", "name": "Demo Index", "url": "https://index.example",
                    "all": [{"key": "demoidx", "name": "Demo Index", "url": "https://index.example"}]}
    # the other installed indexers can be turned on in Settings; none is on in the tests
    assert "demoidx" not in [o["key"] for o in optional] and not any(o["enabled"] for o in optional)
    res = client.get("/api/indexer/search", params={"q": "tower"}).json()
    assert res[0]["indexer_id"] == "1" and res[0]["library_id"] is None
    sid = client.post("/api/series", json={"indexer_id": "1", "monitor": "none"}).json()["id"]
    assert client.get("/api/indexer/search", params={"q": "tower"}).json()[0]["library_id"] == sid
    by_url = client.get("/api/indexer/search", params={"q": "https://index.example/series/1"}).json()
    assert by_url[0]["title"] == "The Tower: Return?"
    assert client.get("/api/indexer/search", params={"q": "https://other.example/x"}).json() == []


def test_indexer_search_error_is_502(client, demo_indexer):
    demo_indexer.state.broken = True
    r = client.get("/api/indexer/search", params={"q": "x"})
    assert r.status_code == 502 and "index is down" in r.json()["detail"]


def test_link_and_unlink_indexer(client, library, demo_indexer):
    from manhuascraper.indexers.base import IndexerSummary

    demo_indexer.state.results = [IndexerSummary("demoidx", "1", "Nope"), IndexerSummary("demoidx", "2", "Also no")]
    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"}).json()["id"]
    assert client.get(f"/api/series/{sid}").json()["index_state"] == "review"
    assert client.get("/api/status").json()["needs_review"] == 1
    d = client.put(f"/api/series/{sid}/indexer", json={"url": "https://index.example/series/2"}).json()
    assert d["index_state"] == "linked" and d["title"] == "Also no"
    assert client.put(f"/api/series/{sid}/indexer", json={}).status_code == 400
    assert client.delete(f"/api/series/{sid}/indexer").json()["index_state"] == "none"
    assert client.put("/api/series/999/indexer", json={"indexer_id": "2"}).status_code == 404


def test_indexer_conflict_is_409_and_merge(client, library):
    a = client.post("/api/series", json={"indexer_id": "1", "monitor": "none"}).json()["id"]
    with library.Session.begin() as s:  # a second copy, as 0.3 libraries can have
        b_row = Series(title="Copy", folder="Copy", index_state=IndexState.NONE)
        s.add(b_row)
        s.flush()
        b = b_row.id
    r = client.put(f"/api/series/{b}/indexer", json={"indexer_id": "1"})
    assert r.status_code == 409 and r.json()["detail"]["series_id"] == a
    assert client.post(f"/api/series/{b}/merge", json={"into": a}).json() == {"id": a}
    assert client.get(f"/api/series/{b}").status_code == 404
    assert client.post(f"/api/series/{a}/merge", json={"into": a}).status_code == 400


def test_source_links_and_preferences(client, library, second_site):
    second_site.state2.title = "Nothing alike"
    sid = client.post("/api/series", json={"indexer_id": "1", "monitor": "none"}).json()["id"]
    d = client.get(f"/api/series/{sid}").json()
    assert {lk["source"]: lk["series_id"] for lk in d["links"]} == {"demo": "tower", "demo2": None}
    d = client.put(f"/api/series/{sid}/sources/demo2", json={"url": "https://two.example/series/tower-two"}).json()
    assert d["new_chapters"] == 1 and d["sources"] == ["demo", "demo2"]
    assert client.put(f"/api/series/{sid}/sources/demo2", json={"url": "https://x.example"}).status_code == 400
    assert client.put(f"/api/series/{sid}/sources/nope", json={"series_id": "x"}).status_code == 404
    assert client.delete(f"/api/series/{sid}/sources/demo2").json()["sources"] == ["demo"]
    second_site.state2.title = "Tower Return"
    assert client.post(f"/api/series/{sid}/sources/demo2/research").json()["sources"] == ["demo", "demo2"]

    assert client.patch(f"/api/series/{sid}", json={"preferred_source": "demo2"}).json()["preferred_source"] == "demo2"
    assert client.patch(f"/api/series/{sid}", json={"preferred_source": ""}).json()["preferred_source"] is None
    assert client.patch(f"/api/series/{sid}", json={"preferred_source": "nope"}).status_code == 400

    hits = client.get("/api/search", params={"source": "demo2", "q": "tower"}).json()
    assert hits[0]["library_id"] == sid


def test_chapter_actions(client, library, second_site):
    sid = client.post("/api/series", json={"indexer_id": "1", "monitor": "none"}).json()["id"]
    ch = ids(client, sid)
    opts = client.get(f"/api/chapters/{ch[3.0]}/options").json()
    assert [o["source"] for o in opts["sources"]] == ["demo", "demo2"] and opts["sources"][0]["release"]["chapter_id"] == "3"
    assert client.get("/api/chapters/999/options").status_code == 404

    r = client.put(f"/api/chapters/{ch[3.0]}/releases/demo2", json={"chapter_id": "4"})
    assert r.status_code == 200
    assert client.put(f"/api/chapters/{ch[3.0]}/releases/demo2", json={}).status_code == 400
    assert client.put(f"/api/chapters/{ch[3.0]}/releases/demo2", json={"chapter_id": "77"}).status_code == 400
    drain(library)
    c3 = next(c for c in client.get(f"/api/series/{sid}").json()["chapters"] if c["number"] == 3.0)
    assert c3["downloaded_from"] == "demo2" and c3["pinned_source"] == "demo2" and c3["state"] == "downloaded"
    assert any(r["manual"] for r in c3["releases"])

    assert client.post(f"/api/chapters/{ch[2.0]}/releases/demo/block", json={}).json() == {"ok": True}
    c2 = next(c for c in client.get(f"/api/series/{sid}").json()["chapters"] if c["number"] == 2.0)
    assert c2["blocked"] == ["demo"] and [r["source"] for r in c2["releases"]] == ["demo2"]
    assert client.put(f"/api/chapters/{ch[2.0]}/pin", json={"source": "demo2"}).status_code == 200
    assert client.put(f"/api/chapters/{ch[2.0]}/pin", json={"source": "nope"}).status_code == 400

    assert client.post("/api/chapters/delete-files", json={"ids": [ch[3.0]]}).json() == {"deleted": 1}
    assert client.post("/api/chapters/ignore", json={"ids": [ch[1.0]]}).json() == {"changed": 1}
    c1 = next(c for c in client.get(f"/api/series/{sid}").json()["chapters"] if c["number"] == 1.0)
    assert c1["ignored"] and c1["state"] == "skipped"
    assert client.post("/api/chapters/ignore", json={"ids": [ch[1.0]], "ignored": False}).json() == {"changed": 1}


def test_settings_source_order(client):
    r = client.put("/api/settings", json={"source_order": ["demo"], "metadata_refresh_hours": 12})
    assert r.json()["source_order"] == ["demo"] and r.json()["metadata_refresh_hours"] == 12
    assert client.put("/api/settings", json={"source_order": ["nope"]}).status_code == 400
    assert client.put("/api/settings", json={"disabled_sources": ["nope"]}).status_code == 400
    assert client.put("/api/settings", json={"metadata_refresh_hours": 0}).status_code == 400
