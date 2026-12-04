"""Upgrading a 0.3.x database (one site per series) to the indexer layout."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from conftest import drain, offline_library
from sqlalchemy import select

from manhuascraper.db import Chapter, ChapterRelease, DownloadState, Event, IndexState, Series, SeriesSource
from manhuascraper.migrations import migrate
from manhuascraper.service import MonitorMode

SCHEMA = (Path(__file__).parent / "fixtures" / "schema_v0.sql").read_text()


def old_db(path: Path) -> Path:
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    con.execute(
        """INSERT INTO series VALUES (7, 'demo', 'tower', 'The Tower: Return?', 'https://demo.example/series/tower',
           'https://demo.example/c.png', 'old text', '["A"]', '["B"]', '["Action"]', '[]', 'ONGOING', 1,
           'The Tower Return', '2026-12-01 10:00:00', '2026-12-02 10:00:00')"""
    )
    chapters = [
        # id, source_chapter_id, number, state, file
        (10, "1", 1.0, "DOWNLOADED", "The Tower Return/The Tower Return - Ch. 0001.cbz"),
        (11, "2", 2.0, "QUEUED", None),
        (12, "2-dup", 2.0, "MISSING", None),  # listed twice by the site
        (13, "3", 3.0, "DOWNLOADING", None),
        (14, "99", 99.0, "SKIPPED", None),
    ]
    for cid, scid, num, state, file in chapters:
        con.execute(
            "INSERT INTO chapters VALUES (?, 7, ?, ?, ?, ?, NULL, ?, '2026-12-01 10:00:00', ?, "
            "'2026-12-01 10:00:00', ?, ?, NULL)",
            (cid, scid, num, f"Ch {num:g}", f"https://demo.example/{scid}", num == 99.0, state, file,
             12 if file else None),
        )
    con.execute("INSERT INTO events (at, level, kind, series_id, chapter_id, message) VALUES "
                "('2026-12-01 10:00:00', 'info', 'downloaded', 7, 10, 'Ch 1 done')")
    con.execute("INSERT INTO events (at, level, kind, series_id, chapter_id, message) VALUES "
                "('2026-12-01 10:00:00', 'info', 'grabbed', 7, 12, 'dup')")
    con.commit()
    con.close()
    return path


def test_upgrade_keeps_series_chapters_states_and_files(tmp_path, demo_site, demo_indexer):
    (tmp_path / "config").mkdir()
    db = old_db(tmp_path / "config" / "manhuascraper.db")
    lib = offline_library(tmp_path, ["demo"])  # opening the library runs the upgrade
    try:
        assert (tmp_path / "config" / "manhuascraper.db.pre-0.4.bak").exists()
        with lib.Session() as s:
            series = s.get(Series, 7)
            assert series.title == "The Tower: Return?" and series.file_title == "The Tower: Return?"
            assert series.folder == "The Tower Return" and series.monitored
            assert series.index_state == IndexState.PENDING and series.authors == ["A"]
            link = s.scalar(select(SeriesSource))
            assert (link.source, link.source_series_id, link.manual) == ("demo", "tower", True)
            chapters = {c.number: c for c in s.scalars(select(Chapter))}
            assert sorted(chapters) == [1.0, 2.0, 3.0, 99.0]
            assert chapters[1.0].id == 10 and chapters[1.0].state == DownloadState.DOWNLOADED
            assert chapters[1.0].file_path.endswith("Ch. 0001.cbz") and chapters[1.0].downloaded_from == "demo"
            assert chapters[2.0].id == 11 and chapters[2.0].state == DownloadState.QUEUED  # best of the two rows
            assert chapters[3.0].state == DownloadState.QUEUED  # was mid-download
            assert chapters[99.0].locked and chapters[99.0].state == DownloadState.SKIPPED
            rel = s.scalar(select(ChapterRelease).where(ChapterRelease.chapter_id == 10))
            assert (rel.source, rel.source_series_id, rel.source_chapter_id, rel.url) == (
                "demo", "tower", "1", "https://demo.example/1")
            events = {e.message: e.chapter_id for e in s.scalars(select(Event))}
            assert events == {"Ch 1 done": 10, "dup": None}

        # The next check links it to the indexer and keeps going as before.
        lib.refresh_series(7)
        with lib.Session() as s:
            series = s.get(Series, 7)
            assert series.index_state == IndexState.LINKED and series.indexer_id == "1"
            assert series.file_title == "The Tower: Return?"
        drain(lib)
        with lib.Session() as s:
            assert {c.number: c.state for c in s.scalars(select(Chapter))}[2.0] == DownloadState.DOWNLOADED
    finally:
        lib.stop()

    assert migrate(db) is False  # already done


def test_upgrade_is_skipped_for_new_and_missing_databases(tmp_path, demo_site, demo_indexer):
    assert migrate(tmp_path / "nope.db") is False
    lib = offline_library(tmp_path, ["demo"])
    lib.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    lib.stop()
    assert migrate(tmp_path / "config" / "manhuascraper.db") is False
    con = sqlite3.connect(tmp_path / "config" / "manhuascraper.db")
    assert con.execute("PRAGMA user_version").fetchone()[0] == 1
