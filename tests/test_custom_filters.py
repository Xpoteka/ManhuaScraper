"""Sonarr-style filters: the condition engine, every field type and operator, custom filters and their API.

The engine is tested on plain series dicts (shaped like /api/series items) so each
operator has its own small test; the API tests then use the demo library.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import filters
from manhuascraper.db import Chapter, CustomFilter, DownloadState
from manhuascraper.service import MonitorMode
from manhuascraper.web import create_app

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)


def item(**kw) -> dict:
    base = {
        "title": "Solo Leveling", "library_title": None, "monitored": True, "status": "ongoing", "type": "Manhwa",
        "genres": ["Action", "Fantasy"], "authors": ["Chugong"], "artists": ["DUBU"], "sources": ["mangahub", "asura"],
        "index_state": "linked", "year": "2018", "added_at": NOW - timedelta(days=3), "last_checked_at": NOW - timedelta(hours=2),
        "latest_chapter_at": NOW - timedelta(days=10),
        **dict.fromkeys(filters.COUNT_KEYS, 0),
    }
    base.update(chapter_count=10, downloaded_count=6, missing_count=2, queued_count=1, available_count=9, locked_count=1)
    base.update(kw)
    return base


def hit(key, type_, value, **kw) -> bool:
    return filters.matches([{"key": key, "type": type_, "value": value}], item(**kw), NOW)


# ------------------------------------------------------------------ the engine, per field type


def test_bool_equal_and_not_equal():
    assert hit("monitored", "equal", [True]) and not hit("monitored", "equal", [False])
    assert hit("monitored", "notEqual", [False]) and not hit("monitored", "notEqual", [True])
    assert hit("monitored", "equal", [False], monitored=False)


def test_exact_matches_any_value_and_is_not_needs_every_value():
    """Sonarr: "status is Ongoing, Hiatus" is either; "status is not Completed, Cancelled" is neither."""
    assert hit("status", "equal", ["completed", "ongoing"])
    assert not hit("status", "equal", ["completed", "cancelled"])
    assert hit("status", "notEqual", ["completed", "cancelled"])
    assert not hit("status", "notEqual", ["completed", "ongoing"])


def test_exact_ignores_case_and_handles_a_missing_value():
    assert hit("type", "equal", ["manhwa"])
    assert not hit("type", "equal", ["manhwa"], type=None)
    assert hit("type", "notEqual", ["manhwa"], type=None)


def test_array_contains_and_does_not_contain():
    assert hit("genres", "contains", ["Romance", "action"])
    assert not hit("genres", "contains", ["Romance"])
    assert hit("genres", "notContains", ["Romance", "Horror"])
    assert not hit("genres", "notContains", ["Romance", "Fantasy"])
    assert hit("sources", "contains", ["asura"]) and hit("authors", "contains", ["chugong"])
    assert not hit("genres", "contains", ["Action"], genres=[])


@pytest.mark.parametrize("op, value, expected", [
    ("contains", "level", True), ("contains", "LEVEL", True), ("contains", "tower", False),
    ("notContains", "tower", True), ("notContains", "solo", False),
    ("equal", "solo leveling", True), ("equal", "solo", False),
    ("notEqual", "solo", True), ("notEqual", "Solo Leveling", False),
    ("startsWith", "solo", True), ("startsWith", "leveling", False),
    ("notStartsWith", "leveling", True), ("notStartsWith", "solo", False),
    ("endsWith", "leveling", True), ("endsWith", "solo", False),
    ("notEndsWith", "solo", True), ("notEndsWith", "leveling", False),
])
def test_string_operators(op, value, expected):
    assert hit("title", op, [value]) is expected


@pytest.mark.parametrize("op, value, expected", [
    ("equal", 2, True), ("equal", 3, False), ("notEqual", 3, True), ("notEqual", 2, False),
    ("greaterThan", 1, True), ("greaterThan", 2, False), ("greaterThanOrEqual", 2, True), ("greaterThanOrEqual", 3, False),
    ("lessThan", 3, True), ("lessThan", 2, False), ("lessThanOrEqual", 2, True), ("lessThanOrEqual", 1, False),
])
def test_number_operators(op, value, expected):
    assert hit("missing_count", op, value) is expected


def test_number_fields():
    assert hit("year", "equal", 2018) and not hit("year", "equal", 2018, year=None)
    assert hit("year", "notEqual", 2018, year="")  # no year: it is not 2018
    assert hit("site_count", "equal", 2) and hit("site_count", "equal", 0, sources=[])
    assert hit("failed_count", "equal", 3, failed_count=1, retrying_count=2)  # retries count as failures


def test_progress_is_a_percentage_and_nothing_to_download_is_100():
    assert hit("progress", "equal", 66)  # 6 of 9
    assert hit("progress", "lessThan", 100)
    assert hit("progress", "equal", 99, downloaded_count=995, available_count=999)  # only complete is 100
    assert hit("progress", "equal", 100, available_count=0, downloaded_count=0)


@pytest.mark.parametrize("op, value, expected", [
    ("inLast", {"time": "days", "value": 7}, True),
    ("inLast", {"time": "days", "value": 2}, False),
    ("notInLast", {"time": "days", "value": 2}, True),
    ("notInLast", {"time": "weeks", "value": 1}, False),
    ("inLast", {"time": "hours", "value": 80}, True),
    ("inNext", {"time": "days", "value": 7}, False),
    ("notInNext", {"time": "days", "value": 7}, False),
    ("lessThan", "2026-12-03", True),     # added 2 Dec, noon: before the 3rd
    ("lessThan", "2026-12-02", False),
    ("greaterThan", "2026-12-01", True),  # after the 1st means from the 2nd on
    ("greaterThan", "2026-12-02", False),
])
def test_date_operators(op, value, expected):
    assert hit("added", op, value) is expected


def test_dates_in_the_future_and_dates_without_a_time_zone():
    soon = NOW + timedelta(days=3)
    assert hit("latest_chapter_at", "inNext", {"time": "weeks", "value": 1}, latest_chapter_at=soon)
    assert hit("latest_chapter_at", "notInNext", {"time": "days", "value": 1}, latest_chapter_at=soon)
    naive = (NOW - timedelta(days=1)).replace(tzinfo=None)  # SQLite hands dates back without a zone: UTC
    assert hit("added", "inLast", {"time": "days", "value": 2}, added_at=naive)
    assert hit("added", "inLast", {"time": "days", "value": 2}, added_at=naive.isoformat())


def test_a_series_without_the_date_never_matches():
    for op, value in (("inLast", {"time": "days", "value": 9999}), ("notInLast", {"time": "days", "value": 1}),
                      ("lessThan", "2100-01-01"), ("greaterThan", "2000-01-01")):
        assert not hit("last_checked", op, value, last_checked_at=None)


def test_status_flags():
    assert hit("missing", "equal", [True]) and not hit("missing", "equal", [True], monitored=False)
    assert hit("downloading", "equal", [True]) and hit("downloading", "equal", [False], queued_count=0)
    assert hit("has_failures", "equal", [True], retrying_count=1)
    assert hit("complete", "equal", [True], downloaded_count=9) and not hit("complete", "equal", [True])
    assert hit("adult", "equal", [False]) and hit("adult", "equal", [True], adult=True)
    assert hit("index_state", "equal", ["review"], index_state="review")


def test_every_condition_must_hold():
    conds = [{"key": "status", "type": "equal", "value": ["ongoing"]},
             {"key": "missing_count", "type": "greaterThan", "value": 0}]
    assert filters.matches(conds, item(), NOW)
    assert not filters.matches(conds, item(missing_count=0), NOW)
    assert not filters.matches(conds, item(status="completed"), NOW)
    assert filters.matches([], item(), NOW)  # All


def test_a_condition_that_cannot_be_tested_shows_nothing():
    assert not hit("no_such_field", "equal", [True])


def test_every_field_and_operator_runs():
    """No combination of field and operator raises on a normal series or on one with every value empty."""
    empty = item(title="", type=None, genres=[], authors=[], artists=[], sources=[], year=None, added_at=None,
                 last_checked_at=None, latest_chapter_at=None, **dict.fromkeys(filters.COUNT_KEYS, 0))
    samples = {"bool": [True], "exact": ["x"], "array": ["x"], "string": ["x"], "number": 1}
    for key, field in filters.FIELDS.items():
        for op, _ in filters.OPERATORS[field.type]:
            value = samples.get(field.type) or ({"time": "days", "value": 1} if op not in ("lessThan", "greaterThan")
                                                 else "2026-01-01")
            for s in (item(), empty):
                assert filters.matches([{"key": key, "type": op, "value": value}], s, NOW) in (True, False)


def test_predefined_filters_are_conditions_on_known_fields():
    for key, (label, conds) in filters.PREDEFINED.items():
        assert label
        assert filters.clean_conditions(conds) if conds else key == "all"


# ------------------------------------------------------------------ checking a filter before it is saved


@pytest.mark.parametrize("conds, message", [
    ([], "at least one condition"),
    ("x", "at least one condition"),
    ([{"key": "nope", "type": "equal", "value": [True]}], "Unknown field"),
    ([{"key": "title", "type": "greaterThan", "value": ["a"]}], "cannot use"),
    ([{"key": "monitored", "type": "equal", "value": ["yes"]}], "yes or no"),
    ([{"key": "missing_count", "type": "equal", "value": "lots"}], "number"),
    ([{"key": "status", "type": "equal", "value": ["paused"]}], "not one of"),
    ([{"key": "status", "type": "equal", "value": []}], "at least one value"),
    ([{"key": "title", "type": "contains", "value": ["  "]}], "enter a value"),
    ([{"key": "added", "type": "lessThan", "value": "soon"}], "YYYY-MM-DD"),
    ([{"key": "added", "type": "inLast", "value": {"time": "fortnights", "value": 1}}], "pick a number"),
    ([{"key": "added", "type": "inLast", "value": {"time": "days", "value": -1}}], "positive"),
    ([{"key": "added", "type": "inLast", "value": {"time": "days", "value": "x"}}], "how many"),
])
def test_bad_conditions_are_refused(conds, message):
    with pytest.raises(filters.FilterError, match=message):
        filters.clean_conditions(conds)


def test_conditions_are_tidied_when_saved():
    got = filters.clean_conditions([
        {"key": "missing_count", "type": "greaterThan", "value": "2"},
        {"key": "status", "value": ["Ongoing"]},  # no type: "equal", like Sonarr
        {"key": "title", "type": "contains", "value": " solo "},
        {"key": "added", "type": "inLast", "value": {"time": "days", "value": "7"}},
    ])
    assert got == [
        {"key": "missing_count", "type": "greaterThan", "value": 2},
        {"key": "status", "type": "equal", "value": ["Ongoing"]},
        {"key": "title", "type": "contains", "value": ["solo"]},
        {"key": "added", "type": "inLast", "value": {"time": "days", "value": 7}},
    ]


def test_value_choices_come_from_the_library():
    opts = filters.field_options([item(), item(genres=["Romance", "action"], type="Manhua", sources=["webtoons"])])
    assert [o["id"] for o in opts["genres"]] == ["Action", "Fantasy", "Romance"]  # one entry per name, any case
    assert [o["id"] for o in opts["type"]] == ["manhua", "manhwa"]
    assert [o["id"] for o in opts["sources"]] == ["asura", "mangahub", "webtoons"]
    assert [o["name"] for o in opts["status"]][:2] == ["Ongoing", "Completed"]  # fixed choices with names


# ------------------------------------------------------------------ the API


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


@pytest.fixture
def sid(library):
    return library.add_series(source="demo", series_id="tower", monitor=MonitorMode.FUTURE)


def ids_for(client, flt) -> list[int]:
    return [s["id"] for s in client.get("/api/series", params={"filter": flt}).json()]


def test_custom_filter_lifecycle(client, library, sid):
    body = {"label": "Tower with missing chapters", "filters": [
        {"key": "title", "type": "contains", "value": ["tower"]},
        {"key": "missing_count", "type": "greaterThan", "value": 0},
    ]}
    r = client.post("/api/customfilter", json=body)
    assert r.status_code == 201
    f = r.json()
    assert f["label"] == body["label"] and f["type"] == "series" and len(f["filters"]) == 2

    # Chapters 1-3 are missing (the series was added with "future" monitoring, so none is queued).
    with library.Session.begin() as s:
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
            ch.state = DownloadState.MISSING
    assert f["id"] in next(x for x in client.get("/api/series").json() if x["id"] == sid)["filters"]
    assert ids_for(client, str(f["id"])) == [sid]
    info = client.get("/api/filters").json()
    assert info["custom"] == [f] and info["counts"][str(f["id"])] == 1

    # Edit it so it no longer matches.
    body["filters"][0]["value"] = ["nothing like it"]
    assert client.put(f"/api/customfilter/{f['id']}", json=body).status_code == 200
    assert ids_for(client, str(f["id"])) == []
    assert client.get("/api/customfilter").json()[0]["filters"][0]["value"] == ["nothing like it"]

    assert client.delete(f"/api/customfilter/{f['id']}").status_code == 204
    assert client.get("/api/customfilter").json() == []
    assert client.get("/api/series", params={"filter": str(f["id"])}).status_code == 404
    assert client.delete(f"/api/customfilter/{f['id']}").status_code == 404
    assert client.put(f"/api/customfilter/{f['id']}", json=body).status_code == 404


def test_bad_custom_filters_are_refused_with_a_reason(client):
    r = client.post("/api/customfilter", json={"label": " ", "filters": [{"key": "monitored", "value": [True]}]})
    assert r.status_code == 400 and "label" in r.json()["detail"]
    r = client.post("/api/customfilter", json={"label": "x", "filters": [{"key": "monitored", "value": ["maybe"]}]})
    assert r.status_code == 400 and "yes or no" in r.json()["detail"]
    r = client.post("/api/customfilter", json={"label": "x", "type": "history", "filters": [{"key": "monitored", "value": [True]}]})
    assert r.status_code == 400


def test_filter_the_library_on_the_server(client, library, sid):
    assert ids_for(client, "all") == [sid] and ids_for(client, "") == [sid]
    assert ids_for(client, "monitored") == [sid] and ids_for(client, "unmonitored") == []
    assert client.get("/api/series", params={"filter": "nope"}).status_code == 404
    assert client.get("/api/series", params={"filter": "999"}).status_code == 404


def test_filter_info_lists_fields_operators_and_counts(client, library, sid):
    info = client.get("/api/filters").json()
    assert {f["key"] for f in info["fields"]} == set(filters.FIELDS)
    assert set(info["operators"]) == set(filters.OPERATORS)
    assert info["total"] == 1 and info["counts"]["all"] == 1 and info["counts"]["monitored"] == 1
    assert "unmonitored" not in info["counts"]
    assert info["options"]["sources"] == [{"id": "demo", "name": "demo"}]
    assert info["time_units"] == list(filters.TIME_UNITS)


def test_custom_filters_survive_a_restart(library, tmp_path):
    with library.Session.begin() as s:
        s.add(CustomFilter(label="Kept", filters=[{"key": "monitored", "type": "equal", "value": [True]}]))
    with library.Session() as s:
        assert s.scalar(select(CustomFilter.label)) == "Kept"


# ------------------------------------------------------------------ Update Filtered


def _unmonitor(library, sid):
    from manhuascraper.db import Series
    with library.Session.begin() as s:
        s.get(Series, sid).monitored = False


def test_update_filtered_checks_only_the_given_series(client, library, sid, monkeypatch):
    seen = []
    monkeypatch.setattr(library, "refresh_series", lambda i, *a, **k: seen.append(i) or 0)
    _unmonitor(library, sid)
    before = datetime.now(timezone.utc) - timedelta(minutes=20)
    library.last_monitor_run = before
    r = client.post("/api/series/refresh", json={"series_ids": [sid]})
    assert r.json() == {"ok": True, "count": 1}
    library.refresh_all(library._monitor_only)
    assert seen == [sid]  # unmonitored, but it was asked for
    # The check of a few series does not push back the next check of the whole library.
    assert library.last_monitor_run == before


def test_update_filtered_twice_checks_both_lists(library, sid):
    library.last_monitor_run = None
    library.run_monitor_now([1])
    library.run_monitor_now([2, 1])
    assert library._monitor_only == [1, 2]
    library.run_monitor_now()  # Update All wins
    assert library._monitor_only is None


def test_update_all_checks_monitored_series_only(client, library, sid, monkeypatch):
    seen = []
    monkeypatch.setattr(library, "refresh_series", lambda i, *a, **k: seen.append(i) or 0)
    assert client.post("/api/series/refresh", json={}).json() == {"ok": True, "count": None}
    library.refresh_all(library._monitor_only)
    assert seen == [sid] and library.last_monitor_run > datetime.now(timezone.utc) - timedelta(minutes=1)
    _unmonitor(library, sid)
    seen.clear()
    library.refresh_all()
    assert seen == []
