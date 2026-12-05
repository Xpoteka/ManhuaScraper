# ManhuaScraper

A Sonarr-like indexer and downloader for manhua. Manhua rarely have torrents or ready-made CBZ releases, so ManhuaScraper scrapes the chapters itself: you add a series from [MangaUpdates](https://www.mangaupdates.com) (the metadata index, like TVDB for Sonarr), it finds the series on every supported site, merges their chapter lists, watches for new chapters, and downloads the pages into CBZ files that Komga or Kavita can read, from the site you prefer and falling back to the others.

Features:

- Sonarr-style web UI for desktop and phone: poster, overview and table library views, series pages with every chapter and its status, search to add series, download queue, history, wanted (missing / failed) chapters, settings, dark and light themes
- Metadata from MangaUpdates: title, cover, authors, artists, genres, type, status, description, alternative titles and the latest chapter number
- One chapter list per series, built from every site; each chapter downloads from your preferred site and falls back to the next
- Fix anything by hand: the MangaUpdates entry, a series' page on each site, or a single chapter (pick another chapter on a site, paste its link, mark a site's copy wrong); manual choices survive refreshes
- Per-chapter actions: download again, delete the file, ignore
- Downloads chapters as CBZ with a `ComicInfo.xml`, in a folder layout Komga and Kavita read directly
- Monitors series and downloads new chapters automatically (default: every 60 minutes)
- Release calendar (month, week, day and agenda views): what came out, known dates (early access ending) and estimates of the next chapter from each series' release rhythm, with a confidence; spots delayed series and hiatuses; iCal feed for your calendar app
- Import lists: adds the series on your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, and keeps checking the list for new ones (default: every 6 hours)
- Retries failed downloads, skips premium / early-access chapters until they unlock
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

The web UI has no login: keep it on your home network.

## Documentation

| Guide | What's in it |
| --- | --- |
| [Installing](docs/install.md) | TrueNAS SCALE, Docker Compose, `docker run`, Python, updates, backups, troubleshooting |
| [Configuration](docs/configuration.md) | Environment variables, settings, files in the data folder |
| [Metadata and sites](docs/metadata-and-sites.md) | MangaUpdates, how series are found on the sites, download order, fixing wrong matches, upgrading from 0.3 |
| [Import lists](docs/import-lists.md) | Adding your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, the schedule, how entries are matched, writing a list provider |
| [Web UI](docs/ui.md) | Every page of the UI: library views, series pages, adding, queue, wanted, settings |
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

The tests run offline in a few seconds, using recorded real responses from the sites in `tests/fixtures/`. See [Development](docs/development.md).

## Disclaimer

Only download content you have the right to access. Respect the sites' terms and keep rate limits reasonable.
