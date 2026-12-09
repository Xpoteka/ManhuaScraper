"""A big library must stay quick to list: the kept list, the short answers, the cover copies and the indexes."""

from __future__ import annotations

import gzip
import io
import json
import os
import sqlite3
from datetime import datetime, timezone

import pytest
from conftest import drain, image_bytes
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from manhuascraper import db, filters, librarylist, thumbs
from manhuascraper.db import Chapter, DownloadState, Series
from manhuascraper.librarylist import LIST_FIELDS
from manhuascraper.web import create_app


@pytest.fixture
def client(library):
    return TestClient(create_app(library, start_background=False, auth=False))


def add(client, monitor="all", series_id="tower"):
    r = client.post("/api/series", json={"source": "demo", "series_id": series_id, "monitor": monitor})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def builds(client) -> int:
    return client.app.state.listing.builds


# ------------------------------------------------------------------ the kept list

def test_the_list_is_built_once_and_kept_until_the_database_changes(client, library):
    sid = add(client, monitor="none")
    first = client.get("/api/series").json()
    assert builds(client) == 1
    # Asking again, and asking for the filters (which count the same list), builds nothing.
    assert client.get("/api/series").json() == first
    info = client.get("/api/filters").json()
    assert builds(client) == 1
    assert info["total"] == 1 and info["counts"]["all"] == 1

    # Anything written to the database shows up in the very next answer.
    assert first[0]["downloaded_count"] == 0
    with library.Session.begin() as s:
        s.scalars(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 1.0)).one().state = DownloadState.DOWNLOADED
    assert client.get("/api/series").json()[0]["downloaded_count"] == 1
    assert builds(client) == 2
    client.patch(f"/api/series/{sid}", json={"monitored": True})
    assert client.get("/api/series").json()[0]["monitored"] is True


def test_the_list_is_built_again_after_a_while_even_when_nothing_was_written(client, monkeypatch):
    """The date filters ("added in the last 7 days") move with the clock."""
    add(client, monitor="none")
    client.get("/api/series")
    client.get("/api/series")
    assert builds(client) == 1
    monkeypatch.setattr(librarylist, "MAX_AGE", -1.0)
    client.get("/api/series")
    assert builds(client) == 2


def test_the_list_says_what_the_series_page_says(client, library):
    sid = add(client)
    drain(library)
    row = client.get("/api/series").json()[0]
    one = client.get(f"/api/series/{sid}").json()
    shared = set(row) & set(one)
    assert {"id", "title", "library_title", "status", "sources", "cover", "adult", "authors", "added_at", "indexer_name",
            *filters.COUNT_KEYS} <= shared
    # Compared as JSON text: a date is written the same way in both.
    assert {k: row[k] for k in shared - {"filters"}} == {k: one[k] for k in shared - {"filters"}}
    assert set(LIST_FIELDS) <= set(row)
    # The newest chapter's date comes with the counts (it used to be a second pass over every chapter).
    dates = [c["published_at"] for c in one["chapters"] if c["published_at"]]
    assert row["latest_chapter_at"] == (max(dates) if dates else None)


def test_counts_and_latest_in_one_pass(library):
    sid = library.add_series(source="demo", series_id="tower")
    with library.Session.begin() as s:
        for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
            ch.published_at = datetime(2026, 1, int(ch.number) if ch.number < 28 else 28, tzinfo=timezone.utc)
    with library.Session() as s:
        counts, latest = filters.chapter_counts_and_latest(s)
        assert counts == filters.chapter_counts(s)
        assert latest[sid].replace(tzinfo=None) == datetime(2026, 1, 28)
        one, one_latest = filters.chapter_counts_and_latest(s, sid)
        assert one == {sid: counts[sid]} and one_latest == latest


def test_18_plus_series_are_left_out_of_the_list_when_hidden(client):
    plain = add(client, monitor="none")
    client.patch(f"/api/series/{plain}", json={"adult": True})
    assert [s["id"] for s in client.get("/api/series").json()] == [plain]
    client.put("/api/settings", json={"show_adult": False})
    assert client.get("/api/series").json() == []
    assert client.get("/api/filters").json()["total"] == 0
    client.put("/api/settings", json={"show_adult": True})
    assert [s["id"] for s in client.get("/api/series").json()] == [plain]


# ------------------------------------------------------------------ short answers

def test_fields_leaves_out_every_other_key(client):
    add(client, monitor="none")
    full = client.get("/api/series").json()
    short = client.get("/api/series", params={"fields": "id, title,missing_count,filters,title"}).json()
    assert [list(s) for s in short] == [["id", "title", "missing_count", "filters"]]
    assert short[0] == {k: full[0][k] for k in ("id", "title", "missing_count", "filters")}
    ui = client.get("/api/series", params={"fields": ",".join(LIST_FIELDS)})
    assert ui.status_code == 200 and set(ui.json()[0]) == set(LIST_FIELDS)
    assert len(ui.content) < len(json.dumps(full))

    r = client.get("/api/series", params={"fields": "id,nope,worse"})
    assert r.status_code == 400 and r.json()["detail"] == "Unknown field(s): nope, worse"
    # With a filter too.
    assert client.get("/api/series", params={"filter": "monitored", "fields": "id"}).json() == []
    assert client.get("/api/series", params={"filter": "unmonitored", "fields": "id"}).json() == [{"id": full[0]["id"]}]
    assert client.get("/api/series", params={"filter": "nope"}).status_code == 404


def test_an_unchanged_list_is_not_sent_again(client, library):
    sid = add(client, monitor="none")
    r = client.get("/api/series")
    etag = r.headers["etag"]
    assert etag.startswith('W/"') and r.headers["cache-control"] == "private, no-cache"
    again = client.get("/api/series", headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == etag
    # Browsers may send several, or the strong form.
    assert client.get("/api/series", headers={"If-None-Match": f'"other", {etag.removeprefix("W/")}'}).status_code == 304
    assert client.get("/api/series", headers={"If-None-Match": '"other"'}).status_code == 200
    # Another choice of keys is another answer.
    assert client.get("/api/series", params={"fields": "id"}).headers["etag"] != etag

    with library.Session.begin() as s:
        s.get(Series, sid).title = "Renamed"
    changed = client.get("/api/series", headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.headers["etag"] != etag and changed.json()[0]["title"] == "Renamed"


def test_answers_travel_compressed(client):
    add(client, monitor="none")
    r = client.get("/api/series")  # the test client takes gzip, like a browser
    assert r.headers["content-encoding"] == "gzip" and "Accept-Encoding" in r.headers["vary"]
    assert r.json()[0]["title"]  # compressed once, not twice
    plain = client.get("/api/series", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers and plain.json() == r.json()
    # What is on the wire is the copy made ahead of time.
    snap = client.app.state.listing.get()
    assert gzip.decompress(snap.payload().gzipped) == snap.payload().body == plain.content
    # The app's own files and the other JSON answers too.
    assert client.get("/app.js").headers["content-encoding"] == "gzip"
    assert client.get("/api/filters").headers["content-encoding"] == "gzip"


def test_status_carries_the_numbers_for_the_menu_badges(client, library):
    assert client.get("/api/status").json()["queue"] == {"total": 0, "failed": 0}
    sid = add(client)  # monitor all: the three free chapters are queued
    assert client.get("/api/status").json()["queue"] == {"total": 3, "failed": 0}
    with library.Session.begin() as s:
        chapters = {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}
        chapters[1.0].state = DownloadState.FAILED
        chapters[2.0].state = DownloadState.DOWNLOADING
    assert client.get("/api/status").json()["queue"] == {"total": 2, "failed": 1}
    assert client.get("/api/queue").json()["total"] == 2
    # Hidden 18+ series are not counted.
    client.patch(f"/api/series/{sid}", json={"adult": True})
    client.put("/api/settings", json={"show_adult": False})
    assert client.get("/api/status").json()["queue"] == {"total": 0, "failed": 0}


# ------------------------------------------------------------------ indexes

def test_new_indexes_are_added_to_a_database_from_an_older_version(tmp_path, library):
    path = library.settings.db_path
    wanted = {"ix_chapters_queue", "ix_chapter_releases_usable"}

    def names():
        with sqlite3.connect(path) as conn:
            return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}

    assert wanted <= names()
    library.stop()
    with sqlite3.connect(path) as conn:
        for name in wanted:
            conn.execute(f"DROP INDEX {name}")
    assert not wanted & names()
    engine = db.make_engine(str(path))  # what a start does
    assert wanted <= names()
    assert db._create_missing_indexes(engine) == []  # nothing left to add
    # The download worker's "next chapter" question is answered from the index.
    with sqlite3.connect(path) as conn:
        plan = " ".join(r[3] for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM chapters WHERE state = 'QUEUED' ORDER BY queued_at, series_id, number LIMIT 1"))
    assert "ix_chapters_queue" in plan and "TEMP B-TREE" not in plan
    engine.dispose()


# ------------------------------------------------------------------ cover copies

def _cover(library, client, size=(600, 900), fmt="PNG"):
    sid = add(client, monitor="none")
    with library.Session() as s:
        folder = library.downloader.series_dir(s.get(Series, sid))
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("cover.*"):
        old.unlink()
    path = folder / f"cover.{fmt.lower()}"
    path.write_bytes(image_bytes(color=(200, 30, 30), size=size, fmt=fmt))
    return sid, path


def _size(response):
    assert response.status_code == 200
    with Image.open(io.BytesIO(response.content)) as img:
        return img.format, img.size


def test_covers_come_in_the_width_asked_for(client, library, monkeypatch):
    monkeypatch.setattr(library, "_save_cover_async", lambda *a, **k: None)
    sid, path = _cover(library, client)
    cache = library.settings.data_dir / "cache" / "covers"
    assert _size(client.get(f"/api/series/{sid}/cover")) == ("PNG", (600, 900))  # as saved, without a width
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 96})) == ("JPEG", (96, 144))
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 34})) == ("JPEG", (96, 144))  # the smallest kept
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 200})) == ("JPEG", (240, 360))
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 480})) == ("JPEG", (480, 720))
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 2000})) == ("JPEG", (480, 720))  # the largest kept
    assert sorted(p.relative_to(cache).as_posix() for p in cache.rglob("*.jpg")) == [f"240/{sid}.jpg", f"480/{sid}.jpg", f"96/{sid}.jpg"]
    r = client.get(f"/api/series/{sid}/cover", params={"w": 96})
    assert "max-age=3600" in r.headers["cache-control"] and len(r.content) < path.stat().st_size
    assert client.get(f"/api/series/{sid}/cover", params={"w": 0}).status_code == 422
    assert client.get("/api/series/999/cover", params={"w": 96}).status_code == 404

    # A copy is made once ...
    small = cache / "96" / f"{sid}.jpg"
    made = small.stat().st_mtime_ns
    client.get(f"/api/series/{sid}/cover", params={"w": 96})
    assert small.stat().st_mtime_ns == made
    # ... and again when the cover is replaced.
    path.write_bytes(image_bytes(color=(10, 200, 10), size=(300, 300)))
    os.utime(path, ns=(made + 5_000_000_000, made + 5_000_000_000))
    assert _size(client.get(f"/api/series/{sid}/cover", params={"w": 96})) == ("JPEG", (96, 96))

    # Deleting the series takes its copies along.
    assert client.delete(f"/api/series/{sid}").status_code == 204
    assert list(cache.rglob("*.jpg")) == []


def test_a_small_cover_is_never_enlarged(tmp_path):
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(image_bytes(size=(120, 180), fmt="JPEG"))
    out = thumbs.thumbnail(tmp_path / "cache", 7, cover, 240)
    assert out == tmp_path / "cache" / "240" / "7.jpg"
    with Image.open(out) as img:
        assert img.size == (120, 180)
    assert [thumbs.pick_width(w) for w in (1, 96, 97, 240, 300, 9999)] == [96, 96, 240, 240, 480, 480]


def test_see_through_covers_get_the_page_colour_behind_them(tmp_path):
    cover = tmp_path / "cover.png"
    Image.new("RGBA", (200, 300), (255, 0, 0, 0)).save(cover)
    with Image.open(thumbs.thumbnail(tmp_path / "cache", 1, cover, 96)) as img:
        assert img.mode == "RGB" and all(abs(a - b) <= 3 for a, b in zip(img.getpixel((10, 10)), (22, 24, 29)))


def test_a_cover_that_cannot_be_read_is_sent_as_it_is(client, library, monkeypatch):
    monkeypatch.setattr(library, "_save_cover_async", lambda *a, **k: None)
    sid, path = _cover(library, client)
    path.write_bytes(b"\x89PNG fake")
    r = client.get(f"/api/series/{sid}/cover", params={"w": 96})
    assert r.status_code == 200 and r.content == b"\x89PNG fake"
    cache = library.settings.data_dir / "cache" / "covers"
    assert not list(cache.rglob("*.tmp")) and not list(cache.rglob("*.jpg"))  # nothing half-made is left behind
