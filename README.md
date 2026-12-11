# ManhuaScraper

A Sonarr-like indexer and downloader for manhua. Manhua rarely have torrents or ready-made CBZ releases, so ManhuaScraper scrapes the chapters itself: you add a series from [MangaUpdates](https://www.mangaupdates.com) (the metadata index, like TVDB for Sonarr), it finds the series on every supported site, merges their chapter lists, watches for new chapters, and downloads the pages into CBZ files that Komga or Kavita can read, from the site you prefer and falling back to the others.

Features:

- Sonarr-style web UI for desktop and phone: poster, overview and table library views, series pages with every chapter and its status, search to add series, download queue, history, wanted (missing / failed) chapters, settings, dark and light themes
- Metadata from MangaUpdates: title, cover, authors, artists, genres, type, status, description, alternative titles and the latest chapter number; MangaDex for series MangaUpdates does not list
- One chapter list per series, built from every site; each chapter downloads from your preferred site and falls back to the next
- Fix anything by hand: the MangaUpdates entry, a series' page on each site, or a single chapter (pick another chapter on a site, paste its link, mark a site's copy wrong); manual choices survive refreshes
- Per-chapter actions: download again, delete the file, ignore
- Downloads chapters as CBZ with a `ComicInfo.xml`, in a folder layout Komga and Kavita read directly
- Monitors series and downloads new chapters automatically (default: every 60 minutes)
- Fast, polite downloads: several chapters and pages at once, with a per-site images-per-second limit and automatic pauses when a site says "too many requests"
- Release calendar (month, week, day and agenda views): what came out, known dates (early access ending) and estimates of the next chapter from each series' release rhythm, with a confidence; spots delayed series and hiatuses; iCal feed for your calendar app
- Latest releases: optionally downloads every new chapter your sites publish, into your library or a separate folder, not only your library's (see [Latest releases](docs/latest-releases.md))
- Import lists: adds the series on your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, and keeps checking the list for new ones (default: every 6 hours)
- Retries failed downloads, skips premium / early-access chapters until they unlock
- Statistics: library size, downloads per day, chapters per state, disk space
- Login with a user name and password (created on the first visit), on every device, also at home; an API key for scripts and the calendar feed
- Read your library in [ManhuaReader](https://github.com/Xpoteka/ManhuaReader) (web, Android, iOS), Komga or Kavita: they read the library folder themselves. A `manhua.json` in each series folder gives them the exact AniList, MyAnimeList, MangaDex and MangaUpdates ids ([Reader apps](docs/reader-apps.md))
- Each site is a plugin, so new sites are one module

## Web UI

<p>
  <img src="docs/screenshots/desktop-library.png" alt="Library on desktop" width="72%">
  <img src="docs/screenshots/mobile-library.png" alt="Library on a phone" width="24%">
</p>

The library, a series with its chapters, the download queue and the wanted list, laid out like Sonarr. On a phone the sidebar becomes a bottom tab bar. See the [Web UI guide](docs/ui.md) for every page.

## Supported sites

| Key | Site | Notes |
| --- | --- | --- |
| `mangahub` | [MangaHub](https://mangahub.io) | GraphQL API |
| `asurascans` | [Asura Scans](https://asurascans.com) | JSON API; premium and early-access chapters are skipped until free |
| `webtoons` | [WEBTOON](https://www.webtoons.com/en/) | Official English Naver Webtoon. Originals only (not Canvas); only free episodes, never Fast Pass |
| `comizy` | [Comizy](https://comizy.io) | Formerly MangaBuddy. Page data and its chapter API; chapters without a number (notices) are skipped |
| `mangadex` | [MangaDex](https://mangadex.org) | Official API, English chapters hosted on MangaDex only (no external or licensed-away chapters) |
| `manga18fx` | [Manga18fx](https://manga18fx.com) | 18+. Korean raw uploads are skipped |
| `manhwa18cc` | [Manhwa18.cc](https://manhwa18.cc) | 18+. Sister site of Manga18fx (same site software, its own image servers) |
| `hentai20` | [Hentai20](https://hentai20.io) | 18+ |
| `hentara` | [Hentara](https://hentara.com) | 18+, many uncensored. The JSON files its app reads |
| `manhwa18com` | [Manhwa18.com](https://manhwa18.com) | 18+, original-quality pages (large, so gentler download defaults) |
| `pornhwareader` | [PornhwaDB Reader](https://pornhwareader.com) | 18+, the reader of PornhwaDB. Uncensored editions are used where a chapter has one |

18+ sites are only searched for series marked 18+, and are hidden with everything else 18+ when *Show 18+ content* is off. See [18+ content](docs/adult-content.md).

Series details come from [MangaUpdates](https://www.mangaupdates.com), with MangaDex and, for 18+ manhwa, [PornhwaDB](https://pornhwadb.com) (with your own free API key) for series it does not list. See [Metadata and sites](docs/metadata-and-sites.md).

Each site is a plugin. To add one, see [Writing a source](docs/writing-a-source.md).

## Quick start

**TrueNAS SCALE.** Create a config and a library dataset owned by the `apps` user (568), then **Apps > Discover Apps > ⋮ > Install via YAML** with [`deploy/truenas-compose.yaml`](deploy/truenas-compose.yaml), your two dataset paths filled in. Open `http://<truenas-ip>:8787`. Step by step: [Installing on TrueNAS](docs/install.md#truenas-scale-2410-or-newer).

**Docker.**

```bash
docker run -d --name manhuascraper -p 8787:8787 \
  -v "$PWD/config:/config" -v "$PWD/manhua:/library" \
  --restart unless-stopped ghcr.io/xpoteka/manhuascraper:latest
```

**Python.**

```bash
pip install -e .            # from a clone of this repository
manhuascraper serve         # http://localhost:8787
```

Then open the web UI, search for a series (or paste its MangaUpdates or site link), pick what to monitor, and add it. Point Komga or Kavita at the library folder.

The first visit asks you to create a login (also the first visit after updating from 0.x). Scripts and calendar apps use the API key from **Settings › Security**. See [Login and API key](docs/security.md).

## Documentation

| Guide | What's in it |
| --- | --- |
| [Installing](docs/install.md) | TrueNAS SCALE, Docker Compose, `docker run`, Python, updates, backups, troubleshooting |
| [Configuration](docs/configuration.md) | Environment variables, settings, files in the data folder |
| [Metadata and sites](docs/metadata-and-sites.md) | MangaUpdates, how series are found on the sites, download order, fixing wrong matches, upgrading from 0.3 |
| [18+ content](docs/adult-content.md) | Which series count as 18+, showing and hiding them, the 18+ download sites |
| [Latest releases](docs/latest-releases.md) | Downloading every new chapter of every site, into the library or its own folder: feeds, matching, what is left out, the free space floor |
| [Import lists](docs/import-lists.md) | Adding your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, the schedule, how entries are matched, writing a list provider |
| [Web UI](docs/ui.md) | Every page of the UI: library views, series pages, adding, queue, wanted, settings |
| [Reader apps](docs/reader-apps.md) | `manhua.json` in each series folder, ComicInfo.xml, the download webhook, ManhuaReader's optional requests and calendar |
| [Login and API key](docs/security.md) | The first-run login, the API key, ManhuaReader, a forgotten password, reverse proxies |
| [Usage](docs/usage.md) | Monitor modes, chapter states, the queue and retries, library layout and `ComicInfo.xml`, Komga / Kavita, deleting, the command line |
| [HTTP API](docs/api.md) | Every endpoint, for scripts and automations |
| [Writing a source](docs/writing-a-source.md) | Adding a new site, as a built-in module or a separate plugin package |
| [Development](docs/development.md) | Code layout, tests, CI and releases |

## Library layout

```
library/
  Martial Peak/
    cover.jpg
    Martial Peak - Ch. 0001.cbz
    Martial Peak - Ch. 0001.5.cbz
```

Each CBZ holds the pages and a `ComicInfo.xml` with the series and chapter metadata. ManhuaScraper never deletes or reuses files it did not create.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The tests run offline in about a minute, using recorded real responses from the sites in `tests/fixtures/`; the browser tests need `pip install playwright` and a Chromium. See [Development](docs/development.md).

## Disclaimer

Only download content you have the right to access. Respect the sites' terms and keep rate limits reasonable.
