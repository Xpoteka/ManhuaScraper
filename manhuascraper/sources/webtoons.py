"""WEBTOON (webtoons.com), the official English site of Naver Webtoon.

Only WEBTOON Originals are supported, not Canvas (the self-published side).
Everything here is free to read on the website without an account; we never
touch Fast Pass, Daily Pass or any other paid episode.

* Search: ``/en/search?keyword=``; popular series: ``/en/ranking``.
* Series page: ``/episodeList?titleNo=<n>`` redirects to the canonical
  ``/en/<genre>/<slug>/list?title_no=<n>``. The title number is the series id.
* Episode list: the mobile site's JSON API
  ``m.webtoons.com/api/v1/webtoon/<n>/episodes?pageSize=99999`` lists every
  free episode in one answer. Paid early episodes are not in it. If the API
  fails we fall back to the series page, ten episodes per page.
* Pages: ``<img data-url>`` inside ``#_imageList`` on the episode's viewer
  page. The image server needs a ``Referer`` from webtoons.com.

Chapter numbers: episodes are titled ``Ep. 313`` or ``Episode 12``, which is
what other sites number them by, so that number is used when it climbs
through the whole series. Specials without a number (afterwords, notices)
get a half number after the episode before them. Some series start again at
``Ep. 1`` every season (Tower of God); those use WEBTOON's own running episode
number instead, so every chapter stays unique.
"""

from __future__ import annotations

import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import register
from .base import (
    LatestUpdate,
    ChapterInfo,
    PageInfo,
    SeriesDetails,
    SeriesStatus,
    SeriesSummary,
    Source,
    SourceError,
)
from .http import HttpError

BASE_URL = "https://www.webtoons.com"
EPISODES_API = "https://m.webtoons.com/api/v1/webtoon/{}/episodes?pageSize=99999"
_EP_NUMBER = re.compile(r"\bEp(?:isode)?\s*\.?\s*(\d+(?:\.\d+)?)", re.I)
_MAX_LIST_PAGES = 500

# Cookies the site sets once a visitor has answered its consent and age
# prompts; without them some pages answer with the prompt instead.
_COOKIES = {
    "ageGatePass": "true",
    "needGDPR": "FALSE",
    "needCCPA": "FALSE",
    "needCOPPA": "FALSE",
    "locale": "en",
}


def episode_number(title: str | None) -> float | None:
    """The number in ``Ep. 12``, ``Episode 12`` or ``(S2) Ep. 312 - ...``."""
    m = _EP_NUMBER.search(title or "")
    return float(m.group(1)) if m else None


def assign_numbers(episodes: list[tuple[int, str]]) -> dict[int, float]:
    """Map each ``(episode_no, title)`` to a chapter number. See the module docstring."""
    episodes = sorted(episodes)
    parsed = [episode_number(t) for _, t in episodes]
    known = [n for n in parsed if n is not None]
    fallback = {no: float(no) for no, _ in episodes}
    if not known or any(b <= a for a, b in zip(known, known[1:])):
        return fallback

    numbers: dict[int, float] = {}
    prev: float | None = None
    step = 0.0
    for i, ((no, _), n) in enumerate(zip(episodes, parsed)):
        if n is not None:
            numbers[no], prev, step = n, n, 0.0
            continue
        nxt = next((p for p in parsed[i + 1:] if p is not None), None)
        if prev is None:
            # Before the first numbered episode (a prologue): 0, then 0.1, ...
            value = round(step, 1)
        else:
            value = round(prev + 0.5 + step, 1)
        step += 0.1
        if (nxt is not None and value >= nxt) or (prev is not None and value >= prev + 1):
            return fallback  # too many specials in a row to fit between two episodes
        numbers[no] = value
    return numbers


def _parse_list_date(value: str) -> datetime | None:
    value = " ".join(value.split())
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


def _text(node) -> str:
    return " ".join(node.text().split()) if node is not None else ""


@register
class Webtoons(Source):
    key = "webtoons"
    name = "WEBTOON"
    base_url = BASE_URL
    rate_limit = 1.0
    download_chapters = 2
    download_pages = 4
    image_rate_limit = 8.0

    def __init__(self, http=None) -> None:
        super().__init__(http)
        for name, value in _COOKIES.items():
            self.http.set_cookie(name, value, ".webtoons.com")

    # -- helpers -----------------------------------------------------------

    def _html(self, url: str, **params: Any):
        resp = self.http.get(url, params=params or None, headers={"Referer": f"{BASE_URL}/"})
        return resp, HTMLParser(resp.text)

    @staticmethod
    def _list_url(series_id: str) -> str:
        return f"{BASE_URL}/episodeList?titleNo={series_id}"

    # -- search ------------------------------------------------------------

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        query = query.strip()
        if not query:
            if page > 1:
                return []
            _, tree = self._html(f"{BASE_URL}/en/ranking")
        else:
            _, tree = self._html(f"{BASE_URL}/en/search", keyword=query, page=page)
        return self.parse_cards(tree)

    def parse_cards(self, tree) -> list[SeriesSummary]:
        results: list[SeriesSummary] = []
        seen: set[str] = set()
        for a in tree.css("a[data-title-no]"):
            # CHALLENGE is Canvas, the self-published side of the site.
            if (a.attributes.get("data-webtoon-type") or "WEBTOON").upper() != "WEBTOON":
                continue
            series_id = (a.attributes.get("data-title-no") or "").strip()
            if not series_id.isdigit() or series_id in seen:
                continue
            img = a.css_first("img")
            title = _text(a.css_first(".title")) or (img.attributes.get("alt") if img else "") or ""
            if not title.strip():
                continue
            seen.add(series_id)
            results.append(SeriesSummary(
                source=self.key,
                series_id=series_id,
                title=title.strip(),
                cover_url=img.attributes.get("src") if img else None,
                url=a.attributes.get("href") or self._list_url(series_id),
            ))
        return results

    # -- series ------------------------------------------------------------

    def get_series(self, series_id: str) -> SeriesDetails:
        resp, tree = self._html(self._list_url(series_id))
        if tree.css_first("h1.subj") is None:
            raise SourceError(f"Series not found on WEBTOON: {series_id}")
        page_url = str(getattr(resp, "url", "") or "") or self._list_url(series_id)
        try:
            raw = self.http.get(EPISODES_API.format(series_id), headers={
                "Accept": "application/json", "Referer": "https://m.webtoons.com/"}).json()
            episodes = ((raw or {}).get("result") or {}).get("episodeList")
            if not isinstance(episodes, list):
                raise ValueError("no episodeList")
        except (HttpError, ValueError):
            episodes = self._episodes_from_pages(page_url, tree)
        return self.parse_series(series_id, tree, episodes, page_url)

    def _episodes_from_pages(self, page_url: str, first) -> list[dict[str, Any]]:
        """Read the episode list from the series page, ten at a time (API fallback)."""
        found: dict[int, dict[str, Any]] = {}
        tree, page = first, 1
        while True:
            new = 0
            for ep in self.parse_list_items(tree):
                if ep["episodeNo"] not in found:
                    found[ep["episodeNo"]] = ep
                    new += 1
            page += 1
            if not new or page > _MAX_LIST_PAGES:
                break
            sep = "&" if "?" in page_url else "?"
            _, tree = self._html(f"{page_url}{sep}page={page}")
        return list(found.values())

    @staticmethod
    def parse_list_items(tree) -> list[dict[str, Any]]:
        """Episodes on one page of the series page, in the API's shape."""
        items = []
        for li in tree.css("#_listUl li[data-episode-no]"):
            try:
                no = int(li.attributes.get("data-episode-no") or "")
            except ValueError:
                continue
            a = li.css_first("a")
            date = _parse_list_date(_text(li.css_first(".date")))
            items.append({
                "episodeNo": no,
                "episodeTitle": _text(li.css_first(".subj span")) or _text(li.css_first(".subj")),
                "viewerLink": a.attributes.get("href") if a else None,
                "exposureDateMillis": int(date.timestamp() * 1000) if date else None,
            })
        return items

    def parse_series(self, series_id: str, tree, episodes: list[dict[str, Any]], page_url: str) -> SeriesDetails:
        title = _text(tree.css_first("h1.subj"))

        def meta(prop: str):
            return tree.css_first(f'meta[property="{prop}"]')

        og_image = meta("og:image")
        og_url = meta("og:url")
        url = (og_url.attributes.get("content") if og_url else None) or page_url

        authors: list[str] = []
        artists: list[str] = []
        layer = tree.css_first("._authorInnerContent")
        if layer is not None:
            role = ""
            for node in layer.iter():
                cls = node.attributes.get("class") or ""
                if node.tag == "p" and "by" in cls.split():
                    role = _text(node).lower()
                elif node.tag == "h3" and "title" in cls.split():
                    name = _text(node)
                    target = artists if role.startswith("art") else authors
                    if name and name not in target:
                        target.append(name)
        if not authors and not artists:
            area = tree.css_first(".author_area")
            if area is not None:
                raw = area.text(deep=False)
                names = [n.strip() for n in re.split(r"[,/]", raw.replace("...", "")) if n.strip()]
                authors = [n for n in names if n.lower() != "author info"]

        genre = _text(tree.css_first(".detail_header h2.genre")) or _text(tree.css_first("h2.genre"))
        summary = tree.css_first("p.summary")
        description = summary.text().strip() if summary is not None else None
        if not description:
            og_desc = meta("og:description")
            description = og_desc.attributes.get("content") if og_desc else None

        day = _text(tree.css_first(".day_info")).upper()
        if "COMPLETED" in day:
            status = SeriesStatus.COMPLETED
        elif "HIATUS" in day:
            status = SeriesStatus.HIATUS
        elif day:
            status = SeriesStatus.ONGOING
        else:
            status = SeriesStatus.UNKNOWN

        numbers = assign_numbers([(int(e["episodeNo"]), e.get("episodeTitle") or "") for e in episodes])
        chapters = []
        for e in episodes:
            no = int(e["episodeNo"])
            millis = e.get("exposureDateMillis")
            link = e.get("viewerLink")
            chapters.append(ChapterInfo(
                source=self.key,
                series_id=series_id,
                chapter_id=str(no),
                number=numbers[no],
                title=(e.get("episodeTitle") or "").strip() or None,
                published_at=datetime.fromtimestamp(millis / 1000, tz=timezone.utc) if millis else None,
                url=urllib.parse.urljoin(BASE_URL, link) if link else self._viewer_url(series_id, str(no)),
            ))
        chapters.sort(key=lambda c: c.number)

        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=title,
            url=url,
            cover_url=og_image.attributes.get("content") if og_image else None,
            description=description or None,
            authors=authors,
            artists=artists,
            genres=[genre] if genre else [],
            status=status,
            chapters=chapters,
        )

    # -- pages -------------------------------------------------------------

    @staticmethod
    def _viewer_url(series_id: str, episode_no: str) -> str:
        # The genre and slug parts of the path are not checked by the site.
        return f"{BASE_URL}/en/a/a/a/viewer?title_no={series_id}&episode_no={episode_no}"

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        if chapter.locked:
            raise SourceError(f"Episode {chapter.number_str} is not free on WEBTOON")
        url = chapter.url or self._viewer_url(chapter.series_id, chapter.chapter_id)
        _, tree = self._html(url)
        pages = self.parse_pages(tree)
        if not pages:
            raise SourceError(f"No free pages found for episode {chapter.number_str} on WEBTOON")
        return pages

    def parse_pages(self, tree) -> list[PageInfo]:
        headers = {"Referer": f"{BASE_URL}/"}
        urls = []
        for img in tree.css("#_imageList img"):
            src = img.attributes.get("data-url") or img.attributes.get("src") or ""
            if src and "bg_transparency" not in src:
                urls.append(src)
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(urls)]

    # -- links -------------------------------------------------------------

    # -- latest updates (4.4.0) ----------------------------------------------

    has_latest = True
    _DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

    def latest(self, since: datetime, max_pages: int = 20) -> list[LatestUpdate]:
        """Originals marked UP on today's and yesterday's schedule (WEBTOON gives no chapter numbers there)."""
        now = datetime.now(timezone.utc)
        days = {self._DAYS[(now - timedelta(days=d)).weekday()] for d in range(0, 2)}
        out: dict[str, LatestUpdate] = {}
        for day in sorted(days):
            _, tree = self._html(f"{BASE_URL}/en/originals/{day}")
            for up in self.parse_latest(tree):
                out.setdefault(up.series_id, up)
        return list(out.values())

    def parse_latest(self, tree) -> list[LatestUpdate]:
        out = []
        for a in tree.css("ul.webtoon_list li a[data-title-no]"):
            if a.css_first("[class^=badge_up], [class*=' badge_up']") is None:
                continue
            title = _text(a.css_first(".title"))
            if not title:
                continue
            img = a.css_first("img")
            out.append(LatestUpdate(source=self.key, series_id=a.attributes["data-title-no"], title=title,
                                    url=a.attributes.get("href"), cover_url=img.attributes.get("src") if img else None))
        return out

    def series_id_from_url(self, url: str) -> str | None:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        if host != "webtoons.com" and not host.endswith(".webtoons.com"):
            return None
        parts = [p for p in parsed.path.split("/") if p]
        if "canvas" in parts or "challenge" in parts:
            return None  # Canvas is not supported
        query = urllib.parse.parse_qs(parsed.query)
        value = (query.get("title_no") or query.get("titleNo") or [""])[0]
        return value if value.isdigit() else None

    def chapter_from_url(self, url: str) -> tuple[str, float] | None:
        series_id = self.series_id_from_url(url)
        if not series_id:
            return None
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        no = (query.get("episode_no") or [""])[0]
        if not no.isdigit():
            return None
        # The episode's real number needs the episode list.
        try:
            for ch in self.get_chapters(series_id):
                if ch.chapter_id == no:
                    return series_id, ch.number
        except Exception:
            return None
        return None
