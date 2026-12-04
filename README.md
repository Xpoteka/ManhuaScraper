# ManhuaScraper

A Sonarr-like indexer and downloader for manhua. Manhua rarely have torrents or ready-made CBZ releases, so ManhuaScraper scrapes the chapters itself: you add a series, it indexes the metadata (cover, authors, genres, status) and every chapter, watches for new ones, and downloads the pages into CBZ files that Komga or Kavita can read.

Features:

- Sonarr-style web UI: poster library, series pages with every chapter and its status, search to add series, download queue, history and settings
- Indexes title, cover, authors, artists, genres, status, description and alternative titles
- Downloads chapters as CBZ with a `ComicInfo.xml`, in a folder layout Komga and Kavita read directly
- Monitors series and downloads new chapters automatically (default: every 60 minutes)
- Retries failed downloads, skips premium / early-access chapters until they unlock
- Each site is a plugin, so new sites are one module

## Supported sites

| Key | Site |
| --- | --- |
| `mangahub` | [MangaHub](https://mangahub.io) |
| `asurascans` | [Asura Scans](https://asurascans.com) |

Sites are plugins, see [Adding a site](#adding-a-site).

## Run on TrueNAS SCALE

Every push to `main` builds `ghcr.io/xpoteka/manhuascraper:latest` (amd64 and arm64) with GitHub Actions.

1. Create two datasets, for example `tank/apps/manhuascraper` (holds `config`) and `tank/media/manhua` (the library). In each dataset's permissions, make the `apps` user (568) the owner, or give it modify access.
2. Go to **Apps > Discover Apps > ⋮ > Install via YAML**, name it `manhuascraper` and paste [`deploy/truenas-compose.yaml`](deploy/truenas-compose.yaml), with the two host paths changed to your datasets.
3. Open `http://<truenas-ip>:8787`.

To update, open the app in **Apps** and choose **Update** / redeploy: it pulls the newest `latest` image. If Komga or Kavita runs on the same box, give it the library dataset read-only.

## Run with Docker

```bash
git clone https://github.com/Xpoteka/ManhuaScraper && cd ManhuaScraper
docker compose up -d --build
```

Then open http://localhost:8787. Downloads go to `./library`, the database and settings to `./config`.

## Run with Python

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e .
manhuascraper serve            # web UI on http://localhost:8787
```

## Command line

```bash
manhuascraper sources                                   # list sites
manhuascraper search mangahub "martial peak"            # search a site
manhuascraper info https://mangahub.io/manga/martial-peak   # metadata + chapters
manhuascraper pages -s mangahub martial-peak 1          # page image URLs of chapter 1
manhuascraper add https://asurascans.com/comics/<slug>  # add to the library
manhuascraper list                                      # series in the library
manhuascraper download -s mangahub martial-peak 1-3     # download chapters right now
```

## Library layout

```
library/
  Martial Peak/
    cover.jpg
    Martial Peak - Ch. 0001.cbz
    Martial Peak - Ch. 0001.5.cbz
```

Settings come from environment variables:

| Variable | Default | Meaning |
| --- | --- | --- |
| `MANHUASCRAPER_DATA` | `./data` | Database and app data |
| `MANHUASCRAPER_LIBRARY` | `$MANHUASCRAPER_DATA/library` | Where CBZ files go |
| `MANHUASCRAPER_PORT` | `8787` | Web UI port |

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

## Development

```bash
pip install -e ".[dev]"
pytest
```

Parser tests use trimmed real responses in `tests/fixtures/`. When a site changes, capture a new response there and fix the parser in `manhuascraper/sources/`.

## Disclaimer

Only download content you have the right to access. Respect the sites' terms and keep rate limits reasonable.
