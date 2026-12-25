"""Extra metadata for the reader: artwork, cast, tags and chapter names (2.2.0).

The indexer (MangaUpdates) says *what* a series is. This module adds what
makes a series page worth looking at, from two free public APIs:

* **AniList** (https://docs.anilist.co/): a banner, a large cover, the
  characters and staff with their pictures, ranked tags (spoilers marked),
  the average score, start and end dates, related series (sequels, the anime
  adaptation ...) and links to the official sites.
* **MangaDex** (https://api.mangadex.org/docs/): a sharp cover, and chapter
  names and volume numbers, which the download sites often leave out.

Finding the right entry is the hard part, so it goes from the surest clue to
the weakest:

1. MangaDex: the series' MangaDex id (its indexer, its MangaDex download
   link, or the import list that added it), else a title search whose
   MangaUpdates link is this very series.
2. AniList: an id the user set, the import list's AniList id, MangaDex's
   link to AniList, the MyAnimeList id, else a title search with a confident
   score (and the right country and year).

Everything runs in the background (the monitor, or the reader opening a
series that has no extras yet) and never blocks downloads. Images are not
stored with the library: the reader API fetches them on first use and keeps
them in ``<data>/artwork``.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from . import __version__
from .db import Chapter, ImportListItem, Series, SeriesExtra, utcnow
from .downloader import image_ext
from .lists.mangadex import mangaupdates_id
from .matching import AUTO_LINK, best_score, chapter_name, search_terms
from .sources.http import HttpClient

if TYPE_CHECKING:
    from .service import Library

log = logging.getLogger(__name__)

ANILIST_API = "https://graphql.anilist.co"
MANGADEX_API = "https://api.mangadex.org"
MANGADEX_COVERS = "https://uploads.mangadex.org/covers"

#: AniList and MangaDex details are read again after this long (a forced refresh reads them at once).
DETAILS_DAYS = 7
#: A lookup that failed is tried again after this long.
RETRY_HOURS = 12
#: Most chapters read from MangaDex' chapter feed (500 a request).
MAX_FEED = 5000

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_RATINGS = ["safe", "suggestive", "erotica", "pornographic"]
#: Series type -> AniList countryOfOrigin values.
_COUNTRIES = {"manhwa": {"KR"}, "manhua": {"CN", "TW", "HK"}, "manga": {"JP"}}

MEDIA_FIELDS = """
  id idMal siteUrl isAdult format countryOfOrigin volumes
  title { romaji english native }
  bannerImage coverImage { extraLarge color }
  averageScore popularity favourites
  startDate { year month day } endDate { year month day }
  tags { name rank category isMediaSpoiler isGeneralSpoiler isAdult description }
  characters(sort: [ROLE, RELEVANCE, ID], perPage: 25) {
    edges { role node { id name { full native } image { large } siteUrl } }
  }
  staff(sort: [RELEVANCE, ID], perPage: 12) {
    edges { role node { id name { full native } image { large } siteUrl } }
  }
  relations {
    edges { relationType node { id type format isAdult siteUrl title { romaji english } coverImage { large } } }
  }
  externalLinks { site url type language }
"""

MEDIA_QUERY = "query ($id: Int, $mal: Int) { Media(id: $id, idMal: $mal, type: MANGA) {" + MEDIA_FIELDS + "} }"

SEARCH_QUERY = """
query ($q: String, $adult: Boolean) {
  Page(perPage: 10) {
    media(search: $q, type: MANGA, isAdult: $adult) {
      id idMal format countryOfOrigin isAdult synonyms title { romaji english native } startDate { year }
    }
  }
}
"""


class ExtrasError(Exception):
    pass


# ---------------------------------------------------------------------- parsing (pure functions, unit tested)


def _date(d: dict[str, Any] | None) -> str | None:
    d = d or {}
    if not d.get("year"):
        return None
    out = f"{d['year']:04d}"
    if d.get("month"):
        out += f"-{d['month']:02d}"
        if d.get("day"):
            out += f"-{d['day']:02d}"
    return out


def _picture(url: str | None) -> str | None:
    """AniList answers a grey placeholder ("default.jpg") for people without a picture."""
    if not url or re.search(r"/default\.(?:jpe?g|png)$", url):
        return None
    return url


def _words(value: str | None) -> str | None:
    """"SIDE_STORY" -> "Side story"."""
    return value.replace("_", " ").capitalize() if value else None


def parse_anilist(media: dict[str, Any]) -> dict[str, Any]:
    """An AniList ``Media`` as :class:`~manhuascraper.db.SeriesExtra` fields."""
    cover = media.get("coverImage") or {}
    tags = [{"name": t["name"], "rank": t.get("rank"), "category": t.get("category"),
             "spoiler": bool(t.get("isMediaSpoiler") or t.get("isGeneralSpoiler")), "adult": bool(t.get("isAdult")),
             "description": t.get("description")}
            for t in media.get("tags") or [] if t.get("name")]
    tags.sort(key=lambda t: -(t["rank"] or 0))

    def person(edge: dict[str, Any]) -> dict[str, Any] | None:
        node = edge.get("node") or {}
        name = (node.get("name") or {}).get("full")
        if not name:
            return None
        return {"name": name, "native": (node.get("name") or {}).get("native"),
                "role": _words(edge.get("role")) if (edge.get("role") or "").isupper() else edge.get("role"),
                "image": _picture((node.get("image") or {}).get("large")), "url": node.get("siteUrl"),
                "anilist_id": node.get("id")}

    characters = [p for p in map(person, (media.get("characters") or {}).get("edges") or []) if p]
    staff = [p for p in map(person, (media.get("staff") or {}).get("edges") or []) if p]
    relations = []
    for edge in (media.get("relations") or {}).get("edges") or []:
        node = edge.get("node") or {}
        title = node.get("title") or {}
        if not node.get("id"):
            continue
        relations.append({
            "relation": _words(edge.get("relationType")) or "Related", "anilist_id": str(node["id"]),
            "title": title.get("english") or title.get("romaji"), "type": _words(node.get("type")),
            "format": (node.get("format") or "").replace("_", " ") or None,
            "image": _picture((node.get("coverImage") or {}).get("large")), "url": node.get("siteUrl"),
            "adult": bool(node.get("isAdult")),
        })
    links = [{"site": x["site"], "url": x["url"], "type": (x.get("type") or "").lower() or None,
              "language": x.get("language")}
             for x in media.get("externalLinks") or [] if x.get("site") and x.get("url")]
    return {
        "anilist_id": str(media["id"]),
        "mal_id": str(media["idMal"]) if media.get("idMal") else None,
        "banner_url": media.get("bannerImage") or None,
        "anilist_cover": cover.get("extraLarge") or None,
        "color": cover.get("color") or None,
        "score": media.get("averageScore"),
        "popularity": media.get("popularity"),
        "favourites": media.get("favourites"),
        "start_date": _date(media.get("startDate")),
        "end_date": _date(media.get("endDate")),
        "volumes": media.get("volumes"),
        "tags": tags,
        "characters": characters,
        "staff": staff,
        "relations": relations,
        "links": links,
        "adult": bool(media.get("isAdult")),
    }


def anilist_score(media: dict[str, Any], names: list[str], series_type: str | None, year: str | None) -> float:
    """How surely an AniList search result is this series (0 to 1)."""
    if (media.get("format") or "") == "NOVEL":
        return 0.0
    title = media.get("title") or {}
    candidates = [title.get("english"), title.get("romaji"), title.get("native"), *(media.get("synonyms") or [])]
    score = best_score(names, [c for c in candidates if c])
    countries = _COUNTRIES.get((series_type or "").lower())
    if countries and media.get("countryOfOrigin") and media["countryOfOrigin"] not in countries:
        score -= 0.15
    started = (media.get("startDate") or {}).get("year")
    if year and str(year)[:4].isdigit() and started and abs(int(str(year)[:4]) - int(started)) > 1:
        score -= 0.15
    return score


def mangadex_cover(manga: dict[str, Any], size: int | None = 512) -> str | None:
    """The cover of a MangaDex manga (needs ``includes[]=cover_art``): the 512 px copy, sharp and light."""
    for rel in manga.get("relationships") or []:
        name = (rel.get("attributes") or {}).get("fileName")
        if rel.get("type") == "cover_art" and name:
            return f"{MANGADEX_COVERS}/{manga['id']}/{name}" + (f".{size}.jpg" if size else "")
    return None


def number_key(number: float | str | None) -> str | None:
    """Chapter numbers as keys of ``chapter_names``: 12.0 -> "12", "12.50" -> "12.5"."""
    try:
        return f"{float(number):g}"
    except (TypeError, ValueError):
        return None


def parse_feed(chapters: list[dict[str, Any]]) -> dict[str, dict[str, str | None]]:
    """Chapter names and volumes from MangaDex' chapter feed. The first copy with a name wins."""
    out: dict[str, dict[str, str | None]] = {}
    for item in chapters:
        a = item.get("attributes") or {}
        key = number_key(a.get("chapter"))
        if key is None:
            continue
        name = chapter_name(a.get("title"), float(key))
        entry = out.setdefault(key, {"title": None, "volume": None})
        entry["title"] = entry["title"] or name
        entry["volume"] = entry["volume"] or (str(a["volume"]) if a.get("volume") else None)
    return {k: v for k, v in out.items() if v["title"] or v["volume"]}


def art_version(url: str | None) -> str | None:
    return hashlib.sha1(url.encode()).hexdigest()[:10] if url else None


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def _older(dt: datetime | None, delta: timedelta) -> bool:
    dt = _aware(dt)
    return dt is None or datetime.now(timezone.utc) - dt > delta


# ---------------------------------------------------------------------- the service


class Extras:
    """Looks up and caches the extras of the library's series."""

    def __init__(self, lib: "Library", anilist_http: HttpClient | None = None,
                 mangadex_http: HttpClient | None = None, image_http: HttpClient | None = None) -> None:
        self.lib = lib
        self.anilist = anilist_http or HttpClient(rate_limit=0.5)  # AniList allows 30 requests a minute
        self.mangadex = mangadex_http or HttpClient(rate_limit=2.0)
        session = getattr(self.mangadex, "session", None)
        if session is not None:  # MangaDex wants API clients to say who they are (covers included)
            session.headers["User-Agent"] = f"ManhuaScraper/{__version__}"
        self.images = image_http or HttpClient(rate_limit=8.0)
        self._busy: set[int] = set()
        self._queued: set[int] = set()
        self._lock = threading.Lock()
        self._sem = threading.Semaphore(2)

    @property
    def art_dir(self) -> Path:
        return self.lib.settings.data_dir / "artwork"

    # ------------------------------------------------------------------ HTTP

    def _anilist(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        resp = self.anilist.request("POST", ANILIST_API, check=False, json={"query": query, "variables": variables},
                                    headers={"Accept": "application/json", "Content-Type": "application/json"})
        try:
            data = resp.json()
        except Exception as exc:
            raise ExtrasError(f"AniList answered HTTP {resp.status_code} with something that is not JSON") from exc
        errors = (data or {}).get("errors") or []
        if errors:
            msg = errors[0].get("message") or "error"
            if errors[0].get("status") == 404 or msg.lower() == "not found.":
                return {}
            raise ExtrasError(f"AniList: {msg}")
        return data.get("data") or {}

    def _mangadex(self, path: str, params: list[tuple[str, str]]) -> dict[str, Any]:
        resp = self.mangadex.request("GET", f"{MANGADEX_API}{path}", params=params, check=False,
                                     headers={"Accept": "application/json"})
        if resp.status_code == 404:
            return {}
        try:
            data = resp.json()
        except Exception as exc:
            raise ExtrasError(f"MangaDex answered HTTP {resp.status_code} with something that is not JSON") from exc
        if data.get("result") != "ok":
            raise ExtrasError("MangaDex: " + (((data.get("errors") or [{}])[0]).get("detail") or "error"))
        return data

    # ------------------------------------------------------------------ when to look

    def due(self, series_id: int, force: bool = False) -> tuple[bool, bool]:
        """(details due, chapter names due) for one series."""
        hours = max(1, self.lib.app_settings.metadata_refresh_hours)
        with self.lib.Session() as session:
            extra = session.get(SeriesExtra, series_id)
            if extra is None:
                return True, True
            if force:
                return True, True
            details = _older(extra.checked_at, timedelta(days=DETAILS_DAYS)) or (
                extra.error is not None and _older(extra.checked_at, timedelta(hours=RETRY_HOURS)))
            if not extra.mangadex_id or not _older(extra.chapters_checked_at, timedelta(hours=hours)):
                return details, False
            names = extra.chapter_names or {}
            unnamed = session.scalar(select(Chapter.id).where(Chapter.series_id == series_id,
                                                              Chapter.title.is_(None)).limit(1)) is not None
            missing = unnamed and any(number_key(n) not in names for n in session.scalars(
                select(Chapter.number).where(Chapter.series_id == series_id, Chapter.title.is_(None))))
            return details, missing

    def refresh_async(self, series_id: int, force: bool = False) -> None:
        with self._lock:
            if series_id in self._busy or series_id in self._queued:
                return
            self._queued.add(series_id)

        def run() -> None:
            try:
                with self._sem:
                    self.refresh(series_id, force)
            except Exception:
                log.exception("Extra metadata lookup failed for series %s", series_id)
            finally:
                with self._lock:
                    self._queued.discard(series_id)

        threading.Thread(target=run, daemon=True, name=f"extras-{series_id}").start()

    def refresh(self, series_id: int, force: bool = False) -> bool:
        """Look up what is due for one series. Returns False when there was nothing to do (or it is running)."""
        if not self.lib.app_settings.extra_metadata:
            return False
        details, chapters = self.due(series_id, force)
        if not (details or chapters):
            return False
        with self._lock:
            if series_id in self._busy:
                return False
            self._busy.add(series_id)
        try:
            if details:
                self._refresh_details(series_id)
            if chapters or details:
                self._refresh_chapter_names(series_id)
            return True
        finally:
            with self._lock:
                self._busy.discard(series_id)

    # ------------------------------------------------------------------ details

    def _series_facts(self, series_id: int) -> dict[str, Any]:
        with self.lib.Session() as session:
            s = session.get(Series, series_id)
            if s is None:
                raise KeyError(series_id)
            extra = session.get(SeriesExtra, series_id)
            ids: dict[str, str] = {}
            for item in session.scalars(select(ImportListItem).where(ImportListItem.series_id == series_id)):
                for k, v in (item.ids or {}).items():
                    ids.setdefault(k, str(v))
            md_link = next((lk.source_series_id for lk in s.links if lk.source == "mangadex" and lk.source_series_id
                            and _UUID.fullmatch(lk.source_series_id)), None)
            return {
                "title": s.title, "alt_titles": list(s.alt_titles or []), "type": s.series_type, "year": s.year,
                "adult": bool(s.adult), "indexer": s.indexer, "indexer_id": s.indexer_id,
                "mangadex": (s.indexer_id if s.indexer == "mangadex" else None) or md_link or ids.get("mangadex"),
                "anilist": ids.get("anilist"), "mal": ids.get("myanimelist"),
                "manual": bool(extra and extra.manual),
                "manual_anilist": extra.anilist_id if extra and extra.manual else None,
                "manual_mangadex": extra.mangadex_id if extra and extra.manual else None,
            }

    def _find_mangadex(self, f: dict[str, Any]) -> dict[str, Any] | None:
        """The series' MangaDex manga (with its cover), or None."""
        params = [("includes[]", "cover_art")]
        known = f["manual_mangadex"] if f["manual"] else f["mangadex"]
        if known:
            data = self._mangadex(f"/manga/{known}", params)
            return data.get("data")
        if f["manual"]:
            return None
        names = [f["title"], *f["alt_titles"]]
        mu_id = f["indexer_id"] if f["indexer"] == "mangaupdates" else None
        for term in search_terms(f["title"], f["alt_titles"], limit=2):
            results = self._mangadex("/manga", [("title", term), ("limit", "10"), *params,
                                                *[("contentRating[]", r) for r in _RATINGS]]).get("data") or []
            for m in results:
                links = (m.get("attributes") or {}).get("links") or {}
                if mu_id and mangaupdates_id(links.get("mu")) == mu_id:
                    return m  # MangaDex itself says it is this MangaUpdates series
            if mu_id:
                continue  # on MangaUpdates: only a MangaDex entry that links back to it is sure enough
            for m in results:
                attrs = m.get("attributes") or {}
                titles = [*(attrs.get("title") or {}).values(),
                          *[t for alt in attrs.get("altTitles") or [] for t in alt.values()]]
                if best_score(names, titles) >= 0.97:
                    return m
        return None

    def _find_anilist(self, f: dict[str, Any], md: dict[str, Any] | None) -> dict[str, Any] | None:
        """The series' AniList media with every field we show, or None."""
        if f["manual"]:
            aid = f["manual_anilist"]
            return self._anilist(MEDIA_QUERY, {"id": int(aid)}).get("Media") if aid and aid.isdigit() else None
        md_links = ((md or {}).get("attributes") or {}).get("links") or {}
        for aid in (f["anilist"], md_links.get("al")):
            if aid and str(aid).isdigit():
                media = self._anilist(MEDIA_QUERY, {"id": int(aid)}).get("Media")
                if media:
                    return media
        for mal in (f["mal"], md_links.get("mal")):
            if mal and str(mal).isdigit():
                media = self._anilist(MEDIA_QUERY, {"mal": int(mal)}).get("Media")
                if media:
                    return media
        names = [f["title"], *f["alt_titles"]]
        for term in search_terms(f["title"], f["alt_titles"], limit=2):
            variables: dict[str, Any] = {"q": term}
            if not f["adult"]:
                variables["adult"] = False
            results = (self._anilist(SEARCH_QUERY, variables).get("Page") or {}).get("media") or []
            scored = sorted(((anilist_score(m, names, f["type"], f["year"]), i, m) for i, m in enumerate(results)),
                            key=lambda x: (-x[0], x[1]))
            if scored and scored[0][0] >= AUTO_LINK:
                return self._anilist(MEDIA_QUERY, {"id": int(scored[0][2]["id"])}).get("Media")
        return None

    def _refresh_details(self, series_id: int) -> None:
        f = self._series_facts(series_id)
        errors: list[str] = []
        md = media = None
        try:
            md = self._find_mangadex(f)
        except Exception as exc:
            errors.append(f"MangaDex: {exc}")
        try:
            media = self._find_anilist(f, md)
        except Exception as exc:
            errors.append(f"AniList: {exc}")
        parsed = parse_anilist(media) if media else {}
        with self.lib.Session.begin() as session:
            if session.get(Series, series_id) is None:
                return
            extra = session.get(SeriesExtra, series_id) or SeriesExtra(series_id=series_id, manual=False)
            session.add(extra)
            if md is not None or not any(e.startswith("MangaDex") for e in errors):
                extra.mangadex_id = md["id"] if md else (extra.mangadex_id if f["manual"] else None)
            if media is not None or not any(e.startswith("AniList") for e in errors):
                extra.anilist_id = parsed.get("anilist_id") or (extra.anilist_id if f["manual"] else None)
                extra.mal_id = parsed.get("mal_id")
                for key in ("banner_url", "color", "score", "popularity", "favourites", "start_date", "end_date",
                            "volumes"):
                    setattr(extra, key, parsed.get(key))
                for key in ("tags", "characters", "staff", "relations", "links"):
                    setattr(extra, key, parsed.get(key) or [])
            poster = (mangadex_cover(md) if md else None) or parsed.get("anilist_cover")
            if poster or not errors:
                extra.poster_url = poster
            extra.checked_at = utcnow()
            extra.error = "; ".join(errors)[:1000] or None
        self.lib.sidecars.mark(series_id)
        if errors:
            log.warning("Extra metadata for series %s: %s", series_id, "; ".join(errors))

    # ------------------------------------------------------------------ chapter names

    def _refresh_chapter_names(self, series_id: int) -> None:
        with self.lib.Session() as session:
            extra = session.get(SeriesExtra, series_id)
            md_id = extra.mangadex_id if extra else None
        if not md_id:
            return
        items: list[dict[str, Any]] = []
        try:
            offset = 0
            while offset < MAX_FEED:
                page = self._mangadex(f"/manga/{md_id}/feed", [
                    ("translatedLanguage[]", "en"), ("limit", "500"), ("offset", str(offset)),
                    ("order[chapter]", "asc"), *[("contentRating[]", r) for r in _RATINGS]])
                batch = page.get("data") or []
                items.extend(batch)
                offset += len(batch)
                if not batch or offset >= (page.get("total") or 0):
                    break
        except Exception as exc:
            log.warning("MangaDex chapter names for series %s: %s", series_id, exc)
            return
        with self.lib.Session.begin() as session:
            extra = session.get(SeriesExtra, series_id)
            if extra is None:
                return
            extra.chapter_names = parse_feed(items)
            extra.chapters_checked_at = utcnow()
        self.lib.sidecars.mark(series_id)

    # ------------------------------------------------------------------ the user picks

    def set_ids(self, series_id: int, anilist_id: str | None, mangadex_id: str | None) -> None:
        """Use these entries (``None``: none) and never match this series again. Then look them up."""
        anilist_id = (anilist_id or "").strip() or None
        mangadex_id = (mangadex_id or "").strip().lower() or None
        anilist_id = _anilist_id(anilist_id)
        if mangadex_id is not None:
            m = _UUID.search(mangadex_id)
            if not m:
                raise ValueError("That is not a MangaDex link or id")
            mangadex_id = m.group(0)
        with self.lib.Session.begin() as session:
            if session.get(Series, series_id) is None:
                raise KeyError(series_id)
            extra = session.get(SeriesExtra, series_id) or SeriesExtra(series_id=series_id)
            session.add(extra)
            extra.manual, extra.anilist_id, extra.mangadex_id = True, anilist_id, mangadex_id
            extra.checked_at = extra.chapters_checked_at = None
        self.refresh(series_id, force=True)

    def reset(self, series_id: int) -> None:
        """Forget the entries found (or picked) for a series: they are looked up again, automatically."""
        with self.lib.Session.begin() as session:
            extra = session.get(SeriesExtra, series_id)
            if extra is not None:
                session.delete(extra)

    # ------------------------------------------------------------------ images

    def image_url(self, extra: SeriesExtra | None, name: str) -> str | None:
        """The remote URL of a named picture: banner, poster, character-3, staff-0, relation-1."""
        if extra is None:
            return None
        if name == "banner":
            return extra.banner_url
        if name == "poster":
            return extra.poster_url
        kind, _, index = name.partition("-")
        lists = {"character": extra.characters, "staff": extra.staff, "relation": extra.relations}
        if kind not in lists or not index.isdigit():
            return None
        items = lists[kind] or []
        i = int(index)
        return items[i].get("image") if i < len(items) else None

    def image(self, series_id: int, name: str) -> Path | None:
        """A named picture of a series, fetched once and then served from ``<data>/artwork``."""
        with self.lib.Session() as session:
            url = self.image_url(session.get(SeriesExtra, series_id), name)
        if not url:
            return None
        folder = self.art_dir / str(series_id)
        stem = f"{name}-{art_version(url)}"
        cached = next(iter(folder.glob(f"{stem}.*")), None) if folder.exists() else None
        if cached:
            return cached
        http = self.mangadex if "mangadex.org" in url else self.images
        data = http.get(url, headers={"Accept": "image/avif,image/webp,image/*,*/*;q=0.8"}).content
        ext = image_ext(data)  # raises on an HTML error page
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{name}-*"):
            old.unlink(missing_ok=True)  # an older picture under the same name
        path = folder / f"{stem}.{ext}"
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        return path

    def prune_idle(self, max_idle: float | None = None) -> int:
        closed = 0
        for http in (self.anilist, self.mangadex, self.images):
            if hasattr(http, "prune_idle"):
                closed += http.prune_idle(max_idle)
        return closed

    def close(self) -> None:
        for http in (self.anilist, self.mangadex, self.images):
            try:
                http.close()
            except Exception:
                pass


def _anilist_id(value: str | None) -> str | None:
    """An AniList id from an id or a link (https://anilist.co/manga/105398/...)."""
    if value is None:
        return None
    m = re.search(r"anilist\.co/manga/(\d+)", value)
    if m:
        return m.group(1)
    if value.isdigit():
        return value
    raise ValueError("That is not an AniList link or id")


def mangadex_url(mangadex_id: str | None) -> str | None:
    return f"https://mangadex.org/title/{mangadex_id}" if mangadex_id else None


def anilist_url(anilist_id: str | None) -> str | None:
    return f"https://anilist.co/manga/{anilist_id}" if anilist_id else None


def mal_url(mal_id: str | None) -> str | None:
    return f"https://myanimelist.net/manga/{mal_id}" if mal_id else None
