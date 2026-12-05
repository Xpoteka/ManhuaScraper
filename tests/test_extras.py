"""Rich metadata for the reader (2.2.0): AniList and MangaDex extras, chapter names, the reader API fields."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from conftest import FakeResponse, drain, image_bytes
from fastapi.testclient import TestClient

from manhuascraper import extras as ex
from manhuascraper.db import Chapter, ImportList, ImportListItem, IndexState, Series, SeriesExtra
from manhuascraper.indexers.mangaupdates import MangaUpdates, parse_tags
from manhuascraper.matching import chapter_name
from manhuascraper.web import create_app

FIX = Path(__file__).parent / "fixtures"
MEDIA = json.loads((FIX / "anilist_media.json").read_text())
MU_ID = "15180124327"  # Solo Leveling; "6z1uqw7" in base 36
MD_ID = "32d76d19-8a05-4db0-9fc2-e0b0648fe9d0"


def manga(mid=MD_ID, mu="6z1uqw7", al="105398", title="Na Honjaman Level-Up", mal="121496"):
    links = {k: v for k, v in (("mu", mu), ("al", al), ("mal", mal)) if v}
    return {"id": mid, "type": "manga",
            "attributes": {"title": {"ko-ro": title}, "altTitles": [{"en": "Solo Leveling"}], "links": links},
            "relationships": [{"type": "cover_art", "attributes": {"fileName": "abc.jpg"}}]}


def feed_item(chapter, title, volume=None):
    return {"attributes": {"chapter": chapter, "title": title, "volume": volume}}


class FakeHttp:
    """Answers AniList GraphQL, MangaDex JSON and image requests from dictionaries; records them all."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.media: dict[int, dict] = {105398: MEDIA["data"]["Media"]}
        self.by_mal: dict[int, int] = {121496: 105398}
        self.search: list[dict] = []
        self.md_search: list[dict] = [manga()]
        self.md_manga: dict[str, dict] = {MD_ID: manga()}
        self.feed: list[dict] = [feed_item("1", "The Weakest Hunter", "1"), feed_item("1", None, "1"),
                                 feed_item("2", "Chapter 2"), feed_item("3", "Double Dungeon", "1"),
                                 feed_item(None, "Oneshot")]
        self.fail: set[str] = set()

    def request(self, method, url, check=True, params=None, json=None, headers=None, **kw):
        self.calls.append((url, {"params": params, "json": json}))
        if any(f in url for f in self.fail):
            raise ex.ExtrasError("down")
        if url == ex.ANILIST_API:
            v = json["variables"]
            if "Page(" in json["query"]:
                return FakeResponse(data={"data": {"Page": {"media": self.search}}})
            mid = v.get("id") or self.by_mal.get(v.get("mal"))
            if mid not in self.media:
                return FakeResponse(data={"errors": [{"message": "Not Found.", "status": 404}], "data": {"Media": None}})
            return FakeResponse(data={"data": {"Media": self.media[mid]}})
        path = url[len(ex.MANGADEX_API):]
        if path == "/manga":
            return FakeResponse(data={"result": "ok", "data": self.md_search})
        if path.endswith("/feed"):
            offset = int(dict(params)["offset"])
            return FakeResponse(data={"result": "ok", "data": self.feed[offset:offset + 500], "total": len(self.feed)})
        mid = path.split("/")[2]
        if mid in self.md_manga:
            return FakeResponse(data={"result": "ok", "data": self.md_manga[mid]})
        return FakeResponse(status_code=404, data={"result": "error"})

    def get(self, url, headers=None, **kw):
        self.calls.append((url, {}))
        return FakeResponse(image_bytes())

    def close(self):
        pass


@pytest.fixture
def http():
    return FakeHttp()


@pytest.fixture
def lib(library, http):
    library.app_settings.extra_metadata = True
    library.extras = ex.Extras(library, anilist_http=http, mangadex_http=http, image_http=http)
    return library


def add_series(lib, title="Solo Leveling", indexer="mangaupdates", indexer_id=MU_ID, adult=False, chapters=(1, 2, 3),
               series_type="Manhwa", year="2018") -> int:
    with lib.Session.begin() as session:
        s = Series(title=title, library_title=title, index_state=IndexState.LINKED, indexer=indexer,
                   indexer_id=indexer_id, series_type=series_type, year=year, adult=adult, folder=title,
                   alt_titles=["Na Honjaman Level Up"], authors=["Chugong"], artists=["DUBU"], tags=["Dungeon/s"])
        for n in chapters:
            s.chapters.append(Chapter(number=float(n)))
        session.add(s)
        session.flush()
        return s.id


def wait_idle(lib) -> None:
    """Let background look-ups (started by adding a series) finish."""
    for _ in range(200):
        if not lib.extras._busy and not any(t.name.startswith("extras-") for t in threading.enumerate()):
            return
        time.sleep(0.01)


def extra(lib, sid) -> SeriesExtra | None:
    with lib.Session() as session:
        return session.get(SeriesExtra, sid)


# ------------------------------------------------------------------ pure parsing


@pytest.mark.parametrize("title,number,expected", [
    ("Chapter 12 - The Return", 12, "The Return"),
    ("Chapter 12 : The Return", 12, "The Return"),
    ("Chapter 12", 12, None),
    ("Ch. 12.5", 12.5, None),
    ("Ep. 313", 313, None),
    ("Episode 12: Fight", 12, "Fight"),
    ("Vol. 2 Ch. 12 - Hi", 12, "Hi"),
    ("Season 2 Episode 3 - Return", 3, "Return"),
    ("12 - Name", 12, "Name"),
    ("12", 12, None),
    ("#5 Moon", 5, "Moon"),
    ("100 Days Later", 5, "100 Days Later"),
    ("2 Years Later", 2, "2 Years Later"),
    ("The Weakest Hunter", 1, "The Weakest Hunter"),
    ("Chapter 12 [END]", 12, None),
    ("", 1, None),
    (None, 1, None),
])
def test_chapter_name(title, number, expected):
    assert chapter_name(title, number) == expected


def test_parse_anilist():
    out = ex.parse_anilist(MEDIA["data"]["Media"])
    assert out["anilist_id"] == "105398" and out["mal_id"] == "121496"
    assert out["banner_url"].startswith("https://s4.anilist.co/") and out["score"] == 84
    assert out["start_date"] == "2018-03-04" and out["end_date"] == "2023-05-31"
    assert [t["rank"] for t in out["tags"]] == sorted((t["rank"] for t in out["tags"]), reverse=True)
    twist = next(t for t in out["tags"] if t["name"] == "Twist ending")
    assert twist["spoiler"] and not twist["adult"]
    assert next(t for t in out["tags"] if t["name"] == "Nudity")["adult"]
    assert out["characters"][0] == {"name": "Jin-U Seong", "native": "성진우", "role": "Main",
                                    "image": out["characters"][0]["image"], "url": "https://anilist.co/character/129928",
                                    "anilist_id": 129928}
    assert out["staff"][0]["image"] is None  # AniList's grey placeholder
    assert out["staff"][0]["role"] == "Story (chs 1-92)"  # staff roles stay as written
    assert out["relations"][0]["relation"] == "Adaptation" and out["relations"][0]["type"] == "Anime"
    assert out["relations"][2] | {"image": None} == {
        "relation": "Sequel", "anilist_id": "179445", "title": out["relations"][2]["title"], "type": "Manga",
        "format": "MANGA", "image": None, "url": "https://anilist.co/manga/179445", "adult": False}
    assert out["links"][0]["site"] == "KakaoPage" and out["links"][0]["type"] == "streaming"


def test_parse_feed_and_cover():
    names = ex.parse_feed([feed_item("1", None, "1"), feed_item("1", "The Weakest Hunter"), feed_item("2", "Chapter 2"),
                           feed_item("2.50", "Side story"), feed_item("x", "nope")])
    assert names == {"1": {"title": "The Weakest Hunter", "volume": "1"}, "2.5": {"title": "Side story", "volume": None}}
    assert ex.mangadex_cover(manga()) == f"{ex.MANGADEX_COVERS}/{MD_ID}/abc.jpg.512.jpg"
    assert ex.mangadex_cover({"id": "x", "relationships": []}) is None
    assert ex.number_key(12.0) == "12" and ex.number_key("12.50") == "12.5" and ex.number_key(None) is None


def test_anilist_score_rules():
    m = {"format": "MANGA", "countryOfOrigin": "KR", "title": {"english": "Solo Leveling"}, "startDate": {"year": 2018}}
    assert ex.anilist_score(m, ["Solo Leveling"], "Manhwa", "2018") == 1.0
    assert ex.anilist_score({**m, "format": "NOVEL"}, ["Solo Leveling"], "Manhwa", "2018") == 0
    assert ex.anilist_score({**m, "countryOfOrigin": "JP"}, ["Solo Leveling"], "Manhwa", "2018") < ex.AUTO_LINK
    assert ex.anilist_score(m, ["Solo Leveling"], "Manhwa", "2010") < ex.AUTO_LINK


def test_mangaupdates_tags_rating_publishers_related():
    rec = json.loads((FIX / "mangaupdates_series.json").read_text())
    rec["categories"] = [{"category": "Weak to Strong", "votes": 3}, {"category": "Dungeon/s", "votes": 9},
                         {"category": "Nobody", "votes": 0}]
    rec["bayesian_rating"], rec["rating_votes"] = 8.4712, 2328
    rec["publishers"] = [{"publisher_name": "Daum", "type": "Original"}]
    rec["related_series"] = [{"relation_type": "Sequel", "related_series_id": 47955563021,
                              "related_series_name": "Solo Leveling: Ragnarok", "related_series_url": "https://x"}]
    meta = MangaUpdates(http=object()).parse_series(rec)
    assert meta.tags == ["Dungeon/s", "Weak to Strong"]
    assert meta.rating == 8.47
    assert meta.publishers == [{"name": "Daum", "type": "Original"}]
    assert meta.related == [{"relation": "Sequel", "indexer_id": "47955563021", "title": "Solo Leveling: Ragnarok",
                             "url": "https://x"}]
    assert parse_tags([{"category": "A", "votes": 0}, {"category": "B", "votes": 0}]) == ["A", "B"]


# ------------------------------------------------------------------ finding the entries


def test_mangadex_link_back_to_mangaupdates_finds_both(lib, http):
    sid = add_series(lib)
    assert lib.extras.refresh(sid) is True
    e = extra(lib, sid)
    assert (e.mangadex_id, e.anilist_id, e.mal_id, e.error) == (MD_ID, "105398", "121496", None)
    assert e.poster_url.endswith("abc.jpg.512.jpg") and e.banner_url and e.characters and e.staff
    assert e.chapter_names == {"1": {"title": "The Weakest Hunter", "volume": "1"},
                               "3": {"title": "Double Dungeon", "volume": "1"}}
    assert not any("Page(" in (c[1].get("json") or {}).get("query", "") for c in http.calls)  # no title search
    # nothing due now
    n = len(http.calls)
    assert lib.extras.refresh(sid) is False and len(http.calls) == n
    # forced (Refresh in the UI) looks again
    assert lib.extras.refresh(sid, force=True) is True


def test_mangadex_entry_of_another_series_is_not_used(lib, http):
    http.md_search = [manga(mu="zzzzzzz", al="999")]
    http.search = [{"id": 105398, "format": "MANGA", "countryOfOrigin": "KR", "title": {"english": "Solo Leveling"},
                    "synonyms": [], "startDate": {"year": 2018}}]
    sid = add_series(lib)
    lib.extras.refresh(sid)
    e = extra(lib, sid)
    assert e.mangadex_id is None and e.chapter_names == {}
    assert e.anilist_id == "105398"  # found by a confident title search
    search = next(c for c in http.calls if "Page(" in (c[1].get("json") or {}).get("query", ""))
    assert search[1]["json"]["variables"] == {"q": "Solo Leveling", "adult": False}


def test_unsure_title_search_links_nothing(lib, http):
    http.md_search = []
    http.search = [{"id": 1, "format": "NOVEL", "countryOfOrigin": "KR", "title": {"english": "Solo Leveling"},
                    "synonyms": [], "startDate": {"year": 2018}},
                   {"id": 2, "format": "MANGA", "countryOfOrigin": "JP", "title": {"english": "Solo Leveling"},
                    "synonyms": [], "startDate": {"year": 2018}}]
    sid = add_series(lib)
    lib.extras.refresh(sid)
    e = extra(lib, sid)
    assert e.anilist_id is None and e.mangadex_id is None and e.characters == [] and e.error is None
    assert e.checked_at is not None


def test_ids_from_the_import_list_and_mangadex_indexer(lib, http):
    http.md_search = []
    sid = add_series(lib, indexer="mangadex", indexer_id=MD_ID)
    lib.extras.refresh(sid)
    assert extra(lib, sid).mangadex_id == MD_ID and extra(lib, sid).anilist_id == "105398"

    http.md_manga = {}
    http.media[7] = {**MEDIA["data"]["Media"], "id": 7, "idMal": None}
    other = add_series(lib, title="Other", indexer_id="1", chapters=())
    with lib.Session.begin() as session:
        lst = ImportList(name="AL", provider="anilist", settings={})
        lst.items.append(ImportListItem(external_id="7", title="Other", ids={"anilist": "7"}, series_id=other))
        session.add(lst)
    lib.extras.refresh(other)
    assert extra(lib, other).anilist_id == "7" and extra(lib, other).poster_url.startswith("https://s4.anilist.co/")


def test_failures_keep_what_was_found_and_retry_later(lib, http):
    sid = add_series(lib)
    lib.extras.refresh(sid)
    http.fail.add("anilist")
    lib.extras.refresh(sid, force=True)
    e = extra(lib, sid)
    assert e.anilist_id == "105398" and e.characters and e.error.startswith("AniList")
    assert lib.extras.due(sid) == (False, False)  # waits RETRY_HOURS


def test_switched_off_does_nothing(lib, http):
    lib.app_settings.extra_metadata = False
    sid = add_series(lib)
    assert lib.extras.refresh(sid) is False and http.calls == []


def test_user_picks_entries_and_find_again(lib, http):
    client = TestClient(create_app(lib, start_background=False, auth=False))
    sid = add_series(lib)
    http.media[42] = {**MEDIA["data"]["Media"], "id": 42, "idMal": None}
    r = client.put(f"/api/series/{sid}/extras", json={"anilist": "https://anilist.co/manga/42/whatever", "mangadex": ""})
    assert r.status_code == 200, r.text
    assert r.json()["extras"] | {"checked_at": None} == {
        "anilist_id": "42", "anilist_url": "https://anilist.co/manga/42", "mangadex_id": None, "mangadex_url": None,
        "mal_id": None, "manual": True, "checked_at": None, "error": None, "characters": 3, "tags": 6,
        "chapter_names": 0, "banner": True, "poster": True}
    assert not any(c[0].endswith("/manga") for c in http.calls)  # nothing searched
    # a manual pick survives a refresh and a new indexer link
    lib.extras.refresh(sid, force=True)
    assert extra(lib, sid).anilist_id == "42"
    assert client.put(f"/api/series/{sid}/extras", json={"anilist": "not a link"}).status_code == 400
    r = client.delete(f"/api/series/{sid}/extras")
    assert r.json()["extras"]["anilist_id"] == "105398" and r.json()["extras"]["manual"] is False


def test_new_indexer_link_forgets_automatic_extras(lib, http, demo_indexer):
    sid = add_series(lib, indexer="demoidx", indexer_id="9")
    lib.extras.refresh(sid)
    assert extra(lib, sid) is not None
    lib.link_indexer(sid, "1", "picked by hand", "demoidx")
    assert extra(lib, sid) is None or extra(lib, sid).checked_at is None


def test_refresh_series_runs_the_lookup(lib, http):
    client = TestClient(create_app(lib, start_background=False, auth=False))
    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"}).json()["id"]
    for _ in range(100):  # looked up in the background while adding
        if extra(lib, sid) is not None:
            break
        time.sleep(0.02)
    assert extra(lib, sid) is not None
    # the monitor's regular check looks up in line, and only when due
    n = len(http.calls)
    lib.refresh_series(sid)
    assert not any(c[0] == ex.ANILIST_API for c in http.calls[n:])


# ------------------------------------------------------------------ chapter names from the sites


def test_chapter_names_from_the_sites(library, demo_site):
    client = TestClient(create_app(library, start_background=False, auth=False))
    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"}).json()["id"]
    with library.Session() as session:
        assert all(c.title is None for c in session.get(Series, sid).chapters)  # "Ch 1" is no name


# ------------------------------------------------------------------ the content API (ManhuaReader)


@pytest.fixture
def reader(lib, http):
    client = TestClient(create_app(lib, start_background=False, auth=False))
    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"}).json()["id"]
    drain(lib)
    wait_idle(lib)
    with lib.Session.begin() as session:
        s = session.get(Series, sid)
        s.indexer, s.indexer_id, s.index_state, s.series_type, s.year = "mangaupdates", MU_ID, IndexState.LINKED, "Manhwa", "2018"
        s.related = [{"relation": "Sequel", "indexer_id": "5", "title": "Next", "url": "https://mu/5"}]
        s.rating = 8.5
        lib.extras.reset(sid)
    lib.extras.refresh(sid)
    return client, sid


def test_reader_series_has_everything(reader, lib):
    client, sid = reader
    d = client.get(f"/api/content/series/{sid}").json()
    assert d["poster"].startswith(f"/api/content/series/{sid}/art/poster?v=")
    assert d["banner"].startswith(f"/api/content/series/{sid}/art/banner?v=")
    assert d["score"] == 84 and d["rating"] == 8.5 and d["start_date"] == "2018-03-04" and d["metadata"] == "ready"
    assert d["characters"][0]["name"] == "Jin-U Seong" and d["characters"][0]["role"] == "Main"
    assert d["characters"][0]["image"].startswith(f"/api/content/series/{sid}/art/character-0?v=")
    assert d["staff"][0]["image"] is None and d["staff"][2]["image"]
    assert {t["name"] for t in d["tags"]} >= {"Twist ending", "Nudity"}
    assert next(t for t in d["tags"] if t["name"] == "Twist ending")["spoiler"] is True
    assert [r["relation"] for r in d["relations"]] == ["Adaptation", "Adaptation", "Sequel"]
    assert [x["site"] for x in d["links"]][:4] == ["AniList", "MyAnimeList", "MangaDex", "MangaUpdates"]
    ch = {c["number"]: c for c in d["chapter_list"]}
    assert ch[1]["title"] == "The Weakest Hunter" and ch[1]["volume"] == "1" and ch[1]["label"] == "Chapter 1"
    assert ch[2]["title"] is None
    # the library card and the chapter carry them too
    card = next(c for c in client.get("/api/content/series").json() if c["id"] == sid)
    assert card["poster"] == d["poster"] and card["chapter_list"][0]["title"] == "The Weakest Hunter"
    c1 = client.get(f"/api/content/chapters/{ch[1]['id']}").json()
    assert c1["title"] == "The Weakest Hunter" and c1["volume"] == "1"
    assert client.get(f"/api/content/chapters/{ch[2]['id']}").json()["prev"]["title"] == "The Weakest Hunter"
    assert client.get("/api/content/updates").json()[0]["poster"] == d["poster"]


def test_reader_art_is_fetched_once_and_cached(reader, lib, http):
    client, sid = reader
    d = client.get(f"/api/content/series/{sid}").json()
    r = client.get(d["characters"][0]["image"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "immutable" in r.headers["cache-control"]
    n = len(http.calls)
    assert client.get(d["characters"][0]["image"]).status_code == 200 and len(http.calls) == n
    assert list((lib.settings.data_dir / "artwork" / str(sid)).glob("character-0-*.png"))
    assert client.get(f"/api/content/series/{sid}/art/character-99").status_code == 404
    assert client.get(f"/api/content/series/{sid}/art/..%2F..%2Fetc").status_code == 404
    assert client.get(f"/api/content/series/{sid}/art/whatever").status_code == 404
    assert client.get(d["poster"]).status_code == 200


def test_reader_flags_18plus_tags_and_relations(reader, lib):
    """Nothing is hidden: ManhuaReader decides per account, from these flags."""
    client, sid = reader
    with lib.Session.begin() as session:
        e = session.get(SeriesExtra, sid)
        e.relations = [{**r, "adult": i == 0} for i, r in enumerate(e.relations)]
    lib.app_settings.show_adult = False
    d = client.get(f"/api/content/series/{sid}").json()
    assert next(t for t in d["tags"] if t["name"] == "Nudity")["adult"] is True
    assert [r["adult"] for r in d["relations"]] == [True, False, False]


def test_reader_falls_back_to_the_indexer(library):
    client = TestClient(create_app(library, start_background=False, auth=False))
    sid = client.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none"}).json()["id"]
    with library.Session.begin() as session:
        s = session.get(Series, sid)
        s.tags, s.authors, s.artists = ["Tower"], ["Writer"], ["Painter"]
        s.related = [{"relation": "Sequel", "indexer_id": "77", "title": "Two", "url": "https://x"}]
        s.indexer, s.indexer_id = "demoidx", "1"
        s.publishers = [{"name": "Daum", "type": "Original"}]
    other = client.post("/api/series", json={"source": "demo", "series_id": "tower2", "monitor": "none"})
    if other.status_code == 201:
        with library.Session.begin() as session:
            o = session.get(Series, other.json()["id"])
            o.indexer, o.indexer_id = "demoidx", "77"
    d = client.get(f"/api/content/series/{sid}").json()
    assert d["metadata"] == "off" and d["banner"] is None and d["poster"] is None and d["characters"] == []
    assert d["tags"] == [{"name": "Tower", "rank": None, "category": None, "spoiler": False, "description": None,
                          "adult": False}]
    assert [(p["name"], p["role"]) for p in d["staff"]] == [("Writer", "Story"), ("Painter", "Art")]
    assert d["relations"][0]["title"] == "Two" and d["publishers"] == [{"name": "Daum", "type": "Original"}]
    if other.status_code == 201:
        assert d["relations"][0]["series_id"] == other.json()["id"]


def test_reader_first_visit_starts_a_lookup(lib, http, monkeypatch):
    started = []
    monkeypatch.setattr(lib.extras, "refresh_async", lambda sid, force=False: started.append(sid))
    sid = add_series(lib)
    client = TestClient(create_app(lib, start_background=False, auth=False))
    assert client.get(f"/api/content/series/{sid}").json()["metadata"] == "pending"
    assert started == [sid]


def test_settings_switch(library):
    client = TestClient(create_app(library, start_background=False, auth=False))
    assert client.put("/api/settings", json={"extra_metadata": True}).status_code == 200
    assert library.app_settings.extra_metadata is True
    assert client.get("/api/settings").json()["extra_metadata"] is True
