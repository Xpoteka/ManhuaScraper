# ManhuaScraper

A Sonarr-like indexer and downloader for manhua. Manhua rarely have torrents or ready-made CBZ releases, so ManhuaScraper scrapes the chapters itself: you add a series, it indexes the metadata (cover, authors, genres, status) and every chapter, watches for new ones, and downloads the pages into CBZ files that Komga or Kavita can read.

> Status: early development. Step 1 (sources and library database) is in place; downloading, monitoring and the web UI are next.

## Supported sites

| Key | Site |
| --- | --- |
| `mangahub` | [MangaHub](https://mangahub.io) |
| `asurascans` | [Asura Scans](https://asurascans.com) |

Sites are plugins, see [Adding a site](#adding-a-site).

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

manhuascraper sources                                   # list sites
manhuascraper search mangahub "martial peak"            # search a site
manhuascraper info https://mangahub.io/manga/martial-peak   # metadata + chapters
manhuascraper pages -s mangahub martial-peak 1          # page image URLs of chapter 1
manhuascraper add https://asurascans.com/comics/<slug>  # add to the library
manhuascraper list                                      # series in the library
```

Settings come from environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MANHUASCRAPER_DATA` | `./data` | Database and app data |
| `MANHUASCRAPER_LIBRARY` | `$MANHUASCRAPER_DATA/library` | Where CBZ files go |

## Adding a site

Every site is one class implementing `manhuascraper.sources.Source`:

```python
from manhuascraper.sources import Source, register, SeriesSummary, SeriesDetails, ChapterInfo, PageInfo

@register
class MySite(Source):
    key = "mysite"
    name = "My Site"
    base_url = "https://mysite.example"
    rate_limit = 1.0  # requests per second

    def search(self, query, page=1) -> list[SeriesSummary]: ...
    def get_series(self, series_id) -> SeriesDetails: ...      # metadata + all chapters
    def get_pages(self, chapter: ChapterInfo) -> list[PageInfo]: ...
    def series_id_from_url(self, url) -> str | None: ...        # optional
```

Built-in sites live in `manhuascraper/sources/`; add the module to the import in `sources/__init__.py`. A site can also ship as a separate package that declares an entry point:

```toml
[project.entry-points."manhuascraper.sources"]
mysite = "my_package.mysite:MySite"
```

`self.http` is a rate-limited client with a browser TLS fingerprint (curl_cffi), which gets through most Cloudflare checks.

## Roadmap

1. Sources and library database ✅
2. Downloader: pages to CBZ with ComicInfo.xml, retries, queue
3. Monitoring: scheduled checks for new chapters
4. Web UI (Sonarr style) and Docker image

## Disclaimer

Only download content you have the right to access. Respect the sites' terms and keep rate limits reasonable.
