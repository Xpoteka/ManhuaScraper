# Writing a source (site plugin)

Each site ManhuaScraper can scrape is a **source**: one Python class that turns a site's API or HTML into a few plain data classes. The database, queue, downloader, monitor and UI only ever see those data classes, so adding a site never means touching anything else.

A source can live in this repository (built-in) or in its own Python package that registers through an entry point, so you can add a site without forking.

## 1. Look at the site first

Before writing code, open the site in a browser with the developer tools' **Network** tab and find out:

- **Is there a JSON API?** Many modern sites load their data from one (`/api/...`, `/graphql`). An API is far more stable than HTML. The built-in [Asura Scans](../manhuascraper/sources/asurascans.py) source uses `api.asurascans.com` even though the website itself is behind a Cloudflare challenge; [MangaHub](../manhuascraper/sources/mangahub.py) uses its GraphQL endpoint.
- **How are series identified?** Pick a stable id: usually the slug in the URL. Watch out for random parts (Asura adds `-a1b2c3d4` to links, which the source strips).
- **Where are the page images?** In the chapter's JSON, in `<img>` tags, or in a script variable. Note any headers the image server needs (almost always `Referer`).
- **Locked chapters?** Premium, coin or early-access chapters must be reported as `locked=True` so they are skipped instead of failing.

## 2. The data classes

All in `manhuascraper.sources` (defined in [`sources/base.py`](../manhuascraper/sources/base.py)):

| Class | Fields | Returned by |
| --- | --- | --- |
| `SeriesSummary` | `source`, `series_id`, `title`, `cover_url`, `url` | `search()` |
| `SeriesDetails` | `source`, `series_id`, `title`, `url`, `cover_url`, `description`, `authors`, `artists`, `genres`, `alt_titles`, `status`, `chapters` | `get_series()` |
| `ChapterInfo` | `source`, `series_id`, `chapter_id`, `number`, `title`, `published_at`, `url`, `locked` | in `SeriesDetails.chapters` |
| `PageInfo` | `index`, `url`, `headers`, `tiles` | `get_pages()` |
| `TileLayout` | `cols`, `rows`, `order` | in `PageInfo.tiles` for scrambled images |
| `SeriesStatus` | `ONGOING`, `COMPLETED`, `HIATUS`, `CANCELLED`, `UNKNOWN`; `SeriesStatus.parse("On going")` maps common words | |

Rules that matter:

- `source` is always your class's `key`.
- `series_id` and `chapter_id` must be **stable**: the database matches chapters by `chapter_id` on every check. If they change, chapters show up as new and download again. Using the chapter number as a string (`"12"`, `"12.5"`) works well when the site has no ids of its own.
- `number` is a float. Half chapters are `12.5`. It decides the order and the file name.
- Return chapters sorted by `number`, oldest first.
- `published_at` should be timezone-aware (UTC) or `None`.
- `cover_url` and page URLs must be absolute.

## 3. The class

```python
# manhuascraper/sources/mysite.py
from __future__ import annotations

import urllib.parse
from datetime import datetime

from . import register
from .base import (
    ChapterInfo, PageInfo, SeriesDetails, SeriesStatus, SeriesSummary, Source, SourceError,
)


@register
class MySite(Source):
    key = "mysite"                      # unique, lowercase; stored in the database, never change it
    name = "My Site"                    # shown in the UI
    base_url = "https://mysite.example"
    lang = "en"
    rate_limit = 1.0                    # max requests per second for this site
    adult = False                       # True for an 18+ site: only searched for 18+ series, hidden with them
    # Optional download defaults (users can change them in Settings):
    # download_chapters = 3             # chapters at the same time
    # download_pages = 4                # page images at the same time per chapter
    # image_rate_limit = 10.0           # page images per second (often a CDN)

    def search(self, query: str, page: int = 1) -> list[SeriesSummary]:
        """Search the site. An empty query should return popular series."""
        data = self.http.get(f"{self.base_url}/api/search", params={"q": query, "page": page}).json()
        return [
            SeriesSummary(self.key, item["slug"], item["title"], item.get("cover"),
                          f"{self.base_url}/series/{item['slug']}")
            for item in data["results"]
        ]

    def get_series(self, series_id: str) -> SeriesDetails:
        """Metadata and the complete chapter list. Called on add and on every check."""
        data = self.http.get(f"{self.base_url}/api/series/{series_id}").json()
        if not data:
            raise SourceError(f"Series not found on My Site: {series_id}")
        chapters = [
            ChapterInfo(
                source=self.key,
                series_id=series_id,
                chapter_id=f"{float(c['number']):g}",
                number=float(c["number"]),
                title=c.get("title") or None,
                published_at=datetime.fromisoformat(c["date"]) if c.get("date") else None,
                url=f"{self.base_url}/series/{series_id}/{c['number']}",
                locked=bool(c.get("premium")),
            )
            for c in data["chapters"]
        ]
        chapters.sort(key=lambda c: c.number)
        return SeriesDetails(
            source=self.key,
            series_id=series_id,
            title=data["title"],
            url=f"{self.base_url}/series/{series_id}",
            cover_url=data.get("cover"),
            description=data.get("description"),
            authors=data.get("authors", []),
            artists=data.get("artists", []),
            genres=data.get("genres", []),
            alt_titles=data.get("alt_titles", []),
            status=SeriesStatus.parse(data.get("status")),
            chapters=chapters,
        )

    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]:
        """Every page image of one chapter, in reading order."""
        data = self.http.get(f"{self.base_url}/api/chapter/{chapter.series_id}/{chapter.chapter_id}").json()
        urls = data.get("images") or []
        if not urls:
            raise SourceError(f"No pages for chapter {chapter.number_str}")
        headers = {"Referer": f"{self.base_url}/"}  # most image CDNs check this
        return [PageInfo(index=i, url=u, headers=headers) for i, u in enumerate(urls)]

    def series_id_from_url(self, url: str) -> str | None:
        """Optional: lets users paste a link into search. Return None for other sites' links."""
        parsed = urllib.parse.urlparse(url)
        if parsed.hostname not in ("mysite.example", "www.mysite.example"):
            return None
        parts = parsed.path.strip("/").split("/")
        return parts[1] if len(parts) >= 2 and parts[0] == "series" else None
```

Search matters more since 0.4: ManhuaScraper finds a series on your site by searching it with the MangaUpdates title and alternative titles, and links the result whose title matches. Make `search()` return the site's own title for each result.

If your chapter links don't end in `chapter-12`, `chapter/12` or `chapter_12.5`, also override `chapter_from_url(url) -> (series_id, number) | None`, so users can paste a chapter link to fix a wrong chapter.

For a built-in source, add the module to the import in `_load()` in [`sources/__init__.py`](../manhuascraper/sources/__init__.py):

```python
from . import asurascans, mangahub, mysite  # noqa: F401
```

Then check it from the command line, which prints exactly what the app will store:

```bash
manhuascraper search mysite "tower"
manhuascraper info -s mysite some-slug
manhuascraper pages -s mysite some-slug 1
manhuascraper download -s mysite some-slug 1     # writes a real CBZ
```

## 4. HTML sites

If there is no API, parse the HTML with [selectolax](https://github.com/rushter/selectolax) (already a dependency, and fast):

```python
from selectolax.lexbor import LexborHTMLParser as HTMLParser

html = HTMLParser(self.http.get(f"{self.base_url}/series/{series_id}").text)
title = html.css_first("h1").text(strip=True)
chapters = [(a.attributes["href"], a.text(strip=True)) for a in html.css("ul.chapters a")]
pages = [img.attributes.get("data-src") or img.attributes["src"] for img in html.css(".reader img")]
```

Keep the parsing in methods that take the HTML or JSON as input (like `parse_series()` and `parse_pages()` in the built-in sources), so tests can feed them saved responses.

## 5. The HTTP client

Requests carry Chrome's TLS fingerprint by default, which most sites expect. A few sites do the opposite: they send browser look-alikes to a browser check and let through programs that say who they are. For those set `impersonate = None` and `user_agent = f"ManhuaScraper/{__version__}"` on the class (see `pornhwareader.py`). Never try to get past a browser check itself.

`self.http` is a [`HttpClient`](../manhuascraper/sources/http.py) made for your source, using your `rate_limit`:

- `self.http.get(url, params=..., headers=...)` and `self.http.post(url, json=...)` return a response with `.json()`, `.text`, `.content` and `.status_code`.
- Requests carry a real Chrome TLS fingerprint (curl_cffi), which gets past most Cloudflare "bot fight" checks. It does **not** solve interactive challenges; look for an API instead.
- Status 429 and 5xx are retried with backoff (respecting `Retry-After`); other 4xx raise `HttpError` at once. Pass `check=False` to get the response anyway.
- A 403 from a bot wall (Cloudflare's challenge or block page, `cf-mitigated`, DDoS-Guard) pauses and slows down the whole client, is retried, and then raises `HttpError` with `blocked=True`. When your site answers 403 for a missing item, check `exc.status == 403 and not exc.blocked`, so a block is never taken for "not found".
- Cookies persist for the life of the source: `self.http.cookie(name)` and `self.http.set_cookie(name, value, domain)`.
- One instance of your source is shared by the web UI, the monitor and the download worker, and its requests take turns. Keep per-instance state (tokens, keys) thread-safe or cheap to recreate.

Raise `SourceError` with a clear message when the site answers something you can't use. The message is shown to the user in the queue and History.

## 6. Scrambled images

Some sites cut each page into a grid of tiles and shuffle them. Return the layout and the downloader rebuilds the image:

```python
PageInfo(index=i, url=url, headers=headers, tiles=TileLayout(cols=4, rows=5, order=[...]))
```

`order[i]` is the position (row-major, 0-based) where tile `i` of the downloaded image belongs.

## 7. Tests

The tests never touch the network: they feed **recorded real responses** to the parser. For a new source:

1. Save a real response for a series, its chapters and one chapter's pages to `tests/fixtures/mysite_*.json` (or `.html`). Trim long lists to a few items, but keep the real structure and odd cases (half chapters, a locked chapter, missing fields).
2. Write a test with a fake `http` object that serves those files, like `FakeHttp` in [`tests/test_sources_fixtures.py`](../tests/test_sources_fixtures.py):

```python
def test_mysite_full_flow():
    src = MySite(http=FakeHttp({
        "/api/series/some-slug": load("mysite_series.json"),
        "/api/chapter/some-slug/1": load("mysite_chapter.json"),
    }))
    d = src.get_series("some-slug")
    assert d.title == "Some Title" and d.status is SeriesStatus.ONGOING
    assert [c.number for c in d.chapters][:3] == [1.0, 1.5, 2.0]
    assert any(c.locked for c in d.chapters)
    pages = src.get_pages(d.chapters[0])
    assert pages[0].url.startswith("https://") and pages[0].headers["Referer"]
```

3. Test `series_id_from_url` and `chapter_from_url` with real links, including ones from other sites (must return `None`).

When a site changes and breaks, capture a new response, replace the fixture, and fix the parser until the test passes.

## 8. Shipping a source as its own package

You don't need to change this repository. Make a package that depends on `manhuascraper` and declares an entry point in the `manhuascraper.sources` group:

```toml
# pyproject.toml of your package
[project]
name = "manhuascraper-mysite"
dependencies = ["manhuascraper"]

[project.entry-points."manhuascraper.sources"]
mysite = "manhuascraper_mysite:MySite"
```

```python
# manhuascraper_mysite/__init__.py
from manhuascraper.sources import Source  # plus the data classes you use

class MySite(Source):
    key = "mysite"
    ...
```

The class doesn't need `@register`; the entry point registers it. A plugin that fails to import is logged and skipped, so it can't take the app down.

Install it next to ManhuaScraper (`pip install manhuascraper-mysite`). For Docker, build a small image on top:

```dockerfile
FROM ghcr.io/xpoteka/manhuascraper:latest
RUN pip install manhuascraper-mysite
```

## Checklist

- [ ] `key` is unique and final.
- [ ] Ids are stable between checks; chapters sorted by `number`.
- [ ] Locked chapters are `locked=True`.
- [ ] Page and cover URLs are absolute; image headers (`Referer`) set.
- [ ] `rate_limit` is polite (1 to 2 requests per second).
- [ ] `SourceError` with a useful message for "not found" and "no pages".
- [ ] Tests with recorded fixtures pass: `pytest tests/`.
- [ ] Added to the **Supported sites** table in the README.
