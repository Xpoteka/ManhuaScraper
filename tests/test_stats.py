"""Tests for the statistics endpoint (``GET /api/stats``)."""

from datetime import datetime, timedelta, timezone
import os
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from conftest import drain
from manhuascraper import db, stats
from manhuascraper.db import Chapter, DownloadState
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


def test_file_size_persisted_on_download_and_cleared_on_delete(client, library):
    sid = add(client)
    drain(library)
    with library.Session() as s:
        chs = s.scalars(select(Chapter).where(Chapter.series_id == sid, Chapter.state == DownloadState.DOWNLOADED)).all()
        assert len(chs) == 3
        for ch in chs:
            assert ch.file_size == (library.settings.library_dir / ch.file_path).stat().st_size > 0
        one_id = chs[0].id

    library.delete_chapter_files([one_id])
    with library.Session() as s:
        deleted = s.get(Chapter, one_id)
        assert deleted.file_path is None and deleted.file_size is None
    st = client.get("/api/stats").json()
    assert st["chapters"]["by_state"]["downloaded"] == 2
    assert st["files"]["size"] == sum(p.stat().st_size for p in library.settings.library_dir.rglob("*.cbz"))


def test_backfills_legacy_null_file_sizes_once_without_rescanning(client, library, monkeypatch):
    add(client)
    drain(library)
    on_disk = sum(p.stat().st_size for p in library.settings.library_dir.rglob("*.cbz"))
    # Simulate a database upgraded from an older version where file_size is NULL.
    with library.Session.begin() as s:
        s.execute(update(Chapter).values(file_size=None))

    first = client.get("/api/stats").json()["files"]
    assert first["size"] == on_disk and first["measuring"] is False and first["missing_files"] == 0

    # Once backfilled in SQLite, normal requests never trigger a filesystem scan again.
    def boom(*_a, **_kw):
        raise AssertionError("disk should not be scanned when file_size is already stored")

    monkeypatch.setattr(stats._Measurer, "trigger", boom)
    monkeypatch.setattr(os, "scandir", boom)
    again = client.get("/api/stats").json()["files"]
    assert again["size"] == on_disk and again["measuring"] is False


def test_db_snapshot_cached_across_requests_and_day_ranges(client, library):
    sid = add(client, monitor="none")
    cache = stats._cache_for(library)
    assert cache.builds == 0

    s30 = client.get("/api/stats", params={"days": 30}).json()
    s7 = client.get("/api/stats", params={"days": 7}).json()
    s365 = client.get("/api/stats", params={"days": 365}).json()
    assert len(s30["activity"]) == 30 and len(s7["activity"]) == 7 and len(s365["activity"]) == 365
    assert cache.builds == 1  # one DB pass answered every day range

    # Any database write bumps PRAGMA data_version and triggers a fresh build.
    client.patch(f"/api/series/{sid}", json={"monitored": True})
    updated = client.get("/api/stats").json()
    assert updated["series"]["monitored"] == 1
    assert cache.builds == 2


def test_slow_measurement_returns_immediately_with_progress(client, library, monkeypatch):
    add(client)
    drain(library)
    for cbz in library.settings.library_dir.rglob("*.cbz"):
        cbz.unlink()

    entered = threading.Event()
    release = threading.Event()
    real_scandir = os.scandir

    def slow_scandir(path):
        entered.set()
        release.wait(timeout=5)
        return real_scandir(path)

    monkeypatch.setattr(stats, "MEASURE_WAIT", 0.02)
    monkeypatch.setattr(os, "scandir", slow_scandir)

    t0 = time.monotonic()
    r = client.get("/api/stats", params={"refresh": True}).json()
    elapsed = time.monotonic() - t0
    assert entered.wait(timeout=2)
    assert elapsed < 1.0  # returned within MEASURE_WAIT instead of hanging
    assert r["series"]["total"] == 1 and r["chapters"]["by_state"]["downloaded"] == 3
    assert r["files"]["measuring"] is True
    assert r["files"]["to_measure"] == 3

    release.set()
    measurer = stats._measurer_for(library)
    assert measurer.finished.wait(timeout=5)

    done = client.get("/api/stats").json()
    assert done["files"]["measuring"] is False
    assert done["files"]["size"] == 0 and done["files"]["missing_files"] == 3


def test_events_activity_query_uses_covering_index(library):
    con = sqlite3.connect(str(library.settings.db_path))
    try:
        plan = "\n".join(
            r[3] for r in con.execute(
                "EXPLAIN QUERY PLAN SELECT date(at), kind, count(*) FROM events "
                "WHERE kind IN ('downloaded', 'failed') AND at >= '2026-01-01' "
                "GROUP BY date(at), kind"
            )
        )
    finally:
        con.close()
    assert "ix_events_kind_at" in plan and "COVERING INDEX" in plan


def test_upgrade_adds_file_size_column_and_event_index(tmp_path):
    db_path = tmp_path / "old.db"
    db.make_engine(str(db_path)).dispose()
    # Strip the new column and index to simulate a 4.3.0 database.
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("DROP INDEX ix_events_kind_at")
        con.execute("ALTER TABLE chapters DROP COLUMN file_size")
        con.commit()
    finally:
        con.close()

    engine = db.make_engine(str(db_path))
    engine.dispose()
    con = sqlite3.connect(str(db_path))
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(chapters)")}
        indexes = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        con.close()
    assert "file_size" in cols
    assert "ix_events_kind_at" in indexes


def test_large_library_stats_fast(library):
    """1,000 series, 100,000 chapters, 50,000 events: single pass stays fast and warm cache is instant."""
    now = datetime.now(timezone.utc)
    now_s = now.replace(tzinfo=None).isoformat(sep=" ")
    old_s = (now - timedelta(days=5)).replace(tzinfo=None).isoformat(sep=" ")

    con = sqlite3.connect(str(library.settings.db_path))
    try:
        con.execute("PRAGMA synchronous=OFF")
        con.executemany(
            "INSERT INTO series (id, index_state, title, status, monitored, series_type, genres, authors, artists, alt_titles, added_at) "
            "VALUES (?, 'LINKED', ?, 'ONGOING', ?, 'manhwa', '[\"Action\",\"Fantasy\"]', '[]', '[]', '[]', ?)",
            [(i, f"Series {i}", 1 if i % 2 == 0 else 0, now_s) for i in range(1, 1001)],
        )
        con.executemany(
            "INSERT INTO series_sources (series_id, source, source_series_id, manual) VALUES (?, 'demo', ?, 0)",
            [(i, f"s-{i}") for i in range(1, 1001)],
        )
        # 100 chapters per series = 100,000 chapters (60 downloaded, 30 missing, 10 locked)
        ch_rows = []
        rel_rows = []
        cid = 1
        for sid in range(1, 1001):
            for num in range(1, 101):
                if num <= 60:
                    ch_rows.append((cid, sid, float(num), 0, 0, now_s, "DOWNLOADED", f"Series {sid}/ch{num}.cbz", 5_000_000, 25, "demo"))
                elif num <= 90:
                    ch_rows.append((cid, sid, float(num), 0, 0, now_s, "MISSING", None, None, None, None))
                    rel_rows.append((cid, "demo", f"s-{sid}", f"c-{cid}", float(num), 0, 0, 0, now_s))
                else:
                    ch_rows.append((cid, sid, float(num), 1, 0, now_s, "SKIPPED", None, None, None, None))
                cid += 1
        con.executemany(
            "INSERT INTO chapters (id, series_id, number, locked, ignored, discovered_at, state, file_path, file_size, page_count, downloaded_from) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ch_rows,
        )
        con.executemany(
            "INSERT INTO chapter_releases (chapter_id, source, source_series_id, source_chapter_id, number, locked, manual, blocked, discovered_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rel_rows,
        )
        con.executemany(
            "INSERT INTO events (at, level, kind, message) VALUES (?, 'success', ?, 'ok')",
            [(old_s, "downloaded" if i % 10 else "failed") for i in range(50_000)],
        )
        con.commit()
    finally:
        con.close()

    t0 = time.monotonic()
    st = stats.compute(library, days=30)
    cold = time.monotonic() - t0

    t1 = time.monotonic()
    st365 = stats.compute(library, days=365)
    warm = time.monotonic() - t1

    assert st["series"]["total"] == 1000
    assert st["series"]["monitored"] == 500
    assert st["chapters"]["total"] == 100_000
    assert st["chapters"]["by_state"]["downloaded"] == 60_000
    assert st["chapters"]["missing"] == 15_000  # 500 monitored * 30 missing
    assert st["chapters"]["available"] == 90_000
    assert st["chapters"]["locked"] == 10_000
    assert st["chapters"]["pages"] == 60_000 * 25
    assert st["files"]["size"] == 60_000 * 5_000_000
    assert st["files"]["measuring"] is False
    assert sum(d["downloaded"] for d in st["activity"]) == 45_000
    assert sum(d["failed"] for d in st["activity"]) == 5_000
    assert len(st365["activity"]) == 365
    assert cold < 3.0, f"cold stats took {cold:.3f}s"
    assert warm < 0.05, f"warm stats took {warm:.3f}s"
