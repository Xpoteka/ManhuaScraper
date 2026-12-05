"""Import list providers, against answers saved from the real sites (tests/fixtures/lists)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import FakeResponse

from manhuascraper import lists
from manhuascraper.lists.anilist import AniList
from manhuascraper.lists.kitsu import Kitsu
from manhuascraper.lists.mangadex import MangaDexList, list_id_from, mangaupdates_id
from manhuascraper.lists.mangaupdates import MangaUpdatesList
from manhuascraper.lists.myanimelist import MyAnimeList
from manhuascraper.sources.http import HttpError

FIX = Path(__file__).parent / "fixtures" / "lists"


def load(name):
    return json.loads((FIX / name).read_text())


class Http:
    """Answers requests from a list of (url part, response) rules, in order; records every call."""

    def __init__(self, rules):
        self.rules = list(rules)
        self.calls = []
        self.session = type("S", (), {"headers": {}})()

    def request(self, method, url, check=True, **kw):
        self.calls.append((method, url, kw))
        for part, resp in self.rules:
            if part in url:
                if isinstance(resp, Exception):
                    raise resp
                if callable(resp):
                    resp = resp(kw)
                if check and resp.status_code >= 400:
                    raise HttpError(resp.status_code, url)
                return resp
        raise AssertionError(f"unexpected request {url}")

    def close(self):
        pass


def ok(data, status=200):
    return FakeResponse(b"{}", status, data)


def test_registry_order_and_fields():
    av = lists.available()
    assert list(av)[:5] == ["anilist", "myanimelist", "mangaupdates", "kitsu", "mangadex"]
    for cls in av.values():
        assert cls.fields and cls.name and cls.description
        assert not any("password" in f.name.lower() for f in cls.fields)
    with pytest.raises(KeyError):
        lists.get("nope")


# ------------------------------------------------------------------ AniList


def test_anilist_parses_list():
    http = Http([("graphql.anilist.co", ok(load("anilist.json")))])
    p = AniList(http)
    entries = p.fetch(p.check_settings({"username": "https://anilist.co/user/kenny/mangalist"}))
    assert http.calls[0][2]["json"]["variables"] == {"user": "kenny"}
    assert len(entries) == 10
    demon = next(e for e in entries if e.external_id == "87216")
    assert demon.title == "Demon Slayer: Kimetsu no Yaiba"
    assert "Kimetsu no Yaiba" in demon.alt_titles and demon.title not in demon.alt_titles
    assert demon.status == "completed" and demon.kind == "Manga"
    assert demon.ids == {"anilist": "87216", "myanimelist": "96792"}
    assert {e.status for e in entries} == {"completed", "reading", "planning"}


def test_anilist_errors():
    for msg, want in [("User not found", "no user called"), ("Private User", "private"), ("Boom", "AniList: Boom")]:
        http = Http([("anilist", ok({"errors": [{"message": msg, "status": 404}], "data": None}, 404))])
        with pytest.raises(lists.ListError, match=want):
            AniList(http).fetch({"username": "x"})
    with pytest.raises(lists.ListError):
        AniList(Http([])).fetch({"username": ""})


def test_anilist_kinds():
    coll = {"lists": [{"entries": [
        {"status": "REPEATING", "media": {"id": 1, "format": "NOVEL", "countryOfOrigin": "JP", "title": {"romaji": "N"}}},
        {"status": "PAUSED", "media": {"id": 2, "format": "MANGA", "countryOfOrigin": "KR", "title": {"romaji": "K"}}},
        {"status": "DROPPED", "media": {"id": 3, "format": "MANGA", "countryOfOrigin": "CN", "title": {"native": "中"}}},
        {"status": "CURRENT", "media": {"id": 3, "format": "MANGA", "countryOfOrigin": "CN", "title": {}}},  # custom list copy
    ]}]}
    e = AniList.parse(coll)
    assert [(x.kind, x.status) for x in e] == [("Novel", "reading"), ("Manhwa", "paused"), ("Manhua", "dropped")]
    assert e[0].is_novel and e[2].title == "中"


# ------------------------------------------------------------------ MyAnimeList


def test_myanimelist_public_list():
    rows = load("myanimelist_load.json")
    http = Http([("load.json", ok(rows))])
    p = MyAnimeList(http)
    s = p.check_settings({"username": "https://myanimelist.net/mangalist/Xinil?status=1"})
    assert s == {"username": "Xinil"}
    entries = p.fetch(s)
    assert len(entries) == len(rows)
    assert http.calls[0][2]["params"] == {"status": "7", "offset": "0"}
    e = entries[0]
    assert e.title == "All Rounder Meguru" and e.status == "reading" and e.kind == "Manga"
    assert e.url == "https://myanimelist.net/manga/14090/All_Rounder_Meguru" and e.ids == {"myanimelist": "14090"}
    assert {x.kind for x in entries} >= {"Manhwa", "Manhua"}


def test_myanimelist_pages_and_errors():
    page = [{"manga_id": i, "manga_title": f"T{i}", "status": 6} for i in range(1, 301)]
    pages = iter([page, page[:5]])
    http = Http([("load.json", lambda kw: ok(next(pages)))])
    entries = MyAnimeList(http).fetch({"username": "u"})
    assert len(entries) == 305 and entries[0].status == "planning"
    assert http.calls[1][2]["params"]["offset"] == "300"
    with pytest.raises(lists.ListError, match="no public manga list"):
        MyAnimeList(Http([("load.json", ok({"errors": []}, 400))])).fetch({"username": "u"})
    with pytest.raises(lists.ListError, match="HTTP 503"):
        MyAnimeList(Http([("load.json", ok(None, 503))])).fetch({"username": "u"})
    with pytest.raises(lists.ListError, match="did not return a list"):
        MyAnimeList(Http([("load.json", ok({"x": 1}))])).fetch({"username": "u"})


def test_myanimelist_official_api():
    first = {"data": [{"node": {"id": 2, "title": "Berserk", "media_type": "manga",
                                "alternative_titles": {"en": "Berserk", "synonyms": ["Berserk: The Prototype"], "ja": "ベルセルク"},
                                "main_picture": {"large": "https://cdn/x.jpg"}},
                       "list_status": {"status": "on_hold"}}],
             "paging": {"next": "https://api.myanimelist.net/v2/users/u/mangalist?offset=1"}}
    second = {"data": [{"node": {"id": 3, "title": "Solo", "media_type": "manhwa"}, "list_status": {"status": "plan_to_read"}}],
              "paging": {}}
    answers = iter([first, second])
    http = Http([("api.myanimelist.net", lambda kw: ok(next(answers)))])
    entries = MyAnimeList(http).fetch({"username": "u", "client_id": "abc"})
    assert http.calls[0][2]["headers"]["X-MAL-CLIENT-ID"] == "abc"
    assert http.calls[1][2].get("params") is None  # the "next" link carries them
    assert [(e.title, e.status, e.kind) for e in entries] == [("Berserk", "paused", "Manga"), ("Solo", "planning", "Manhwa")]
    assert entries[0].alt_titles == ["Berserk: The Prototype", "ベルセルク"]


# ------------------------------------------------------------------ MangaUpdates


def test_mangaupdates_lists():
    page = load("mangaupdates_list.json")
    http = Http([
        ("/members/search", ok({"results": [{"record": {"user_id": 1, "username": "lambchop"}},
                                            {"record": {"user_id": 4395, "username": "LambChopSil"}}]})),
        ("/lists/public/4395/search/0", ok(page)),
        ("/lists/public/4395/search/1", ok({**page, "results": page["results"][:1] + [
            {"series_id": 5, "series_title": "Wished", "series_url": "u"}], "total_hits": 2})),
        ("/lists/public/4395", ok([{"list_id": 0, "type": "read", "title": "Reading List"},
                                   {"list_id": 1, "type": "wish", "title": "Wish List"}])),
    ])
    entries = MangaUpdatesList(http).fetch({"username": "lambchopsil"})
    assert [e.status for e in entries] == ["reading"] * 3 + ["planning"]
    assert entries[0].ids == {"mangaupdates": "72212253419"} and entries[0].title == "Adamasu no Majotachi"


def test_mangaupdates_user_links_and_errors():
    p = MangaUpdatesList(Http([("/members/search", ok({"results": []}))]))
    assert p.user_id("https://www.mangaupdates.com/member/e8h0c7a/manager") == 30987251398
    assert p.user_id("https://www.mangaupdates.com/members.html?id=4395") == 4395
    with pytest.raises(lists.ListError, match="no member"):
        p.user_id("ghost")
    http = Http([("/lists/public/7", ok([]))])
    with pytest.raises(lists.ListError, match="no public lists"):
        MangaUpdatesList(http).fetch({"username": "https://www.mangaupdates.com/member/7/x"})


# ------------------------------------------------------------------ Kitsu


def test_kitsu_library():
    http = Http([
        ("/users", lambda kw: ok({"data": [{"id": "9", "attributes": {"slug": "holo", "name": "Holo"}}]}
                                 if "filter[slug]" in kw["params"] else {"data": []})),
        ("/library-entries", ok(load("kitsu_library.json"))),
    ])
    entries = Kitsu(http).fetch({"username": "Holo"})
    assert http.calls[1][2]["params"]["filter[userId]"] == "9"
    e = entries[0]
    assert (e.title, e.kind, e.status) == ("Something About Us", "Manhwa", "reading")
    assert e.url == "https://kitsu.app/manga/something-about-us" and "Woori" in e.alt_titles


def test_kitsu_users():
    k = Kitsu(Http([("/users", lambda kw: ok({"data": [{"id": "5", "attributes": {"name": "Bob"}}]}
                                             if "filter[name]" in kw["params"] else {"data": []}))]))
    assert k.user_id("https://kitsu.app/users/123/library") == "123"
    assert k.user_id("bob") == "5"
    with pytest.raises(lists.ListError, match="no user"):
        Kitsu(Http([("/users", ok({"data": []}))])).user_id("nobody")


# ------------------------------------------------------------------ MangaDex


def test_mangadex_list():
    ids = ["bc64c880-f28d-4f8b-99fd-05e73cd3189f", "6dcc9663-0834-4f5d-94e5-09626fa7aca9"]
    lst = {"result": "ok", "data": {"id": "33f7da74-85d0-4ade-9c54-fd2a2210b48a", "relationships":
                                    [{"type": "user", "id": "u"}, *[{"type": "manga", "id": i} for i in ids]]}}
    http = Http([("/list/", ok(lst)), ("/manga", ok(load("mangadex_manga.json")))])
    p = MangaDexList(http)
    assert http.session.headers["User-Agent"].startswith("ManhuaScraper/")
    s = p.check_settings({"list": "https://mangadex.org/list/33F7DA74-85d0-4ade-9c54-fd2a2210b48a/my-list"})
    assert s == {"list": "33f7da74-85d0-4ade-9c54-fd2a2210b48a"}
    entries = p.fetch(s)
    params = http.calls[1][2]["params"]
    assert ("ids[]", ids[0]) in params and ("includes[]", "cover_art") in params
    e = next(x for x in entries if x.external_id == ids[0])
    assert e.ids["mangadex"] == ids[0] and e.ids["mangaupdates"] == "18899656284"
    assert e.status is None and e.cover_url.startswith("https://uploads.mangadex.org/covers/")
    with pytest.raises(ValueError, match="not a MangaDex list"):
        p.check_settings({"list": "https://mangadex.org/title/abc"})


def test_mangadex_helpers():
    assert mangaupdates_id("6z1uqw7") == str(int("6z1uqw7", 36))
    assert mangaupdates_id("153522") is None  # old numbering
    assert mangaupdates_id(None) is None
    assert list_id_from("nothing") is None


def test_errors_are_readable():
    for status, want in [(404, "does not know"), (403, "private"), (500, "could not be reached")]:
        http = Http([("/list/", HttpError(status, "https://api.mangadex.org/list/x"))])
        with pytest.raises(lists.ListError, match=want):
            MangaDexList(http).fetch({"list": "33f7da74-85d0-4ade-9c54-fd2a2210b48a"})
    with pytest.raises(lists.ListError, match="not JSON"):
        bad = FakeResponse(b"<html>", 200, None)
        bad.json = lambda: (_ for _ in ()).throw(ValueError("x"))
        Kitsu(Http([("/users", bad)])).user_id("x")
