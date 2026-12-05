"""WEBTOON source, against trimmed real pages and API answers (captured 2026-12-05)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from manhuascraper.sources import available
from manhuascraper.sources.base import SeriesStatus, SourceError
from manhuascraper.sources.http import HttpError
from manhuascraper.sources.webtoons import Webtoons, assign_numbers, episode_number

FIX = Path(__file__).parent / "fixtures"


def text(name):
    return (FIX / name).read_text()


class FakeResponse:
    def __init__(self, body, url=""):
        self._body = body
        self.url = url
        self.status_code = 200

    @property
    def text(self):
        return self._body if isinstance(self._body, str) else json.dumps(self._body)

    def json(self):
        return json.loads(self._body) if isinstance(self._body, str) else self._body


class FakeHttp:
    """Answers from a {url-prefix: body | exception} map; records calls and cookies."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.cookies = {}

    def get(self, url, params=None, **kw):
        full = url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
        self.calls.append(full)
        for key in sorted(self.routes, key=len, reverse=True):
            if full.startswith(key):
                body = self.routes[key]
                if isinstance(body, Exception):
                    raise body
                if isinstance(body, tuple):  # (body, final url after redirects)
                    return FakeResponse(*body)
                return FakeResponse(body, full)
        raise AssertionError(f"unexpected url {full}")

    def set_cookie(self, name, value, domain):
        self.cookies[name] = (value, domain)

    def close(self):
        pass


LIST_URL = "https://www.webtoons.com/en/action/omniscient-reader/list?title_no=2154"
API = "https://m.webtoons.com/api/v1/webtoon/2154/episodes"


def routes(**extra):
    r = {
        "https://www.webtoons.com/episodeList?titleNo=2154": (text("webtoons_list.html"), LIST_URL),
        API: text("webtoons_episodes.json"),
        "https://www.webtoons.com/en/search": text("webtoons_search.html"),
        "https://www.webtoons.com/en/ranking": text("webtoons_ranking.html"),
        "https://www.webtoons.com/en/action/omniscient-reader/season-1-afterword/viewer": text("webtoons_viewer.html"),
    }
    r.update(extra)
    return r


def test_registered_and_cookies_set():
    assert available()["webtoons"] is Webtoons
    http = FakeHttp({})
    Webtoons(http=http)
    assert http.cookies["ageGatePass"] == ("true", ".webtoons.com")


def test_search_skips_canvas():
    src = Webtoons(http=FakeHttp(routes()))
    results = src.search("omniscient")
    assert [(r.series_id, r.title) for r in results] == [("2154", "Omniscient Reader")]
    assert results[0].url == LIST_URL
    assert results[0].cover_url.startswith("https://webtoon-phinf.pstatic.net/")
    assert src.http.calls[-1] == "https://www.webtoons.com/en/search?keyword=omniscient&page=1"


def test_empty_search_is_ranking():
    src = Webtoons(http=FakeHttp(routes()))
    results = src.search("")
    assert [(r.series_id, r.title) for r in results] == [
        ("10701", "That Was My Lucky Break"), ("6221", "Can't Get Enough of You")]
    assert src.search("", page=2) == []


def test_get_series_from_api():
    src = Webtoons(http=FakeHttp(routes()))
    d = src.get_series("2154")
    assert d.title == "Omniscient Reader"
    assert d.url == LIST_URL
    assert d.cover_url.startswith("https://swebtoon-phinf.pstatic.net/")
    assert d.authors == ["singNsong", "UMI"] and d.artists == ["Sleepy-C"]
    assert d.genres == ["Action"]
    assert d.status is SeriesStatus.ONGOING
    assert d.description.startswith("Dokja was an average office worker")

    nums = [(c.chapter_id, c.number) for c in d.chapters]
    # The afterword has no number of its own: it goes right after Ep. 151 here
    # because the trimmed fixture skips the episodes in between.
    assert nums == [("1", 0), ("2", 1), ("151", 150), ("152", 151), ("313", 151.5), ("314", 312), ("315", 313)]
    last = d.chapters[-1]
    assert last.title == "(S2) Ep. 313 - Chapter 51, Colossal Story (2)"
    assert last.url == ("https://www.webtoons.com/en/action/omniscient-reader/"
                        "s2-ep-313-chapter-51-colossal-story-2/viewer?title_no=2154&episode_no=315")
    assert last.published_at == datetime.fromtimestamp(1796133637, tz=timezone.utc)
    assert not any(c.locked for c in d.chapters)


def test_get_series_falls_back_to_list_pages_when_api_fails():
    http = FakeHttp(routes(**{
        API: HttpError(404, API),
        LIST_URL + "&page=2": (text("webtoons_list.html"), LIST_URL),  # same items again: stop
    }))
    d = Webtoons(http=http).get_series("2154")
    assert [(c.chapter_id, c.number) for c in d.chapters] == [("314", 312), ("315", 313)]
    assert d.chapters[-1].published_at == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert d.chapters[0].title == "(S2) Ep. 312 - Chapter 51, Colossal Story (1) (Season 2 Premiere)"


def test_unknown_series():
    http = FakeHttp({"https://www.webtoons.com/episodeList?titleNo=1": "<html><body>Not found</body></html>"})
    with pytest.raises(SourceError):
        Webtoons(http=http).get_series("1")


def test_completed_status():
    html = text("webtoons_list.html").replace(
        '<p class="day_info"><span class="txt_ico_up">UP</span>EVERY WEDNESDAY</p>',
        '<p class="day_info"><span class="txt_ico_completed"></span>COMPLETED</p>')
    http = FakeHttp(routes(**{"https://www.webtoons.com/episodeList?titleNo=2154": (html, LIST_URL)}))
    assert Webtoons(http=http).get_series("2154").status is SeriesStatus.COMPLETED


def test_get_pages():
    src = Webtoons(http=FakeHttp(routes()))
    chapter = next(c for c in src.get_series("2154").chapters if c.chapter_id == "313")
    pages = src.get_pages(chapter)
    assert len(pages) == 3
    assert [p.index for p in pages] == [0, 1, 2]
    assert pages[0].url.endswith("Season_1_Afterword__0001.jpg?type=q90")
    assert pages[0].headers == {"Referer": "https://www.webtoons.com/"}


def test_get_pages_without_images_fails():
    http = FakeHttp({"https://www.webtoons.com/en/a/a/a/viewer": "<html><div id='_imageList'></div></html>"})
    src = Webtoons(http=http)
    from manhuascraper.sources.base import ChapterInfo
    ch = ChapterInfo(source="webtoons", series_id="2154", chapter_id="9", number=8)
    with pytest.raises(SourceError):
        src.get_pages(ch)
    assert http.calls[-1] == "https://www.webtoons.com/en/a/a/a/viewer?title_no=2154&episode_no=9"


def test_urls():
    src = Webtoons(http=FakeHttp(routes()))
    assert src.series_id_from_url(LIST_URL) == "2154"
    assert src.series_id_from_url("https://m.webtoons.com/en/action/omniscient-reader/list?title_no=2154") == "2154"
    assert src.series_id_from_url("https://www.webtoons.com/episodeList?titleNo=95") == "95"
    assert src.series_id_from_url("https://www.webtoons.com/en/canvas/omniscient-olivia/list?title_no=163157") is None
    assert src.series_id_from_url("https://mangahub.io/manga/x") is None
    assert src.chapter_from_url(
        "https://www.webtoons.com/en/action/omniscient-reader/s2-ep-313-chapter-51-colossal-story-2/viewer"
        "?title_no=2154&episode_no=315") == ("2154", 313)
    assert src.chapter_from_url(LIST_URL) is None


@pytest.mark.parametrize("title,number", [
    ("Episode 0 - Prologue", 0),
    (" Episode 150", 150),
    ("(S2) Ep. 313 - Chapter 51, Colossal Story (2)", 313),
    ("[Season 3] Ep. 235 (Season 3 Finale)", 235),
    ("Ep.12", 12),
    ("Season 1 Afterword", None),
    ("Deep Sleep", None),
])
def test_episode_number(title, number):
    assert episode_number(title) == number


def test_numbers_restarting_each_season_use_episode_no():
    eps = [(1, "[Season 1] Ep. 0"), (2, "[Season 1] Ep. 1"), (3, "[Season 2] Ep. 0"), (4, "[Season 2] Ep. 1")]
    assert assign_numbers(eps) == {1: 1, 2: 2, 3: 3, 4: 4}


def test_numbers_for_specials():
    eps = [(1, "Prologue"), (2, "Episode 1"), (3, "Episode 2"), (4, "Notice"), (5, "Q&A"), (6, "Episode 3")]
    assert assign_numbers(eps) == {1: 0, 2: 1, 3: 2, 4: 2.5, 5: 2.6, 6: 3}


def test_numbers_fall_back_when_specials_do_not_fit():
    eps = [(1, "Episode 1")] + [(i, f"Special {i}") for i in range(2, 9)] + [(9, "Episode 2")]
    assert assign_numbers(eps) == {i: float(i) for i in range(1, 10)}
    # A prologue before "Episode 0" has no room either.
    assert assign_numbers([(1, "Prologue"), (2, "Episode 0")]) == {1: 1, 2: 2}
    # No numbers at all.
    assert assign_numbers([(1, "Start"), (2, "Middle")]) == {1: 1, 2: 2}
