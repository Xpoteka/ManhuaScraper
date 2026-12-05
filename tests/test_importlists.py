"""Import lists: syncing, matching, filters, exclusions and the API."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import lists
from manhuascraper.db import ImportItemState, ImportListItem, Series
from manhuascraper.importlists import kind_bucket
from manhuascraper.indexers.base import IndexerSummary
from manhuascraper.lists.base import ListEntry, ListError, ListField, ListProvider
from manhuascraper.web import create_app


class FakeHttp:
    def close(self):
        pass


class FakeList(ListProvider):
    """A list whose entries the tests set directly."""

    key = "fakelist"
    name = "Fake List"
    base_url = "https://list.example"
    fields = [ListField("username", "User name")]
    entries: list[ListEntry] = []
    error: str | None = None
    reads = 0

    def __init__(self, http=None):
        super().__init__(FakeHttp())

    def fetch(self, settings):
        FakeList.reads += 1
        if FakeList.error:
            raise ListError(FakeList.error)
        return list(FakeList.entries)


def hit(iid: str, title: str, alts=(), type_="Manhwa") -> IndexerSummary:
    return IndexerSummary("demoidx", iid, title, None, f"https://index.example/series/{iid}", "2020", type_, 10.0,
                          list(alts))


@pytest.fixture
def fake_list():
    lists.available()
    FakeList.entries, FakeList.error, FakeList.reads = [], None, 0
    lists._registry["fakelist"] = FakeList
    yield FakeList
    lists._registry.pop("fakelist", None)


@pytest.fixture
def mgr(library, fake_list, demo_indexer):
    demo_indexer.state.results = [hit("1", "The Tower: Return?", ["Tower Return"]),
                                  hit("2", "Solo Leveling", ["Na Honjaman Level Up"]),
                                  hit("3", "Omniscient Reader", ["Jeonjijeok Dokja Sijeom"])]
    return library.import_lists


def items(library, list_id):
    with library.Session() as session:
        return {i.external_id: (i.state, i.series_id, i.note) for i in
                session.scalars(select(ImportListItem).where(ImportListItem.list_id == list_id))}


def test_kind_buckets():
    assert kind_bucket("Manhwa") == "manhwa"
    assert kind_bucket("One-shot") == "one-shot"
    assert kind_bucket("one_shot") == "one-shot"
    assert kind_bucket("Doujinshi") == "other"
    assert kind_bucket(None) is None


def test_sync_adds_matches_and_remembers(library, mgr, fake_list, demo_indexer):
    fake_list.entries = [
        ListEntry("a", "Solo Leveling", ["Na Honjaman Level Up"], status="reading", kind="Manhwa"),
        ListEntry("b", "Something Nobody Lists", status="reading"),
        ListEntry("c", "Some Novel", status="reading", kind="Light Novel"),
        ListEntry("d", "Omniscient Reader", status="dropped"),
    ]
    lid = mgr.create("fakelist", {"username": " kenny "}, monitor="none")
    counts = mgr.sync(lid)
    assert counts["added"] == 1 and counts["unmatched"] == 1
    got = items(library, lid)
    assert got["a"][0] == ImportItemState.ADDED and got["a"][1]
    assert got["b"][0] == ImportItemState.UNMATCHED
    assert got["c"][0] == ImportItemState.FILTERED and "novel" in got["c"][2]
    assert got["d"][0] == ImportItemState.FILTERED  # dropped is not imported by default
    with library.Session() as session:
        s = session.get(Series, got["a"][1])
        assert (s.indexer, s.indexer_id, s.monitored) == ("demoidx", "2", False)

    # The next sync looks nothing up again (the unmatched one waits for metadata_refresh_hours).
    searches = len(demo_indexer.state.searches)
    assert mgr.sync(lid)["added"] == 0
    assert len(demo_indexer.state.searches) == searches


def test_existing_series_is_not_added_twice(library, mgr, fake_list):
    sid = library.add_series("1", monitor="none")
    fake_list.entries = [ListEntry("x", "The Tower: Return?", status="reading"),
                         ListEntry("y", "tower return", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    got = items(library, lid)
    assert got["x"] == (ImportItemState.EXISTING, sid, None)
    assert got["y"][0] == ImportItemState.EXISTING and got["y"][1] == sid
    with library.Session() as session:
        assert len(session.scalars(select(Series)).all()) == 1


def test_known_indexer_id_skips_title_matching(library, mgr, fake_list, demo_indexer):
    fake_list.entries = [ListEntry("m", "Some Other Name", ids={"demoidx": "3"})]
    lid = mgr.create("fakelist", {"username": "u"})
    before = len(demo_indexer.state.searches)
    mgr.sync(lid)
    assert items(library, lid)["m"][0] == ImportItemState.ADDED
    assert len(demo_indexer.state.searches) == before  # no search: the id was known


@pytest.fixture
def fallback_idx(library):
    """A second metadata indexer (like MangaDex) tried when the main one does not list a series."""
    from manhuascraper import indexers
    from test_fallback_indexer import FallbackIndexer

    FallbackIndexer.results = [IndexerSummary("demofb", "fb1", "Dungeon Crawler Carl", type="Comic",
                                              url="https://fallback.example/title/fb1")]
    FallbackIndexer.searches = []
    indexers._registry["demofb"] = FallbackIndexer
    library.app_settings.fallback_indexers = ["demofb"]
    yield FallbackIndexer
    indexers._registry.pop("demofb", None)


def test_fallback_indexer_id_from_the_list(library, mgr, fake_list, fallback_idx):
    fake_list.entries = [ListEntry("f", "Some Title", ids={"demofb": "fb1"})]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    state, sid, note = items(library, lid)["f"]
    assert state == ImportItemState.ADDED and note == "same id"
    with library.Session() as session:
        assert (session.get(Series, sid).indexer, session.get(Series, sid).indexer_id) == ("demofb", "fb1")
    assert fallback_idx.searches == []  # the id was enough


def test_title_found_only_on_the_fallback_indexer(library, mgr, fake_list, fallback_idx):
    fake_list.entries = [ListEntry("f", "Dungeon Crawler Carl", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    state, sid, note = items(library, lid)["f"]
    assert state == ImportItemState.ADDED and "on Fallback Index" in note
    with library.Session() as session:
        assert session.get(Series, sid).indexer == "demofb"


def test_broken_fallback_indexer_leaves_the_entry_unmatched(library, mgr, fake_list, fallback_idx, monkeypatch):
    from manhuascraper.sources.base import SourceError

    monkeypatch.setattr(fallback_idx, "search", lambda self, q: (_ for _ in ()).throw(SourceError("down")))
    fake_list.entries = [ListEntry("f", "Dungeon Crawler Carl", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    state, sid, note = items(library, lid)["f"]
    assert state == ImportItemState.UNMATCHED and sid is None
    assert note == "Not found on Demo Index or Fallback Index"


def test_deleted_series_is_not_added_back(library, mgr, fake_list):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    sid = items(library, lid)["a"][1]
    library.delete_series(sid)
    assert items(library, lid)["a"] == (ImportItemState.ADDED, None, "matched by title (100%)")
    mgr.sync(lid)
    with library.Session() as session:
        assert session.scalars(select(Series)).all() == []
    # ... until the user asks for it again.
    item_id = _item_id(library, lid, "a")
    assert mgr.retry_item(item_id) == ImportItemState.ADDED
    assert items(library, lid)["a"][1] is not None


def _item_id(library, lid, ext):
    with library.Session() as session:
        return session.scalar(select(ImportListItem.id).where(ImportListItem.list_id == lid,
                                                              ImportListItem.external_id == ext))


def test_entries_gone_from_the_list_are_forgotten_but_series_stay(library, mgr, fake_list):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    fake_list.entries = []
    mgr.sync(lid)
    assert items(library, lid) == {}
    with library.Session() as session:
        assert len(session.scalars(select(Series)).all()) == 1


def test_filters_change_brings_skipped_entries_back(library, mgr, fake_list):
    fake_list.entries = [ListEntry("d", "Omniscient Reader", status="dropped", kind="Manhwa"),
                         ListEntry("t", "The Tower: Return?", status="reading", kind="Manga")]
    lid = mgr.create("fakelist", {"username": "u"}, kinds=["manhwa", "manhua"])
    mgr.sync(lid)
    got = items(library, lid)
    assert got["d"][0] == got["t"][0] == ImportItemState.FILTERED
    assert "Manga is not imported" in got["t"][2]
    mgr.update(lid, statuses=["reading", "dropped"])
    mgr.sync(lid)
    got = items(library, lid)
    assert got["d"][0] == ImportItemState.ADDED
    assert got["t"][0] == ImportItemState.FILTERED


def test_type_learnt_from_the_indexer_is_filtered(library, mgr, fake_list, demo_indexer):
    demo_indexer.state.results = [hit("9", "Berserk", type_="Manga")]
    fake_list.entries = [ListEntry("b", "Berserk", status="reading")]  # the list does not say the type
    lid = mgr.create("fakelist", {"username": "u"}, kinds=["manhua"])
    mgr.sync(lid)
    with library.Session() as session:
        it = session.scalar(select(ImportListItem).where(ImportListItem.external_id == "b"))
        assert it.state == ImportItemState.FILTERED and it.kind == "Manga"


def test_ignore_and_match_by_hand(library, mgr, fake_list):
    fake_list.entries = [ListEntry("b", "Nobody Knows This", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    item_id = _item_id(library, lid, "b")
    mgr.ignore_item(item_id)
    assert items(library, lid)["b"][0] == ImportItemState.IGNORED
    mgr.sync(lid)
    assert items(library, lid)["b"][0] == ImportItemState.IGNORED
    mgr.ignore_item(item_id, False)
    sid = mgr.match_item(item_id, "3")
    assert items(library, lid)["b"] == (ImportItemState.ADDED, sid, "Picked by you")
    # Picking a series that is already in the library links to it.
    fake_list.entries.append(ListEntry("c", "Again Unknown", status="reading"))
    mgr.sync(lid)
    assert mgr.match_item(_item_id(library, lid, "c"), "3") == sid
    assert items(library, lid)["c"][0] == ImportItemState.EXISTING


def test_read_error_is_kept_on_the_list(library, mgr, fake_list):
    fake_list.error = "AniList has no user called x"
    lid = mgr.create("fakelist", {"username": "x"})
    with pytest.raises(ListError):
        mgr.sync(lid)
    assert mgr.sync_due(force=True) == 1
    from manhuascraper.db import ImportList
    with library.Session() as session:
        il = session.get(ImportList, lid)
        assert il.last_error == "AniList has no user called x" and il.last_sync_at is not None
    fake_list.error = None
    mgr.sync(lid)
    with library.Session() as session:
        assert session.get(ImportList, lid).last_error is None


def test_failed_add_is_retried(library, mgr, fake_list, demo_indexer, monkeypatch):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    real = library.add_series
    monkeypatch.setattr(library, "add_series", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("site down")))
    assert mgr.sync(lid)["failed"] == 1
    assert items(library, lid)["a"][0] == ImportItemState.NEW
    monkeypatch.setattr(library, "add_series", real)
    assert mgr.sync(lid)["added"] == 1


def test_create_validates(library, mgr):
    with pytest.raises(ValueError, match="User name is required"):
        mgr.create("fakelist", {})
    with pytest.raises(ValueError, match="Unknown import list type"):
        mgr.create("nope", {"username": "u"})
    with pytest.raises(ValueError, match="reading state"):
        mgr.create("fakelist", {"username": "u"}, statuses=["reading", "bogus"])
    with pytest.raises(ValueError, match="monitor"):
        mgr.create("fakelist", {"username": "u"}, monitor="maybe")
    with pytest.raises(ValueError, match="type"):
        mgr.create("fakelist", {"username": "u"}, kinds=["comic"])
    mgr.create("fakelist", {"username": "u"})
    with pytest.raises(ValueError, match="already set up"):
        mgr.create("fakelist", {"username": "u"})


def test_changing_the_user_starts_over(library, mgr, fake_list):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    mgr.update(lid, settings={"username": "someone else"}, name="Theirs")
    assert items(library, lid) == {}
    assert mgr.due() == [lid]


def test_schedule(library, mgr, fake_list):
    lid = mgr.create("fakelist", {"username": "u"})
    assert mgr.due() == [lid]
    assert mgr.sync_due() == 1
    assert mgr.due() == []
    library.app_settings.import_lists_interval_hours = 1
    from datetime import timedelta
    from manhuascraper.db import utcnow
    assert mgr.due(utcnow() + timedelta(hours=1, minutes=1)) == [lid]
    mgr.update(lid, enabled=False)
    assert mgr.due(utcnow() + timedelta(days=2)) == []
    assert mgr._next_due() is None


def test_merge_keeps_list_link(library, mgr, fake_list):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    sid = items(library, lid)["a"][1]
    other = library.add_series(source="demo", series_id="tower", monitor="none")
    library.merge_series(sid, other)
    assert items(library, lid)["a"][1] == other


def test_delete_list_keeps_series(library, mgr, fake_list):
    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading")]
    lid = mgr.create("fakelist", {"username": "u"})
    mgr.sync(lid)
    mgr.delete(lid)
    with library.Session() as session:
        assert len(session.scalars(select(Series)).all()) == 1
        assert session.scalars(select(ImportListItem)).all() == []


# ------------------------------------------------------------------ API


@pytest.fixture
def client(library, mgr):
    return TestClient(create_app(library, start_background=False, auth=False))


def wait_sync(library):
    for _ in range(200):
        if not library.import_lists.running:
            return
        time.sleep(0.02)


def test_api_flow(client, library, fake_list):
    meta = client.get("/api/importlists/providers").json()
    keys = [p["key"] for p in meta["providers"]]
    assert keys[:5] == ["anilist", "myanimelist", "mangaupdates", "kitsu", "mangadex"]
    assert meta["default_statuses"] == ["reading", "planning", "completed", "paused"]
    al = meta["providers"][0]
    assert al["fields"][0]["name"] == "username" and al["has_statuses"]

    fake_list.entries = [ListEntry("a", "Solo Leveling", status="reading"),
                         ListEntry("b", "Unknown Thing", status="planning", cover_url="https://uploads.mangadex.org/covers/x/y.jpg")]
    r = client.post("/api/importlists/test", json={"provider": "fakelist", "settings": {"username": "u"}})
    assert r.status_code == 200 and r.json()["count"] == 2 and r.json()["statuses"] == {"reading": 1, "planning": 1}

    r = client.post("/api/importlists", json={"provider": "fakelist", "settings": {"username": "u"}, "monitor": "none"})
    assert r.status_code == 201, r.text
    lid = r.json()["id"]
    assert r.json()["name"] == "Fake List u"
    assert client.post(f"/api/importlists/{lid}/sync").json()["started"] is True
    wait_sync(library)

    lst = client.get("/api/importlists").json()
    assert lst["lists"][0]["counts"] == {"added": 1, "unmatched": 1, "total": 2}
    its = client.get(f"/api/importlists/{lid}/items").json()
    assert [i["state"] for i in its] == ["added", "unmatched"]
    assert its[0]["series_title"] == "Solo Leveling"
    assert its[1]["cover_url"].startswith("/api/indexer/image?")
    assert [i["title"] for i in client.get(f"/api/importlists/{lid}/items?state=unmatched").json()] == ["Unknown Thing"]
    assert client.get(f"/api/importlists/{lid}/items?state=bogus").status_code == 400

    b = its[1]["id"]
    assert client.post(f"/api/importlists/items/{b}/ignore", json={"ignored": True}).json()["state"] == "ignored"
    r = client.post(f"/api/importlists/items/{b}/match", json={"url": "https://index.example/series/3"})
    assert r.status_code == 200 and r.json()["state"] == "added" and r.json()["series_title"] == "Omniscient Reader"
    assert client.post(f"/api/importlists/items/{b}/match", json={}).status_code == 400

    client.delete(f"/api/series/{its[0]['series_id']}")
    assert client.get(f"/api/importlists/{lid}/items?state=removed").json()[0]["title"] == "Solo Leveling"
    a = its[0]["id"]
    assert client.post(f"/api/importlists/items/{a}/retry").json()["state"] == "added"

    r = client.patch(f"/api/importlists/{lid}", json={"name": "Mine", "statuses": ["reading"], "enabled": False})
    assert r.json()["name"] == "Mine" and r.json()["statuses"] == ["reading"] and r.json()["enabled"] is False
    assert client.patch(f"/api/importlists/{lid}", json={"monitor": "x"}).status_code == 400
    assert client.get("/api/importlists/999").status_code == 404
    assert client.post("/api/importlists/items/999/retry").status_code == 404
    assert client.delete(f"/api/importlists/{lid}").status_code == 204
    assert client.get("/api/importlists").json()["lists"] == []


def test_api_errors(client, fake_list):
    fake_list.error = "No such user"
    r = client.post("/api/importlists/test", json={"provider": "fakelist", "settings": {"username": "u"}})
    assert r.status_code == 422 and r.json()["detail"] == "No such user"
    r = client.post("/api/importlists/test", json={"provider": "fakelist", "settings": {}})
    assert r.status_code == 400
    r = client.post("/api/importlists", json={"provider": "nope", "settings": {}})
    assert r.status_code == 400


def test_api_settings_and_status(client):
    assert client.get("/api/settings").json()["import_lists_interval_hours"] == 6
    assert client.put("/api/settings", json={"import_lists_interval_hours": 0}).status_code == 400
    assert client.put("/api/settings", json={"import_lists_interval_hours": 12}).json()["import_lists_interval_hours"] == 12
    st = client.get("/api/status").json()["import_lists"]
    assert st == {"syncing": None, "last_run": None, "next_run": None}
    assert client.post("/api/importlists/sync").json() == {"started": True}
