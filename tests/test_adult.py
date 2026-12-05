"""18+ content: tagging series as adult, and hiding them everywhere when the user wants."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ImageHttp, drain, offline_library
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import sources
from manhuascraper.adult import adult_genres, is_adult
from manhuascraper.db import Chapter, Series
from manhuascraper.indexers.base import IndexerSummary
from manhuascraper.indexers.mangadex import MangaDex
from manhuascraper.indexers.mangaupdates import MangaUpdates
from manhuascraper.migrations import migrate
from manhuascraper.service import AppSettings, MonitorMode
from manhuascraper.web import create_app


# ------------------------------------------------------------------ what counts as adult

def test_adult_genres():
    assert adult_genres(["Romance", "Smut"])
    assert adult_genres(["adult"]) and adult_genres([" Hentai "])
    assert not adult_genres(["Mature", "Ecchi", "Romance"])  # mature alone is not 18+
    assert not adult_genres(None) and not adult_genres([])
    assert is_adult(["Action"], True) and not is_adult(["Action"], None)


def test_mangaupdates_marks_adult_by_genre():
    mu = MangaUpdates(ImageHttp())
    rec = {"series_id": 5, "title": "Secret Class", "genres": [{"genre": "Adult"}, {"genre": "Romance"}]}
    assert mu.parse_summary(rec).adult
    assert mu.parse_series(rec).adult
    plain = {"series_id": 6, "title": "Tower", "genres": [{"genre": "Action"}, {"genre": "Mature"}]}
    assert not mu.parse_summary(plain).adult and not mu.parse_series(plain).adult


def test_mangadex_marks_adult_by_content_rating_and_searches_pornographic():
    md = MangaDex(ImageHttp())
    m = {"id": "x", "attributes": {"title": {"en": "T"}, "contentRating": "pornographic"}}
    assert md.parse_summary(m).adult and md.parse_series(m).adult
    m["attributes"]["contentRating"] = "erotica"
    assert md.parse_summary(m).adult
    m["attributes"]["contentRating"] = "suggestive"
    assert not md.parse_summary(m).adult
    assert "pornographic" in md.ratings()  # left out by MangaDex unless asked
    md.include_adult = False
    assert "pornographic" not in md.ratings()


# ------------------------------------------------------------------ library

def adult_hit(title="Secret Class", iid="2"):
    return IndexerSummary("demoidx", iid, title, "https://index.example/c.png", f"https://index.example/series/{iid}",
                          adult=True)


def test_series_get_adult_from_indexer_and_the_user_can_override(library, demo_indexer):
    demo_indexer.state.results = [adult_hit()]
    sid = library.add_series("2", MonitorMode.NONE)
    with library.Session() as s:
        row = s.get(Series, sid)
        assert row.adult is True and not row.adult_manual
    library.update_series(sid, adult=False)
    library.refresh_series(sid, force_metadata=True)  # the indexer still says 18+, the user wins
    with library.Session() as s:
        row = s.get(Series, sid)
        assert row.adult is False and row.adult_manual is True


def test_site_only_series_use_the_site_genres(library, demo_site):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session() as s:
        assert s.get(Series, sid).adult is False


def test_show_adult_is_on_by_default_and_saved(tmp_path):
    path = tmp_path / "settings.json"
    assert AppSettings.load(path).show_adult is True
    path.write_text('{"max_retries": 2}')  # saved by an older version
    assert AppSettings.load(path).show_adult is True
    st = AppSettings(show_adult=False)
    st.save(path)
    assert AppSettings.load(path).show_adult is False


def test_upgrade_tags_existing_adult_series(tmp_path, demo_site, demo_indexer):
    lib = offline_library(tmp_path, ["demo"])
    with lib.Session.begin() as s:
        s.add_all([Series(title="Smutty", folder="Smutty", genres=["Smut", "Drama"]),
                   Series(title="Clean", folder="Clean", genres=["Action"])])
    lib.stop()
    db = tmp_path / "config" / "manhuascraper.db"
    con = sqlite3.connect(db)
    con.execute("ALTER TABLE series DROP COLUMN adult")  # as a 1.x database
    con.commit()
    con.close()
    assert migrate(db)
    con = sqlite3.connect(db)
    assert dict(con.execute("SELECT title, adult FROM series")) == {"Smutty": 1, "Clean": 0}
    con.close()


# ------------------------------------------------------------------ hiding in the API

@pytest.fixture
def adult_site(library, demo_site):
    cls = type("Demo18", (demo_site,), {"key": "demo18", "name": "Demo 18", "adult": True})
    sources._registry["demo18"] = cls
    library.app_settings.source_order = ["demo", "demo18"]
    yield cls
    sources._registry.pop("demo18", None)


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


@pytest.fixture
def two_series(client, library, demo_indexer, second_site):
    """One 18+ series (from the indexer, on the demo site) and one normal series (on demo2), both with chapters."""
    demo_indexer.state.results = []  # not on the indexer: stays a site-only series
    normal = client.post("/api/series", json={"source": "demo2", "series_id": "tower-two", "monitor": "all"}).json()["id"]
    demo_indexer.state.results = [adult_hit("The Tower: Return?", "1")]
    adult = client.post("/api/series", json={"indexer_id": "1", "monitor": "all"}).json()["id"]
    now = datetime.now(timezone.utc)
    with library.Session.begin() as s:
        for i, ch in enumerate(s.scalars(select(Chapter))):
            ch.published_at = now - timedelta(days=i)
        assert {c.series_id for c in s.scalars(select(Chapter))} == {adult, normal}
        assert s.get(Series, adult).adult and not s.get(Series, normal).adult
    return adult, normal


def hide(client, on=False):
    assert client.put("/api/settings", json={"show_adult": on}).json()["show_adult"] is on


def test_adult_series_are_listed_and_marked_while_shown(client, two_series):
    adult, normal = two_series
    items = {s["id"]: s for s in client.get("/api/series").json()}
    assert items[adult]["adult"] is True and items[adult]["adult_source"] == "auto"
    assert items[normal]["adult"] is False
    assert client.get("/api/status").json()["show_adult"] is True


def test_hidden_adult_series_disappear_everywhere(client, library, two_series):
    adult, normal = two_series
    hide(client)
    assert [s["id"] for s in client.get("/api/series").json()] == [normal]
    r = client.get(f"/api/series/{adult}")
    assert r.status_code == 404 and "18+" in r.json()["detail"]
    assert client.get(f"/api/series/{adult}/cover").status_code == 404
    assert client.get("/api/indexer/search", params={"q": "x"}).json() == []
    queue = client.get("/api/queue").json()
    assert {c["series_id"] for c in queue["items"]} == {normal} and queue["total"] == len(queue["items"])
    wanted = client.get("/api/wanted", params={"monitored_only": False}).json()
    assert all(c["series_id"] == normal for c in wanted["items"])
    assert all(e["series_id"] in (normal, None) for e in client.get("/api/history").json())
    cal = client.get("/api/calendar").json()
    assert cal["entries"] and all(e["series_id"] == normal for e in cal["entries"])
    assert "Secret Class" not in client.get("/api/calendar.ics", params={"unmonitored": True}).text
    # Shown again: everything is back.
    hide(client, True)
    assert {s["id"] for s in client.get("/api/series").json()} == {adult, normal}
    assert client.get(f"/api/series/{adult}").status_code == 200
    assert any(e["series_id"] == adult for e in client.get("/api/calendar").json()["entries"])


def test_filters_use_the_adult_flag_and_skip_hidden_series(client, two_series):
    adult, normal = two_series
    cond = [{"key": "adult", "type": "equal", "value": [True]}]
    fid = client.post("/api/customfilter", json={"type": "series", "label": "18+", "filters": cond}).json()["id"]
    assert [s["id"] for s in client.get("/api/series", params={"filter": fid}).json()] == [adult]
    info = client.get("/api/filters").json()
    assert info["total"] == 2 and info["counts"][str(fid)] == 1
    hide(client)
    assert client.get("/api/series", params={"filter": fid}).json() == []
    info = client.get("/api/filters").json()
    assert info["total"] == 1 and str(fid) not in info["counts"]


def test_hiding_does_not_stop_downloads(client, library, two_series):
    adult, _ = two_series
    hide(client)
    drain(library)
    with library.Session() as s:
        assert s.get(Series, adult).chapters[0].state.value == "downloaded"


def test_marking_a_series_by_hand(client, two_series):
    adult, normal = two_series
    d = client.patch(f"/api/series/{normal}", json={"adult": True}).json()
    assert d["adult"] is True and d["adult_source"] == "manual"
    assert client.patch(f"/api/series/{adult}", json={"adult": False}).json()["adult"] is False
    hide(client)
    assert {s["id"] for s in client.get("/api/series").json()} == {adult}
    # Marking while hidden: the series vanishes, and the answer says so.
    assert client.patch(f"/api/series/{adult}", json={"adult": True}).json() == {"id": adult, "adult": True,
                                                                                  "hidden": True}
    assert client.get("/api/series").json() == []
    assert not any("as 18+" in e["message"] for e in client.get("/api/history").json())  # hidden too


def test_adult_sites_are_hidden_but_keep_their_settings(client, library, adult_site):
    keys = [s["key"] for s in client.get("/api/sources").json()]
    assert "demo18" in keys and next(s for s in client.get("/api/sources").json() if s["key"] == "demo18")["adult"]
    client.put("/api/settings", json={"download_limits": {"demo18": {"chapters": 1, "pages": 1,
                                                                     "images_per_second": 1}}})
    hide(client)
    assert "demo18" not in [s["key"] for s in client.get("/api/sources").json()]
    assert "demo18" not in client.get("/api/settings").json()["download_limits"]
    r = client.get("/api/search", params={"source": "demo18", "q": "tower"})
    assert r.status_code == 403
    # Saving the settings page (which did not show demo18) keeps its place and limits.
    client.put("/api/settings", json={"source_order": ["demo"], "download_limits": {}})
    assert library.app_settings.source_order == ["demo", "demo18"]
    assert library.app_settings.download_limits["demo18"]["chapters"] == 1
    hide(client, True)
    assert "demo18" in [s["key"] for s in client.get("/api/sources").json()]


def test_stats_leave_out_hidden_titles_and_genres(client, library, two_series):
    adult, normal = two_series
    with library.Session.begin() as s:
        s.get(Series, adult).genres = ["Smut"]
    hide(client)
    st = client.get("/api/stats").json()
    assert "Smut" not in {g["genre"] for g in st["genres"]}
    assert st["series"]["total"] == 2  # totals still count the whole library


def test_adult_sites_are_only_searched_for_adult_series(library, adult_site, demo_indexer):
    from manhuascraper.db import SeriesSource

    normal = library.add_series("1", MonitorMode.NONE)  # the demo index entry is not 18+
    demo_indexer.state.results = [adult_hit("The Tower: Return?", "2")]
    adult = library.add_series("2", MonitorMode.NONE)
    with library.Session() as s:
        links = {(lk.series_id, lk.source): lk.source_series_id for lk in s.scalars(select(SeriesSource))}
    assert (normal, "demo18") not in links and links[(normal, "demo")] == "tower"
    assert links[(adult, "demo18")] == "tower"
    # By hand it still works.
    library.set_source_link(normal, "demo18", "tower")
    with library.Session() as s:
        assert any(lk.source == "demo18" and lk.source_series_id for lk in s.get(Series, normal).links)
