"""Library filters, the chapter counts behind them, and the numbers built on the same counts.

The demo site lists chapters 1, 2 and 3, plus 99 which is locked (early access).
Each test sets the chapter states the way a real library ends up, then checks
which library filters the series shows up in.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import filters, migrations, stats
from manhuascraper.db import Chapter, ChapterRelease, DownloadState, IndexState, Series, SeriesSource, utcnow
from manhuascraper.service import MonitorMode
from manhuascraper.sources.base import SeriesStatus
from manhuascraper.web import STATIC, create_app

D, Q, M, F = DownloadState.DOWNLOADED, DownloadState.QUEUED, DownloadState.MISSING, DownloadState.FAILED


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


@pytest.fixture
def sid(library):
    return library.add_series(source="demo", series_id="tower", monitor=MonitorMode.FUTURE)


def set_states(library, sid, states: dict[float, DownloadState], error: str | None = None, **series):
    with library.Session.begin() as s:
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
            if ch.number in states:
                ch.state = states[ch.number]
                ch.error = error if ch.state in (Q, F) else None
        for k, v in series.items():
            setattr(s.get(Series, sid), k, v)


def series(client, sid) -> dict:
    return next(x for x in client.get("/api/series").json() if x["id"] == sid)


def shown_in(client, sid) -> set[str]:
    return set(series(client, sid)["filters"])


# ------------------------------------------------------------------ Missing chapters (the reported bug)


def test_ongoing_series_with_only_queued_chapters_is_not_missing(client, library, sid):
    """Everything is downloaded except chapters waiting in the queue: that is Downloading, not Missing."""
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: Q})
    s = series(client, sid)
    assert s["status"] == "ongoing"
    assert s["missing_count"] == 0 and s["queued_count"] == 1
    assert "missing" not in s["filters"]
    assert "queued" in s["filters"]
    assert "downloaded" not in s["filters"]


def test_ongoing_series_with_every_chapter_downloaded_is_not_missing(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: D})
    s = series(client, sid)
    assert (s["downloaded_count"], s["available_count"], s["locked_count"]) == (3, 3, 1)  # 99 is locked
    assert "missing" not in s["filters"] and "queued" not in s["filters"]
    assert "downloaded" in s["filters"]


def test_a_chapter_not_downloaded_or_queued_is_missing(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: M})
    s = series(client, sid)
    assert s["missing_count"] == 1
    assert "missing" in s["filters"] and "downloaded" not in s["filters"]


def test_missing_only_counts_for_monitored_series(client, library, sid):
    set_states(library, sid, {1.0: M}, monitored=False)
    assert "missing" not in shown_in(client, sid)


def test_a_chapter_no_site_offers_any_more_is_not_missing(client, library, sid):
    """Its site entry was unlinked: it cannot be downloaded, so it is not missing and not in the total."""
    set_states(library, sid, {1.0: D, 2.0: D})
    with library.Session.begin() as s:
        ch = s.scalar(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0))
        ch.releases.clear()
    s = series(client, sid)
    assert (s["missing_count"], s["unavailable_count"], s["available_count"]) == (0, 1, 2)
    assert "missing" not in s["filters"] and "downloaded" in s["filters"]


def test_a_chapter_whose_only_copy_is_blocked_is_not_missing(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D})
    with library.Session.begin() as s:
        rel = s.scalar(select(ChapterRelease).join(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0))
        rel.blocked = True
    s = series(client, sid)
    assert s["missing_count"] == 0 and s["unavailable_count"] == 1
    assert "missing" not in s["filters"]


def test_ignored_and_locked_chapters_are_never_missing(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D})
    with library.Session() as s:
        three = s.scalar(select(Chapter.id).where(Chapter.series_id == sid, Chapter.number == 3.0))
    library.set_ignored([three], True)
    s = series(client, sid)
    assert (s["ignored_count"], s["locked_count"], s["missing_count"]) == (1, 1, 0)
    assert "missing" not in s["filters"] and "downloaded" in s["filters"]


# ------------------------------------------------------------------ the other filters


def test_has_failures_includes_chapters_waiting_for_a_retry(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: Q}, error="404")
    s = series(client, sid)
    assert s["retrying_count"] == 1 and s["failed_count"] == 0
    assert {"failed", "queued"} <= set(s["filters"]) and "missing" not in s["filters"]


def test_has_failures_after_the_last_try(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: F}, error="404")
    s = series(client, sid)
    assert s["failed_count"] == 1
    assert "failed" in s["filters"] and "missing" not in s["filters"] and "queued" not in s["filters"]


def test_a_queued_chapter_without_an_error_is_not_a_failure(client, library, sid):
    set_states(library, sid, {3.0: Q})
    assert "failed" not in shown_in(client, sid)


def test_monitored_and_unmonitored(client, library, sid):
    assert {"monitored"} <= shown_in(client, sid) and "unmonitored" not in shown_in(client, sid)
    set_states(library, sid, {}, monitored=False)
    assert "unmonitored" in shown_in(client, sid) and "monitored" not in shown_in(client, sid)


@pytest.mark.parametrize("status, key", [
    (SeriesStatus.ONGOING, "ongoing"), (SeriesStatus.COMPLETED, "completed"),
    (SeriesStatus.HIATUS, "hiatus"), (SeriesStatus.CANCELLED, "cancelled"),
])
def test_status_filters(client, library, sid, status, key):
    set_states(library, sid, {}, status=status)
    got = shown_in(client, sid) & {"ongoing", "completed", "hiatus", "cancelled"}
    assert got == {key}


def test_status_unknown_is_in_no_status_filter(client, library, sid):
    set_states(library, sid, {}, status=SeriesStatus.UNKNOWN)
    assert not shown_in(client, sid) & {"ongoing", "completed", "hiatus", "cancelled"}


@pytest.mark.parametrize("state, shown", [
    (IndexState.REVIEW, True), (IndexState.PENDING, False), (IndexState.LINKED, False), (IndexState.NONE, False),
])
def test_needs_a_metadata_match_is_only_series_waiting_for_the_user(client, library, sid, state, shown):
    """Pending series are matched automatically; only "review" needs the user (same as the System page count)."""
    set_states(library, sid, {}, index_state=state)
    assert ("review" in shown_in(client, sid)) is shown


def test_not_on_any_site(client, library, sid):
    assert "nosite" not in shown_in(client, sid)
    with library.Session.begin() as s:
        for lk in s.scalars(select(SeriesSource).where(SeriesSource.series_id == sid)):
            lk.source_series_id = None
    assert "nosite" in shown_in(client, sid)


def test_a_series_without_chapters(client, library, sid):
    with library.Session.begin() as s:
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
            s.delete(ch)
    s = series(client, sid)
    assert s["chapter_count"] == 0 and s["available_count"] == 0
    assert not set(s["filters"]) & {"missing", "queued", "failed", "downloaded"}


def test_every_filter_has_a_test_above():
    tested = {"monitored", "unmonitored", "ongoing", "completed", "hiatus", "cancelled", "missing", "queued",
              "failed", "downloaded", "review", "nosite"}
    assert set(filters.PREDEFINED) - {"all"} == tested


def test_the_ui_takes_its_filters_from_the_server(client):
    """No second list of filters in app.js that could drift from the server's: the menu comes from /api/filters."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "const LIBRARY_FILTERS" not in js and 'api("/filters")' in js
    info = client.get("/api/filters").json()
    assert [(f["key"], f["label"]) for f in info["predefined"]] == [(k, label) for k, (label, _) in filters.PREDEFINED.items()]


# ------------------------------------------------------------------ counts on the series page and elsewhere


def test_series_page_carries_the_same_counts(client, library, sid):
    set_states(library, sid, {1.0: D, 2.0: Q, 3.0: M})
    page = client.get(f"/api/series/{sid}").json()
    listed = series(client, sid)
    for k in filters.COUNT_KEYS:
        assert page[k] == listed[k], k


def test_wanted_missing_leaves_out_chapters_no_site_offers(client, library, sid):
    with library.Session.begin() as s:
        ch = s.scalar(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0))
        ch.releases.clear()
    got = client.get("/api/wanted").json()
    assert [c["number"] for c in got["items"]] == [2.0, 1.0] and got["total"] == 2


def test_download_missing_skips_chapters_no_site_offers(library, sid):
    with library.Session.begin() as s:
        ch = s.scalar(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 3.0))
        ch.releases.clear()
    assert library.queue_missing(sid) == 2


def test_statistics_use_the_same_counts(library, sid):
    set_states(library, sid, {1.0: D, 2.0: D, 3.0: Q})
    st = stats.compute(library)
    assert st["chapters"]["missing"] == 0 and st["chapters"]["available"] == 3
    assert st["series"]["complete"] == 0
    set_states(library, sid, {3.0: D})
    st = stats.compute(library)
    assert st["series"]["complete"] == 1  # the locked chapter 99 does not keep it from being complete


def test_statistics_needs_match_counts_review_only(library, sid):
    set_states(library, sid, {}, index_state=IndexState.PENDING)
    st = stats.compute(library)
    assert st["series"]["needs_match"] == 0 and st["series"]["matching"] == 1


# ------------------------------------------------------------------ upgrading: retries keep their place


def test_upgrade_gives_waiting_retries_their_place_back(library, sid):
    """Before 1.0.1 a retry got queued_at = now + 5 min, which put it behind the whole backlog."""
    later = utcnow() + timedelta(minutes=5)
    with library.Session.begin() as s:
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
            if ch.number == 1.0:
                ch.state, ch.error, ch.queued_at = Q, "404", later
            elif ch.number == 2.0:
                ch.state, ch.queued_at = Q, utcnow()
    library.stop()
    path = library.settings.db_path
    con = sqlite3.connect(path)
    con.execute("ALTER TABLE chapters DROP COLUMN retry_at")  # the database as 1.0.0 left it
    con.commit()
    con.close()

    assert migrations.migrate(path)
    con = sqlite3.connect(path)
    rows = dict((n, (q, r)) for n, q, r in con.execute("SELECT number, queued_at, retry_at FROM chapters"))
    con.close()
    q1, r1 = rows[1.0]
    q2, r2 = rows[2.0]
    assert r1 is not None and q1 < q2  # waits for its retry, but is ahead of chapter 2 again
    assert r2 is None
