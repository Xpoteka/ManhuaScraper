"""Tests for the statistics endpoint (``GET /api/stats``)."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from conftest import drain
from manhuascraper import stats
from manhuascraper.web import create_app


@pytest.fixture
def client(library):
    stats._size_cache.clear()
    return TestClient(create_app(library, start_background=False, auth=False))


def add(client, monitor="all"):
    r = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": monitor})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_empty_library(client):
    s = client.get("/api/stats").json()
    assert s["series"]["total"] == 0 and s["chapters"]["total"] == 0
    assert s["files"]["size"] == 0 and s["files"]["largest"] == []
    assert len(s["activity"]) == 30 and all(d["downloaded"] == 0 for d in s["activity"])
    assert s["disk"]["total"] > 0


def test_counts_after_downloading(client, library):
    sid = add(client)
    drain(library)
    s = client.get("/api/stats").json()

    assert s["series"] == {**s["series"], "total": 1, "monitored": 1, "by_status": {"ongoing": 1}}
    ch = s["chapters"]
    assert ch["total"] == 4 and ch["by_state"]["downloaded"] == 3 and ch["locked"] == 1
    assert ch["pages"] == 9  # 3 chapters of 3 pages

    assert {"source": "demo", "series": 1, "downloaded": 3} in s["sites"]

    files = s["files"]
    on_disk = sum(p.stat().st_size for p in library.settings.library_dir.rglob("*.cbz"))
    assert files["size"] == on_disk > 0
    assert files["average_chapter"] == on_disk // 3
    assert files["largest"][0]["series_id"] == sid and files["largest"][0]["chapters"] == 3

    today = datetime.now(timezone.utc).date().isoformat()
    assert s["activity"][-1] == {"date": today, "downloaded": 3, "failed": 0}
    assert s["added"] == [{"date": today, "count": 1}]
    assert s["genres"] and s["genres"][0]["count"] == 1


def test_sizes_are_cached_until_refresh(client, library):
    add(client)
    drain(library)
    first = client.get("/api/stats").json()["files"]
    for cbz in library.settings.library_dir.rglob("*.cbz"):
        cbz.unlink()
    assert client.get("/api/stats").json()["files"]["size"] == first["size"]  # cached
    fresh = client.get("/api/stats", params={"refresh": True}).json()["files"]
    assert fresh["size"] == 0 and fresh["missing_files"] == 3


def test_days_parameter(client):
    assert len(client.get("/api/stats", params={"days": 7}).json()["activity"]) == 7
    assert client.get("/api/stats", params={"days": 2}).status_code == 422
