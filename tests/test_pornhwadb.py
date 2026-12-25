"""PornhwaDB: its API as an 18+ metadata indexer (with the user's API key), and its reader site
as a download site. Against trimmed real answers and pages (captured 2026-12-09)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from manhuascraper import __version__, indexers, sources
from manhuascraper.db import IndexState, Series
from manhuascraper.indexers.base import IndexerSeries, IndexerSummary
from manhuascraper.indexers.pornhwadb import DETAIL_FIELDS, SEARCH_FIELDS, PornhwaDB
from manhuascraper.service import AppSettings, MonitorMode
from manhuascraper.sidecar import series_ids
from manhuascraper.sources.base import ChapterInfo, SeriesStatus, SourceError
from manhuascraper.sources.http import HttpError
from manhuascraper.sources.pornhwareader import PornhwaReader, merge_editions
from manhuascraper.web import create_app

FIX = Path(__file__).parent / "fixtures"
API = "https://pornhwadb.com/api/v1"
SITE = "https://pornhwareader.com"
KEY = "pwdb_" + "k" * 43


def text(name):
    return (FIX / name).read_text()


class Response:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status
        self.headers = {}

    @property
    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    def json(self):
        return json.loads(self._body) if isinstance(self._body, str) else self._body


def error(code, status, message="Nope"):
    return Response({"error": message, "code": code, "requestId": "r"}, status)


class Http:
    """Answers by url, or by (url, "a=1&b=2") with the query sorted by name: a body, Response or exception."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def _answer(self, url, params, headers):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        for key, body in self.routes.items():
            want_url, want = key if isinstance(key, tuple) else (key, None)
            query = "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
            if want_url == url and (want is None or want == query):
                if isinstance(body, Exception):
                    raise body
                return body if isinstance(body, Response) else Response(body)
        raise AssertionError(f"unexpected request {url} {params}")

    def request(self, method, url, params=None, headers=None, **kw):
        return self._answer(url, params, headers)

    def get(self, url, params=None, headers=None, **kw):
        return self._answer(url, params, headers)

    def close(self):
        pass


# ------------------------------------------------------------------ the API as an indexer

def db(routes, key=KEY):
    http = Http(routes)
    idx = PornhwaDB(http=http)
    idx.api_key = key
    return idx, http


def test_registered_as_an_adult_only_indexer_that_needs_a_key():
    cls = indexers.available()["pornhwadb"]
    assert cls is PornhwaDB and cls.needs_key and cls.adult_only and cls.key_url.startswith("https://pornhwadb.com/")
    assert "pornhwadb" in indexers.DEFAULT_FALLBACKS
    # the other indexers need none and list everything
    for key in ("mangaupdates", "mangadex"):
        other = indexers.available()[key]
        assert not other.needs_key and not other.adult_only
    idx = PornhwaDB(http=Http({}))
    assert not idx.usable
    idx.api_key = KEY
    assert idx.usable


def test_no_request_is_made_without_a_key():
    idx, http = db({}, key="")
    for call in (lambda: idx.search("secret class"), lambda: idx.get_series("191"), idx.check_key):
        with pytest.raises(SourceError, match="needs an API key"):
            call()
    assert http.calls == []


def test_search_sends_the_key_and_asks_for_few_fields():
    idx, http = db({f"{API}/pornhwa": text("pornhwadb_search.json")})
    hits = idx.search("  secret   class ")
    url, params, headers = http.calls[0]
    assert params == {"search": "secret class", "limit": 25, "fields": SEARCH_FIELDS}
    assert headers["X-API-Key"] == KEY
    assert len(http.calls) == 1  # both titles contain the words: no look-up of other titles
    first = hits[0]
    assert (first.indexer, first.indexer_id, first.title) == ("pornhwadb", "191", "Secret Class")
    assert first.url == "https://pornhwadb.com/pornhwa/191/secret-class"
    assert first.cover_url == "https://images.pornhwadb.com/covers/Secret_Class.webp"
    assert (first.year, first.type, first.latest_chapter, first.adult) == ("2019", "Manhwa", 330.0, True)
    assert first.description.startswith("Dae Ho, who became an orphan")
    assert [h.title for h in hits] == ["Secret Class", "Secret Classroom Sex"]
    assert idx.search("   ") == []


def test_a_hit_by_another_title_gets_its_other_titles_read():
    idx, http = db({f"{API}/pornhwa": text("pornhwadb_search_other_title.json"),
                    (f"{API}/pornhwa/1276", "fields=id,alternativeTitles"): text("pornhwadb_titles.json")})
    hits = idx.search("Dozen Years")
    assert [h.title for h in hits] == ["12 Years Apart"]
    assert "Dozen Years" in hits[0].alt_titles  # so the series can be matched by that name
    assert [c[0] for c in http.calls] == [f"{API}/pornhwa", f"{API}/pornhwa/1276"]


def test_other_titles_are_read_for_a_few_hits_only():
    rows = [{"id": i, "title": f"Unrelated {i}", "slug": f"u-{i}"} for i in range(1, 9)]
    routes = {f"{API}/pornhwa": {"data": rows}}
    routes.update({f"{API}/pornhwa/{i}": {"data": {"id": i, "alternativeTitles": [f"Wanted {i}"]}} for i in range(1, 9)})
    routes[f"{API}/pornhwa/2"] = error("NOT_FOUND", 404)  # one that fails is skipped
    idx, http = db(routes)
    hits = idx.search("wanted")
    assert len(http.calls) == 1 + 3
    assert [h.alt_titles for h in hits[:4]] == [["Wanted 1"], [], ["Wanted 3"], []]


def test_series_details():
    idx, http = db({(f"{API}/pornhwa/191", f"fields={DETAIL_FIELDS}"): text("pornhwadb_series.json")})
    m = idx.get_series("191")
    assert (m.indexer, m.indexer_id, m.title) == ("pornhwadb", "191", "Secret Class")
    assert m.url == "https://pornhwadb.com/pornhwa/191/secret-class"
    assert (m.authors, m.artists) == (["Kang-Cheol Wang"], ["Mina-Chan"])
    assert m.genres[:3] == ["Harem", "Incest", "Milf"]
    assert m.alt_titles == ["비밀수업", "Bimilsueop", "秘密の授業", "秘密教學"]
    assert (m.status, m.type, m.year, m.latest_chapter) == (SeriesStatus.COMPLETED, "Manhwa", "2019", 330.0)
    assert m.adult is True
    assert m.rating == 7.24  # 3.62 out of 5 there
    assert m.tags == [] and m.publishers == [] and m.related == []


def test_series_details_with_gaps():
    idx, _ = db({})
    m = idx.parse_series({"id": 7, "title": " Plain ", "slug": None, "status": "On Going", "authors": ["A", " "],
                          "artists": ["B"], "creators": [], "averageRating": 4.5, "totalRatings": 0,
                          "totalChapters": None, "releaseYear": None, "alternativeTitles": ["Plain", "Other"]})
    assert (m.title, m.url, m.status) == ("Plain", "https://pornhwadb.com/pornhwa/7", SeriesStatus.ONGOING)
    assert (m.authors, m.artists, m.alt_titles) == (["A"], ["B"], ["Other"])  # the older name lists
    assert m.rating is None and m.latest_chapter is None and m.year is None  # nobody rated it yet
    assert idx.parse_series({"id": 8, "status": "Hiatus"}).status == SeriesStatus.HIATUS
    with pytest.raises(SourceError, match="did not return a series"):
        idx.parse_series({})


@pytest.mark.parametrize("code,status,says", [
    ("INVALID_API_KEY", 401, "does not know this API key"),
    ("INVALID_KEY_FORMAT", 401, "starts with pwdb_"),
    ("REVOKED_API_KEY", 401, "was revoked"),
    ("ACCOUNT_SUSPENDED", 403, "suspended"),
    ("API_KEY_DISABLED", 403, "switched this API key off"),
    ("INSUFFICIENT_SCOPE", 403, "catalogue:read"),
    ("RATE_LIMITED", 429, "request limit"),
    ("NOT_FOUND", 404, "does not list this series"),
    ("INTERNAL_ERROR", 500, "Nope"),
])
def test_errors_say_what_to_do(code, status, says):
    idx, _ = db({f"{API}/pornhwa/191": error(code, status)})
    with pytest.raises(SourceError, match=says):
        idx.get_series("191")


def test_other_bad_answers():
    idx, _ = db({f"{API}/pornhwa/1": Response("<html>down</html>", 502), f"{API}/pornhwa/2": Response({"oops": 1})})
    with pytest.raises(SourceError, match="not JSON"):
        idx.get_series("1")
    with pytest.raises(SourceError, match="HTTP 200"):
        idx.get_series("2")
    with pytest.raises(SourceError, match="Not a PornhwaDB series id"):
        idx.get_series("../me")


def test_a_field_the_api_dropped_falls_back_to_the_full_answer():
    idx, http = db({(f"{API}/pornhwa/191", f"fields={DETAIL_FIELDS}"): error("VALIDATION_ERROR", 400),
                    (f"{API}/pornhwa/191", ""): text("pornhwadb_series.json")})
    assert idx.get_series("191").title == "Secret Class"
    assert [c[1] for c in http.calls] == [{"fields": DETAIL_FIELDS}, {}]


def test_check_key_makes_one_small_request():
    idx, http = db({f"{API}/pornhwa": {"data": [{"id": 1}]}})
    assert "accepted" in idx.check_key()
    assert http.calls[0][1] == {"limit": 1, "fields": "id"}
    bad, _ = db({f"{API}/pornhwa": error("INVALID_API_KEY", 401)})
    with pytest.raises(SourceError, match="does not know"):
        bad.check_key()


def test_links_to_the_site_give_the_id():
    idx, _ = db({})
    assert idx.id_from_url("https://pornhwadb.com/pornhwa/1276/12-years-apart") == "1276"
    assert idx.id_from_url("https://www.pornhwadb.com/pornhwa/191/secret-class?tab=chapters#x") == "191"
    assert idx.id_from_url("https://pornhwadb.com/pornhwa/secret-class") == "secret-class"  # an older link
    assert idx.id_from_url("https://pornhwadb.com/docs") is None
    assert idx.id_from_url("https://pornhwareader.com/series/16/secret-class") is None
    assert idx.id_from_url("https://example.com/pornhwa/1/x") is None


def test_it_says_who_it_is():
    class Session:
        headers = {}

    class WithSession(Http):
        session = Session()

    PornhwaDB(http=WithSession({}))
    assert Session.headers["User-Agent"] == f"ManhuaScraper/{__version__}"


# ------------------------------------------------------------------ the library and the key

class FakeDB(PornhwaDB):
    """PornhwaDB without the network: one 18+ series, found by name."""

    searches: list[str] = []
    keys: list[str] = []

    def search(self, query):
        FakeDB.searches.append(query)
        FakeDB.keys.append(self.api_key)
        return [IndexerSummary(self.key, "191", "The Tower: Return?", type="Manhwa", adult=True,
                               url="https://pornhwadb.com/pornhwa/191/the-tower")]

    def get_series(self, indexer_id):
        return IndexerSeries(self.key, "191", "The Tower: Return?", "https://pornhwadb.com/pornhwa/191/the-tower",
                             description="From PornhwaDB", genres=["Harem"], status=SeriesStatus.ONGOING,
                             type="Manhwa", latest_chapter=3.0, adult=True)

    def check_key(self):
        if self.api_key != KEY:
            raise SourceError("PornhwaDB does not know this API key. Check it in Settings.")
        return "PornhwaDB accepted the key."


@pytest.fixture
def fake_db(library, monkeypatch):
    FakeDB.searches, FakeDB.keys = [], []
    monkeypatch.delenv("MANHUASCRAPER_PORNHWADB_API_KEY", raising=False)
    monkeypatch.setitem(indexers._registry, "pornhwadb", FakeDB)
    return FakeDB


def series(lib, sid) -> Series:
    with lib.Session() as s:
        return s.get(Series, sid)


def test_without_a_key_the_indexer_is_left_out(library, fake_db, demo_indexer):
    library.app_settings.fallback_indexers = ["pornhwadb"]
    assert library.indexer_keys() == ["demoidx"]
    library.set_indexer_api_key("pornhwadb", f"  {KEY} ")
    assert library.app_settings.indexer_api_keys == {"pornhwadb": KEY}
    assert library.indexer_keys() == ["demoidx", "pornhwadb"]
    assert library.indexer_for("pornhwadb").api_key == KEY
    assert AppSettings.load(library.app_settings_path).indexer_api_keys == {"pornhwadb": KEY}  # kept over restarts
    library.set_indexer_api_key("pornhwadb", "")
    assert library.indexer_keys() == ["demoidx"] and library.indexer_for("pornhwadb").api_key == ""
    with pytest.raises(KeyError):
        library.set_indexer_api_key("nope", "x")


def test_the_first_key_turns_the_indexer_on(library, fake_db):
    assert library.app_settings.fallback_indexers == []
    library.set_indexer_api_key("pornhwadb", KEY)
    assert library.app_settings.fallback_indexers == ["pornhwadb"]
    library.app_settings.fallback_indexers = []  # switched off by the user
    library.set_indexer_api_key("pornhwadb", "pwdb_" + "n" * 43)  # a replacement key leaves that alone
    assert library.app_settings.fallback_indexers == []
    library.set_indexer_api_key("pornhwadb", "")
    library.set_indexer_api_key("pornhwadb", KEY, enable=False)
    assert library.app_settings.fallback_indexers == []


def test_the_key_can_come_from_the_environment(library, fake_db, monkeypatch):
    library.app_settings.fallback_indexers = ["pornhwadb"]
    monkeypatch.setenv("MANHUASCRAPER_PORNHWADB_API_KEY", " from-env ")
    assert library.indexer_api_key("pornhwadb") == "from-env"
    assert library.indexer_keys() == ["demoidx", "pornhwadb"]
    library.set_indexer_api_key("pornhwadb", KEY)  # the one in Settings wins
    assert library.indexer_api_key("pornhwadb") == KEY


def test_adult_only_indexers_come_first_for_18_plus_series_and_never_for_others(library, fake_db):
    class General(FakeDB):
        key, name, needs_key, adult_only = "general", "General", False, False

    indexers._registry["general"] = General
    try:
        library.app_settings.fallback_indexers = ["general", "pornhwadb"]
        library.set_indexer_api_key("pornhwadb", KEY)
        assert library.indexer_keys() == ["demoidx", "general", "pornhwadb"]
        assert library.indexer_keys(adult=True) == ["demoidx", "pornhwadb", "general"]
        assert library.indexer_keys(adult=False) == ["demoidx", "general"]
    finally:
        indexers._registry.pop("general", None)


def test_an_18_plus_series_missing_from_the_main_indexer_links_to_pornhwadb(library, fake_db, demo_site, demo_indexer,
                                                                           monkeypatch):
    library.set_indexer_api_key("pornhwadb", KEY)
    demo_indexer.state.results = []
    plain = demo_site.get_series

    def marked_adult(self, series_id):  # the download site says the series is 18+
        details = plain(self, series_id)
        details.adult = True
        return details

    monkeypatch.setattr(demo_site, "get_series", marked_adult)
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    s = series(library, sid)
    assert s.index_state == IndexState.LINKED
    assert (s.indexer, s.indexer_id, s.description) == ("pornhwadb", "191", "From PornhwaDB")
    assert (s.adult, s.series_type, s.latest_chapter) == (True, "Manhwa", 3.0)
    assert s.url == "https://pornhwadb.com/pornhwa/191/the-tower"  # the credit link on the series page
    assert fake_db.keys == [KEY]
    assert series_ids(s, None)["pornhwadb"] == 191


def test_a_series_that_is_not_18_plus_is_never_looked_up_there(library, fake_db, demo_indexer):
    library.set_indexer_api_key("pornhwadb", KEY)
    demo_indexer.state.results = []
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    s = series(library, sid)
    assert s.index_state == IndexState.REVIEW and not s.adult
    assert fake_db.searches == []
    assert "pornhwadb" not in series_ids(s, None)  # other series' manhua.json keeps its shape


# ------------------------------------------------------------------ the web API

@pytest.fixture
def client(library, fake_db):
    return TestClient(create_app(library, start_background=False, auth=False))


def optional(client, key="pornhwadb"):
    return next((o for o in client.get("/api/indexer").json()["optional"] if o["key"] == key), None)


def test_settings_never_show_the_key(client, library):
    assert optional(client) == {"key": "pornhwadb", "name": "PornhwaDB", "url": "https://pornhwadb.com",
                                "enabled": False, "adult_only": True, "needs_key": True,
                                "key_url": PornhwaDB.key_url, "key_set": False, "key_hint": None}
    saved = client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": KEY}})
    assert saved.status_code == 200
    assert KEY not in saved.text and "indexer_api_keys" not in saved.json()
    assert KEY not in client.get("/api/settings").text and KEY not in client.get("/api/indexer").text
    now = optional(client)
    assert now["key_set"] and now["enabled"] and now["key_hint"] == "…kkkk"
    assert [x["key"] for x in client.get("/api/indexer").json()["all"]] == ["demoidx", "pornhwadb"]
    # an empty value forgets it; the switch stays where it is
    client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": ""}})
    assert optional(client)["key_set"] is False and optional(client)["enabled"] is True
    assert [x["key"] for x in client.get("/api/indexer").json()["all"]] == ["demoidx"]


def test_saving_the_page_keeps_the_switch_as_sent(client, library):
    # the page sends the switches and a first key together: the switch decides
    client.put("/api/settings", json={"fallback_indexers": [], "indexer_api_keys": {"pornhwadb": KEY}})
    assert optional(client)["key_set"] and not optional(client)["enabled"]
    client.put("/api/settings", json={"fallback_indexers": ["pornhwadb"]})
    assert optional(client)["enabled"]
    # other settings saved later do not touch the key
    client.put("/api/settings", json={"max_retries": 4})
    assert library.indexer_api_key("pornhwadb") == KEY


def test_keys_are_only_taken_for_indexers_that_use_one(client):
    assert client.put("/api/settings", json={"indexer_api_keys": {"demoidx": "x"}}).status_code == 400
    assert client.put("/api/settings", json={"indexer_api_keys": {"nope": "x"}}).status_code == 400
    assert client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": "two words"}}).status_code == 400


def test_the_test_button(client):
    post = lambda body: client.post("/api/settings/indexer-key/test", json=body)  # noqa: E731
    assert post({"indexer": "pornhwadb"}).status_code == 400  # nothing typed, nothing saved
    assert post({"indexer": "demoidx", "key": "x"}).status_code == 400
    assert post({"indexer": "nope", "key": "x"}).status_code == 400
    assert post({"indexer": "pornhwadb", "key": KEY}).json() == {"ok": True, "message": "PornhwaDB accepted the key."}
    bad = post({"indexer": "pornhwadb", "key": "pwdb_wrong"}).json()
    assert bad["ok"] is False and "does not know" in bad["message"]
    client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": KEY}})
    assert post({"indexer": "pornhwadb"}).json()["ok"] is True  # the saved one


def test_hidden_with_everything_else_18_plus(client, library):
    client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": KEY}})
    client.put("/api/settings", json={"show_adult": False})
    info = client.get("/api/indexer").json()
    assert optional(client) is None and [x["key"] for x in info["all"]] == ["demoidx"]
    assert client.get("/api/indexer/search", params={"q": "tower", "indexer": "pornhwadb"}).json() == []
    # the Settings page did not show it: saving the page keeps it on
    client.put("/api/settings", json={"fallback_indexers": []})
    assert library.app_settings.fallback_indexers == ["pornhwadb"]
    assert library.indexer_keys() == ["demoidx", "pornhwadb"]  # still used for matching
    client.put("/api/settings", json={"show_adult": True})
    assert optional(client)["enabled"]
    hits = client.get("/api/indexer/search", params={"q": "tower", "indexer": "pornhwadb"}).json()
    assert hits[0]["indexer"] == "pornhwadb" and hits[0]["adult"] is True


def test_a_pasted_link_keeps_its_18_plus_mark(client, library):
    client.put("/api/settings", json={"indexer_api_keys": {"pornhwadb": KEY}})
    link = "https://pornhwadb.com/pornhwa/191/the-tower"
    assert client.get("/api/indexer/search", params={"q": link}).json()[0]["adult"] is True
    client.put("/api/settings", json={"show_adult": False})
    assert client.get("/api/indexer/search", params={"q": link}).json() == []


# ------------------------------------------------------------------ the reader as a download site

def reader(routes):
    http = Http(routes)
    return PornhwaReader(http=http), http


def test_registered_as_an_adult_site_with_a_plain_client():
    cls = sources.available()["pornhwareader"]
    assert cls is PornhwaReader and cls.adult and cls.name == "PornhwaDB Reader"
    # the site turns away clients that pose as a browser: it gets a plain one that says who it is
    assert cls.impersonate is None and cls.user_agent == f"ManhuaScraper/{__version__}"
    assert sources.available()["hentara"].impersonate == "chrome" and sources.available()["hentara"].user_agent is None
    src = cls()
    try:
        assert src.http.impersonate is None and src.http.session.headers["User-Agent"] == cls.user_agent
        assert src.image_http.impersonate is None and src.image_http.session.headers["User-Agent"] == cls.user_agent
    finally:
        src.close()


def test_reader_search():
    src, http = reader({f"{SITE}/browse": text("pornhwareader_search.html")})
    hits = src.search(" years apart ")
    assert http.calls[0][1] == {"q": "years apart"}
    assert [(h.source, h.series_id, h.title) for h in hits] == [("pornhwareader", "777", "12 Years Apart"),
                                                                ("pornhwareader", "2080", "Five Years Apart")]
    assert hits[0].url == f"{SITE}/series/777/12-years-apart"
    assert hits[0].cover_url.startswith("https://media.pornhwareader.com/covers/")
    src.search("", page=3)  # popular series, page 3
    assert http.calls[1][1] == {"page": 3}
    assert src.parse_search("<html><body><p>No series match.</p></body></html>") == []


def test_reader_series():
    src, http = reader({f"{SITE}/series/777": text("pornhwareader_series.html")})
    d = src.get_series("777")
    assert len(http.calls) == 1  # one edition, one page of chapters
    assert (d.source, d.series_id, d.title) == ("pornhwareader", "777", "12 Years Apart")
    assert d.url == f"{SITE}/series/777/12-years-apart"
    assert (d.authors, d.artists) == (["Kang Woo Bong"], ["Yuja"])
    assert d.genres == ["Drama", "Romance", "School Life", "Mature"]
    assert d.alt_titles == ["띠동갑 (강우봉)", "11", "Dozen Years", "小一輪的純愛女孩"]
    assert d.status == SeriesStatus.COMPLETED and d.adult is True
    assert d.description.startswith("WOOHEE is a freshman girl")
    assert d.cover_url.startswith("https://media.pornhwareader.com/covers/")
    assert [(c.chapter_id, c.number) for c in d.chapters] == [("chapter-1", 1.0), ("chapter-2", 2.0),
                                                             ("chapter-39", 39.0), ("chapter-40", 40.0)]
    first = d.chapters[0]
    assert first.published_at == datetime(2021, 9, 16, tzinfo=timezone.utc)
    assert first.url == f"{SITE}/series/777/12-years-apart/chapter-1"
    assert first.title is None  # "Chapter 1" is not a name


def test_reader_reads_every_list_page_and_prefers_the_uncensored_edition():
    page = f"{SITE}/series/16/secret-class"
    src, http = reader({
        f"{SITE}/series/16": text("pornhwareader_editions.html"),
        (page, "edition=standard&page=2"): text("pornhwareader_editions_p2.html"),
        (page, "edition=uncensored"): text("pornhwareader_editions_uncensored.html"),
    })
    d = src.get_series("16")
    assert [c[1] for c in http.calls] == [{}, {"edition": "standard", "page": 2}, {"edition": "uncensored"}]
    assert [(c.number, c.chapter_id) for c in d.chapters] == [
        (170.0, "chapter-170-uncensored"), (171.0, "chapter-171-uncensored"), (172.0, "chapter-172"),
        (324.0, "chapter-324"), (324.5, "chapter-324.5"), (325.0, "chapter-325")]
    unc = d.chapters[1]
    assert unc.url == f"{page}/chapter-171-uncensored" and unc.title is None  # the "Uncensored" badge is no name
    # dated when the chapter first came out, not when its uncensored edition was added three years later
    assert unc.published_at == datetime(2023, 4, 30, tzinfo=timezone.utc)


def test_merge_editions():
    def ch(ref, number, day=None):
        return ChapterInfo("pornhwareader", "1", ref, number,
                           published_at=datetime(2026, 1, day, tzinfo=timezone.utc) if day else None)

    merged = merge_editions({"standard": [ch("chapter-2", 2.0, 5), ch("chapter-1", 1.0)],
                             "uncensored": [ch("chapter-1-uncensored", 1.0, 9)],
                             "other": [ch("chapter-2-other", 2.0, 3), ch("chapter-3-other", 3.0)]})
    assert [(c.chapter_id, c.published_at and c.published_at.day) for c in merged] == [
        ("chapter-1-uncensored", 9), ("chapter-2", 3), ("chapter-3-other", None)]
    assert merge_editions({}) == []


def test_reader_pages_come_from_the_page_data():
    url = f"{SITE}/series/777/12-years-apart/chapter-1"
    src, http = reader({url: text("pornhwareader_chapter.html")})
    chapter = ChapterInfo("pornhwareader", "777", "chapter-1", 1.0, url=url)
    pages = src.get_pages(chapter)
    assert len(pages) == 11  # the page itself shows three; the rest load as you scroll
    assert [p.index for p in pages] == list(range(11))
    assert pages[0].url.startswith("https://media.pornhwareader.com/pages/") and "/1-" in pages[0].url
    assert "lead" not in pages[0].url  # the cropped first screen is not a page
    assert "/11-" in pages[-1].url and pages[0].headers == {"Referer": f"{SITE}/"}


def test_reader_pages_without_the_stored_link_and_credit_pages():
    data = json.dumps({"chapter": {"pages": [
        {"ordinal": 2, "url": "https://media.pornhwareader.com/pages/x/2-b.webp", "kind": "page"},
        {"ordinal": 3, "url": "https://media.pornhwareader.com/pages/x/3-c.webp", "kind": "credit"},
        {"ordinal": 1, "url": "https://media.pornhwareader.com/pages/x/1-a.webp", "kind": "page"},
        {"ordinal": 4, "url": None, "kind": "page"}]}}, separators=(",", ":"))
    html = f"<html><body><script>self.__next_f.push([1,{json.dumps(data)}])</script></body></html>"
    src, http = reader({f"{SITE}/series/16/-/chapter-5-uncensored": html})
    # a link of another chapter is not used
    chapter = ChapterInfo("pornhwareader", "16", "chapter-5-uncensored", 5.0, url=f"{SITE}/series/16/x/chapter-4")
    assert [p.url[-8:] for p in src.get_pages(chapter)] == ["1-a.webp", "2-b.webp"]  # in order, no credits page


def test_reader_pages_fall_back_to_the_images_in_the_page():
    html = ('<div class="page-box" data-ordinal="1"><img class="page-lead" src="https://m.example/1-lead.webp"></div>'
            '<div class="page-box" data-ordinal="2"><img src="https://m.example/2.webp"></div>'
            '<div class="avatar"><img src="https://m.example/face.png"></div>')
    assert [p.url for p in PornhwaReader.parse_pages(html)] == ["https://m.example/2.webp"]
    assert PornhwaReader.parse_pages('<script>self.__next_f.push([1,"\\"pages\\":[broken"])</script>') == []


def test_reader_errors():
    src, http = reader({f"{SITE}/series/404": HttpError(404, "u"), f"{SITE}/series/500": HttpError(500, "u"),
                        f"{SITE}/series/5": "<html><body><main></main></body></html>",
                        f"{SITE}/series/777/-/chapter-9": HttpError(404, "u"),
                        f"{SITE}/series/777/-/chapter-8": "<html></html>",
                        f"{SITE}/series/777/-/chapter-7": HttpError(503, "u")})
    with pytest.raises(SourceError, match="Series not found"):
        src.get_series("404")
    with pytest.raises(HttpError):
        src.get_series("500")
    with pytest.raises(SourceError, match="Series not found"):
        src.get_series("5")
    with pytest.raises(SourceError, match="Not a PornhwaDB Reader series id"):
        src.get_series("secret-class")
    ch = lambda ref, sid="777": ChapterInfo("pornhwareader", sid, ref, 9.0)  # noqa: E731
    with pytest.raises(SourceError, match="is gone"):
        src.get_pages(ch("chapter-9"))
    with pytest.raises(SourceError, match="No pages found"):
        src.get_pages(ch("chapter-8"))
    with pytest.raises(HttpError):
        src.get_pages(ch("chapter-7"))
    with pytest.raises(SourceError, match="Not a PornhwaDB Reader chapter"):
        src.get_pages(ch("../../browse"))
    with pytest.raises(SourceError, match="Not a PornhwaDB Reader chapter"):
        src.get_pages(ch("chapter-1", sid="x/y"))


def test_reader_links():
    src, _ = reader({})
    assert src.series_id_from_url(f"{SITE}/series/16/secret-class") == "16"
    assert src.series_id_from_url("https://www.pornhwareader.com/series/16") == "16"
    assert src.series_id_from_url(f"{SITE}/series/16/secret-class/chapter-12?x=1#scene-3") == "16"
    assert src.series_id_from_url(f"{SITE}/browse?q=secret") is None
    assert src.series_id_from_url("https://pornhwadb.com/pornhwa/191/secret-class") is None
    assert src.chapter_from_url(f"{SITE}/series/16/secret-class/chapter-324.5") == ("16", 324.5)
    assert src.chapter_from_url(f"{SITE}/series/16/secret-class/chapter-171-uncensored#scene-1") == ("16", 171.0)
    assert src.chapter_from_url(f"{SITE}/series/16/secret-class") is None
    assert src.chapter_from_url("https://example.com/series/16/x/chapter-1") is None
    found = sources.find_for_url(f"{SITE}/series/777/12-years-apart")
    assert found[0].key == "pornhwareader" and found[1] == "777"
    found[0].close()


def test_homepage_feed_uses_populated_shelf_after_loading_placeholder():
    src, http = reader({SITE + "/": """<section class="latest"></section>
        <section class="latest"><article><h3><a href="/series/1/example">Example</a></h3>
        <ul><li><a href="/series/1/example/chapter-4">4</a>
        <time datetime="2026-12-25T13:53:53.958Z"></time></li></ul></article></section>"""})
    updates = src.latest(datetime(2026, 12, 24, tzinfo=timezone.utc))
    assert [(u.series_id, u.numbers) for u in updates] == [("1", [4.0])]
    assert len(http.calls) == 1


def test_missing_homepage_shelf_does_not_advance_feed():
    src, _ = reader({SITE + "/": "<html>unavailable</html>"})
    with pytest.raises(SourceError, match="no dated"):
        src.latest(datetime.now(timezone.utc))
