"""Tests for the release calendar: rhythm estimates, hiatus/delay detection, known dates and the API."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import forecast
from manhuascraper.db import Chapter, ChapterRelease, make_engine
from manhuascraper.forecast import (DELAYED, ENDED, HIATUS, ON_SCHEDULE, UNKNOWN, Release, build_forecast,
                                    estimate_cadence, group_releases, projections)
from manhuascraper.indexers.mangaupdates import parse_status
from manhuascraper.migrations import migrate
from manhuascraper.service import MonitorMode
from manhuascraper.sources.asurascans import AsuraScans, free_at
from manhuascraper.sources.base import SeriesStatus
from manhuascraper.web import create_app, ical

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
LAST = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc)  # a Tuesday


def weekly(n=10, last=LAST, first_number=100, jitter_minutes=13):
    """n weekly chapters, the newest (number first_number) at ``last``."""
    return [(float(first_number - i), last - timedelta(days=7 * i, minutes=i * jitter_minutes)) for i in range(n)]


# ---------------------------------------------------------------- grouping and rhythm


def test_chapters_posted_together_are_one_release():
    t = LAST
    rel = group_releases([(3.0, t + timedelta(hours=2)), (1.0, t - timedelta(days=7)), (2.0, t),
                          (4.0, t + timedelta(hours=23))])
    assert [r.numbers for r in rel] == [[1.0], [2.0, 3.0], [4.0]]
    assert rel[1].at == t and rel[1].last_at == t + timedelta(hours=2)
    # Chapters every 15 hours do not chain into one endless release.
    chain = group_releases([(float(n), t + timedelta(hours=15 * n)) for n in range(10)])
    assert len(chain) > 3


def test_back_catalogue_upload_counts_once():
    t = LAST - timedelta(days=60)
    dump = [(float(n), t + timedelta(minutes=n)) for n in range(1, 81)]  # 80 chapters within ~1.5 hours
    rel = group_releases(dump + weekly(5, first_number=84))
    assert len(rel) == 6 and len(rel[0].numbers) == 80
    c = estimate_cadence(rel, NOW)
    assert c.interval_days == 7 and c.chapters_per_release == 1


def test_weekly_rhythm_snaps_to_whole_weeks_with_high_confidence():
    c = estimate_cadence(group_releases(weekly(10)), NOW)
    assert c.weekly and c.interval_days == 7.0 and c.confidence == "high"
    assert c.describe() == "every week"


@pytest.mark.parametrize("gaps,interval,desc", [
    ([14.5, 13.2, 14.0, 14.1], 14.0, "every 2 weeks"),
    ([1.0, 1.1, 0.9, 1.0], 1.0, "every day"),
    ([4.0, 4.1, 3.9, 4.0], 4.0, "every 4 days"),
])
def test_other_rhythms(gaps, interval, desc):
    at = LAST
    chapters = [(50.0, at)]
    for i, g in enumerate(gaps):
        at -= timedelta(days=g)
        chapters.append((49.0 - i, at))
    c = estimate_cadence(group_releases(chapters), NOW)
    assert c.interval_days == pytest.approx(interval, abs=0.05)
    assert c.describe() == desc


def test_irregular_releases_get_low_confidence_and_few_releases_none():
    at, chapters = LAST, []
    for i, g in enumerate([3, 15, 6, 22, 9, 2, 12]):
        chapters.append((50.0 - i, at))
        at -= timedelta(days=g)
    assert estimate_cadence(group_releases(chapters), NOW).confidence == "low"
    assert estimate_cadence(group_releases(weekly(2)), NOW) is None


def test_old_releases_do_not_count():
    old = weekly(10, last=NOW - timedelta(days=500))
    assert estimate_cadence(group_releases(old), NOW) is None


def test_several_chapters_per_release():
    chapters = []
    for i in range(6):
        t = LAST - timedelta(days=7 * i)
        chapters += [(100.0 - 2 * i, t), (99.0 - 2 * i, t + timedelta(minutes=5))]
    f = build_forecast(1, "Two a week", True, SeriesStatus.ONGOING, chapters, [], NOW)
    assert f.cadence.chapters_per_release == 2
    p = projections(f, NOW, NOW + timedelta(days=15), NOW)
    assert [e["numbers"] for e in p] == [[101.0, 102.0], [103.0, 104.0]]


# ---------------------------------------------------------------- statuses


def test_on_schedule_estimate_and_projections():
    f = build_forecast(1, "Weekly", True, SeriesStatus.ONGOING, weekly(10), [], NOW)
    assert f.status == ON_SCHEDULE and f.next_kind == "estimate" and f.confidence == "high"
    assert f.next_at == LAST + timedelta(days=7) and f.next_chapter == 101
    p = projections(f, NOW - timedelta(days=7), NOW + timedelta(days=28), NOW)
    assert [e["at"].date().isoformat() for e in p] == ["2026-12-08", "2026-12-15", "2026-12-22", "2026-12-29"]
    assert [e["numbers"][0] for e in p] == [101, 102, 103, 104]
    assert [e["confidence"] for e in p] == ["high", "high", "medium", "medium"]
    assert all(e["kind"] == "estimate" for e in p)


def test_due_today_within_margin_still_counts_as_on_schedule():
    now = LAST + timedelta(days=8)  # a day late: within the margin for a weekly series
    f = build_forecast(1, "Weekly", True, SeriesStatus.ONGOING, weekly(10), [], now)
    assert f.status == ON_SCHEDULE
    p = projections(f, now - timedelta(days=3), now + timedelta(days=8), now)
    assert p[0]["due"] is True and p[0]["numbers"] == [101.0]
    assert p[1]["numbers"] == [102.0] and p[1]["at"] == LAST + timedelta(days=14)


def test_late_series_is_delayed():
    now = LAST + timedelta(days=19)
    f = build_forecast(1, "Weekly", True, SeriesStatus.ONGOING, weekly(10), [], now)
    assert f.status == DELAYED and f.overdue_days == pytest.approx(12)
    assert f.next_at == now and f.confidence == "medium"
    assert "Expected 12 days ago" in f.note
    p = projections(f, LAST, now + timedelta(days=30), now)
    # Shown once, on the day it was due; no guesses beyond it until it is out.
    assert len(p) == 1
    assert p[0]["kind"] == "late" and p[0]["at"] == LAST + timedelta(days=7) and p[0]["numbers"] == [101.0]


def test_long_silence_is_a_detected_hiatus():
    now = LAST + timedelta(days=40)
    f = build_forecast(1, "Weekly", True, SeriesStatus.ONGOING, weekly(10), [], now)
    assert f.status == HIATUS and f.hiatus_source == "detected"
    assert "No new chapter for 40 days" in f.note
    assert projections(f, now, now + timedelta(days=30), now) == []


def test_indexer_hiatus():
    late = LAST + timedelta(days=12)
    f = build_forecast(1, "Paused", True, SeriesStatus.HIATUS, weekly(10), [], late)
    assert f.status == HIATUS and f.hiatus_source == "indexer"
    # ...but chapters that keep coming on time win over an out-of-date status.
    f = build_forecast(1, "Paused", True, SeriesStatus.HIATUS, weekly(10), [], NOW)
    assert f.status == ON_SCHEDULE and "still come out on time" in f.note
    # Without enough history the indexer is all there is.
    f = build_forecast(1, "Paused", True, SeriesStatus.HIATUS, weekly(2), [], NOW)
    assert f.status == HIATUS and f.hiatus_source == "indexer"


def test_ended_and_unknown():
    assert build_forecast(1, "Done", True, SeriesStatus.COMPLETED, weekly(10), [], NOW).status == ENDED
    assert build_forecast(1, "Axed", True, SeriesStatus.CANCELLED, weekly(10), [], NOW).note == "Cancelled"
    f = build_forecast(1, "New", True, SeriesStatus.ONGOING, weekly(2), [], NOW)
    assert f.status == UNKNOWN and "Not enough releases" in f.note
    f = build_forecast(1, "No dates", True, SeriesStatus.ONGOING, [(1.0, None), (2.0, None)], [], NOW)
    assert f.status == UNKNOWN and f.last_chapter == 2.0 and f.last_release_at is None
    f = build_forecast(1, "Quiet", True, SeriesStatus.ONGOING, weekly(2, last=NOW - timedelta(days=120)), [], NOW)
    assert f.status == HIATUS and f.hiatus_source == "detected"


def test_known_free_date_comes_first():
    known = [{"number": 101.0, "at": NOW + timedelta(hours=5), "source": "asurascans"}]
    chapters = weekly(10) + [(101.0, NOW - timedelta(hours=1))]
    f = build_forecast(1, "Early access", True, SeriesStatus.ONGOING, chapters, known, NOW)
    assert f.next_kind == "known" and f.next_chapter == 101 and f.next_source == "asurascans"
    assert f.next_at == NOW + timedelta(hours=5) and f.confidence == "high"
    p = projections(f, NOW, NOW + timedelta(days=10), NOW)
    assert p[0]["kind"] == "known" and p[0]["numbers"] == [101.0]
    assert p[1]["kind"] == "estimate" and p[1]["numbers"] == [102.0]


def test_future_dated_chapter_is_known():
    chapters = weekly(10) + [(101.0, NOW + timedelta(days=2))]
    f = build_forecast(1, "Scheduled", True, SeriesStatus.ONGOING, chapters, [], NOW)
    assert f.next_kind == "known" and f.next_chapter == 101 and f.next_source is None


def test_known_dates_show_for_finished_series_too():
    known = [{"number": 200.0, "at": NOW + timedelta(days=1), "source": "asurascans"}]
    f = build_forecast(1, "Finale", True, SeriesStatus.COMPLETED, weekly(10), known, NOW)
    assert f.status == ENDED and f.next_kind == "known"
    assert [e["kind"] for e in projections(f, NOW, NOW + timedelta(days=30), NOW)] == ["known"]


def test_forecast_json_is_plain():
    d = build_forecast(1, "Weekly", True, SeriesStatus.ONGOING, weekly(10), [], NOW).json()
    assert d["next_at"] == "2026-12-08T15:00:00+00:00" and d["rhythm"] == "every week"
    assert "cadence" not in d and "known" not in d


def test_release_dataclass_order():
    assert Release(at=LAST, numbers=[1.0], last_at=LAST).numbers == [1.0]


# ---------------------------------------------------------------- sites and indexers


def test_asura_early_access_end_is_the_free_date():
    now = datetime(2026, 12, 4, 8, tzinfo=timezone.utc)
    ch = {"early_access_until": "2026-12-04T12:54:03Z"}
    assert free_at(ch, now) == datetime(2026, 12, 4, 12, 54, 3, tzinfo=timezone.utc)
    assert free_at(ch, now + timedelta(days=1)) is None
    assert free_at({"is_premium": True}, now) is None
    raw = [{"number": 5, "early_access_until": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()},
           {"number": 4, "published_at": "2026-11-01T00:00:00Z"}]
    details = AsuraScans().parse_series("x", {"title": "X", "slug": "x"}, raw)
    assert details.chapters[1].locked and details.chapters[1].free_at is not None
    assert details.chapters[0].free_at is None


@pytest.mark.parametrize("text,completed,expected", [
    ("Season 1 complete, on hiatus", False, SeriesStatus.HIATUS),
    ("120 Chapters (Hiatus)", None, SeriesStatus.HIATUS),
    ("200 Chapters (Complete)", True, SeriesStatus.COMPLETED),
    ("45 Chapters (Complete)", None, SeriesStatus.COMPLETED),
    ("80 Chapters (Ongoing)", False, SeriesStatus.ONGOING),
])
def test_mangaupdates_hiatus_wins_over_a_finished_season(text, completed, expected):
    assert parse_status(text, completed) == expected


# ---------------------------------------------------------------- database, API and iCal


def _date_chapters(lib, sid, chapters, free=None):
    """Give chapter n of series sid the date in chapters[n]; free: {n: (free_at, source)}."""
    with lib.Session.begin() as session:
        for ch in session.scalars(select(Chapter).where(Chapter.series_id == sid)):
            if ch.number in chapters:
                ch.published_at = chapters[ch.number]
            if free and ch.number in free:
                ch.locked = True
                for rel in ch.releases:
                    rel.locked, rel.free_at = True, free[ch.number]


@pytest.fixture
def dated(library, demo_site):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    demo_site.state.chapters = [float(n) for n in range(1, 11)]
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    last = now - timedelta(days=2)
    _date_chapters(library, sid, {float(10 - i): last - timedelta(days=7 * i) for i in range(10)})
    return library, sid, now, last


def test_series_page_has_a_forecast(dated):
    lib, sid, now, last = dated
    client = TestClient(create_app(lib, start_background=False, auth=False))
    fc = client.get(f"/api/series/{sid}").json()["forecast"]
    assert fc["status"] == ON_SCHEDULE and fc["next_chapter"] == 11 and fc["rhythm"] == "every week"
    assert datetime.fromisoformat(fc["next_at"]) == last + timedelta(days=7)


def test_calendar_api(dated):
    lib, sid, now, last = dated
    client = TestClient(create_app(lib, start_background=False, auth=False))
    start = (now - timedelta(days=10)).date().isoformat()
    end = (now + timedelta(days=20)).date().isoformat()
    data = client.get(f"/api/calendar?start={start}&end={end}").json()
    kinds = [(e["kind"], e["numbers"]) for e in data["entries"]]
    assert ("released", [9.0]) in kinds and ("released", [10.0]) in kinds
    assert ("estimate", [11.0]) in kinds and ("estimate", [12.0]) in kinds
    released = next(e for e in data["entries"] if e["kind"] == "released" and e["numbers"] == [10.0])
    assert released["downloaded"] == 0 and released["title"] and released["monitored"] is False
    assert data["counts"] == {ON_SCHEDULE: 1} and data["watch"] == []
    # Defaults, and bad ranges.
    assert client.get("/api/calendar").status_code == 200
    assert client.get("/api/calendar?start=2026-01-10&end=2026-01-01").status_code == 400
    assert client.get("/api/calendar?start=2026-01-01&end=2026-12-01").status_code == 400
    assert client.get("/api/calendar?start=nope").status_code == 400
    assert client.get("/api/calendar?start=2026-01-01T00:00:00Z&end=2026-01-02T00:00:00").status_code == 200


def test_calendar_watch_list_and_known_dates(dated):
    lib, sid, now, last = dated
    # Make it late: shift every date back three weeks, and give chapter 10 a free date on the site.
    with lib.Session.begin() as session:
        for ch in session.scalars(select(Chapter).where(Chapter.series_id == sid)):
            ch.published_at = ch.published_at - timedelta(days=21)
    _date_chapters(lib, sid, {}, free={10.0: now + timedelta(hours=6)})
    data = forecast.calendar(lib, now - timedelta(days=30), now + timedelta(days=14), now)
    assert [w["series_id"] for w in data["watch"]] == [sid] and data["watch"][0]["status"] == DELAYED
    known = [e for e in data["entries"] if e["kind"] == "known"]
    assert known and known[0]["numbers"] == [10.0] and known[0]["source"] == "demo"
    assert any(e["kind"] == "late" and e["numbers"] == [11.0] for e in data["entries"])


def test_ical_feed(dated):
    lib, sid, now, last = dated
    client = TestClient(create_app(lib, start_background=False, auth=False))
    # The series is unmonitored: left out unless asked for.
    assert "BEGIN:VEVENT" not in client.get("/api/calendar.ics").text
    res = client.get("/api/calendar.ics?unmonitored=true&days=30")
    assert res.headers["content-type"].startswith("text/calendar")
    body = res.text
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert "Ch. 11 (estimate)" in body and "DTSTART;VALUE=DATE:" in body


def test_ical_escapes_and_folds_long_lines():
    at = datetime(2026, 12, 6, 12, tzinfo=timezone.utc).isoformat()
    body = ical([
        {"series_id": 1, "title": "A, B; C " + "x" * 120, "kind": "known", "at": at, "numbers": [5.0],
         "source": "asurascans", "confidence": "high"},
        {"series_id": 2, "title": "Late one", "kind": "late", "at": at, "numbers": [7.0, 8.0], "confidence": "low"},
    ])
    assert "SUMMARY:A\\, B\\; C" in body
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert "DTSTART:20261206T120000Z" in body and "Ch. 7-8 (estimate)" in body and "Late:" in body


def test_old_databases_get_the_free_at_column(tmp_path):
    db = tmp_path / "old.db"
    make_engine(str(db)).dispose()
    con = sqlite3.connect(db)
    con.execute("ALTER TABLE chapter_releases DROP COLUMN free_at")
    con.commit()
    con.close()
    assert migrate(db) is True
    con = sqlite3.connect(db)
    assert "free_at" in [r[1] for r in con.execute("PRAGMA table_info(chapter_releases)")]
    con.close()
    assert migrate(db) is False


def test_free_date_is_stored_on_refresh(library, demo_site, monkeypatch):
    when = datetime.now(timezone.utc) + timedelta(hours=4)
    demo_site.state.locked = {3.0}
    original = demo_site.get_series

    def with_free_date(self, series_id):
        d = original(self, series_id)
        for c in d.chapters:
            c.free_at = when if c.locked else None
        return d

    monkeypatch.setattr(demo_site, "get_series", with_free_date)
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session() as session:
        rels = session.scalars(select(ChapterRelease).join(Chapter).where(Chapter.series_id == sid)).all()
        free = {r.number: r.free_at for r in rels}
    assert free[3.0] is not None and free[1.0] is None
