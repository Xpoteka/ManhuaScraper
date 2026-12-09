# Development

## Setup

```bash
git clone https://github.com/Xpoteka/ManhuaScraper && cd ManhuaScraper
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
MANHUASCRAPER_DATA=./data manhuascraper serve   # http://localhost:8787
```

Python 3.11 or newer. CI runs 3.12.

## Layout

| Path | What it is |
| --- | --- |
| `manhuascraper/sources/` | Site plugins. `base.py` has the interface and data classes, `http.py` the rate-limited HTTP client, `__init__.py` the registry. See [Writing a source](writing-a-source.md). |
| `manhuascraper/indexers/` | Metadata indexer plugins (MangaUpdates, and MangaDex as the fallback). Same pattern as the sources. |
| `manhuascraper/db.py` | SQLAlchemy models: `Series` (indexer metadata), `SeriesSource` (the series on one site), `Chapter` (one per number), `ChapterRelease` (a chapter on one site), `Event`. |
| `manhuascraper/migrations.py` | Database upgrades, keyed on `PRAGMA user_version` (0.3 to 0.4 splits series and chapters per site). |
| `manhuascraper/lists/` | Import list providers (AniList, MyAnimeList, MangaUpdates, Kitsu, MangaDex). Same plugin pattern; entry point group `manhuascraper.lists`. |
| `manhuascraper/importlists.py` | `ImportLists`: reading lists, matching their entries, adding series, the sync schedule. |
| `manhuascraper/forecast.py` | Release rhythm, next-chapter estimates, delayed and hiatus detection, the calendar. |
| `manhuascraper/stats.py` | The numbers behind the Statistics page. |
| `manhuascraper/librarylist.py` | `LibraryList`: the library list of `/api/series` and `/api/filters`, built once and kept (as dicts, JSON and gzip) until SQLite's `PRAGMA data_version` says the database changed. |
| `manhuascraper/thumbs.py` | Small copies of the covers (`/api/series/{id}/cover?w=`), kept under `<data>/cache/covers`. |
| `manhuascraper/auth.py` | The one login: password hashing, signed session cookies, the API key, wrong-password lockout, the 2.x accounts kept from 3.0.0. Stored in `auth.json`. |
| `manhuascraper/sidecar.py` | `manhua.json` in every series folder (ids, titles, 18+, chapter files): built from the database, written atomically and only when changed, by a background sweep and after downloads. ManhuaScraper has no reading API: reader apps read the folder. |
| `manhuascraper/webhook.py` | The generic webhook called after each download (Settings › Reader apps). |
| `manhuascraper/matching.py` | Title normalization and fuzzy matching (indexer to sites). |
| `manhuascraper/downloader.py` | Pages to CBZ: file names, image checks, tile unscrambling, `ComicInfo.xml`. |
| `manhuascraper/service.py` | `Library`: adding, matching, merging the sites' chapter lists, manual fixes, the download queue with site fallback, retries, and the monitor thread. |
| `manhuascraper/web.py` | FastAPI app: the [HTTP API](api.md), the login middleware and the static UI. |
| `manhuascraper/static/` | The web UI: plain HTML, CSS and JavaScript, no build step. See [Web UI](ui.md#for-developers). |
| `manhuascraper/cli.py` | The `manhuascraper` command (Typer). |
| `deploy/` | TrueNAS install YAML. |

New tables are created with `create_all()` on start-up, and so are new indexes on tables that already exist (`db._create_missing_indexes`; declare them in the model's `__table_args__`). Changing an existing table needs a step in `migrations.py` and a bump of `db.SCHEMA_VERSION`, with a test that upgrades a database of the previous version (see `tests/test_migration.py` and `tests/fixtures/schema_v0.sql`).

## Tests

```bash
pytest                                       # everything, about a minute (most of it the browser tests)
pytest tests/test_service.py -k retry        # one area
pytest --cov=manhuascraper --cov-report=term-missing
```

Nothing touches the network. The pieces:

| File | Covers |
| --- | --- |
| `tests/conftest.py` | `DemoSite` and `DemoSite2`, fake sources whose chapter lists, locked chapters and failures tests can change; `DemoIndexer`, a fake MangaUpdates; `library` fixture (a `Library` in a temp folder, no background threads, real sites switched off); `drain()` runs the queue. |
| `test_sources_fixtures.py` | Both sites against **recorded real responses** in `tests/fixtures/`. |
| `test_adult.py` | 18+ content: which genres and MangaDex ratings make a series 18+, the hand override surviving refreshes, the upgrade tagging existing series, and *Show 18+ content* hiding 18+ series and sites from every list, page, cover, search, the calendar and statistics while downloads go on. |
| `test_adult_sources.py` | Manga18fx, Manhwa18.cc, Hentai20, Hentara and Manhwa18.com against recorded real pages and JSON: search (raw uploads and sidebars left out), series details, chapter numbers (324.5 from `chapter-3245-net-99597`), dates, page images, links and errors. |
| `test_comizy.py` | Comizy against recorded real pages and API answers: search without raw uploads, the full chapter list from the API, chapter numbers from names, notices skipped, duplicates, page images, links. |
| `test_mangadex_source.py` | MangaDex as a download site against recorded API answers: the English feed and its paging, external/unavailable/empty chapters left out, one upload per chapter number, at-home page URLs, links. |
| `test_webtoons.py` | WEBTOON against recorded real pages: search without Canvas, the episode API and its fallback to the series page, chapter numbers (specials, seasons that restart at Ep. 1), page images, links. |
| `test_sources_offline.py`, `test_sources_more.py` | Parsing edge cases, MangaHub key refresh and decryption, Asura locks and tiles, the plugin registry and entry points. |
| `test_http.py` | Retries, backoff, `Retry-After`, rate limiting, cookies. |
| `test_downloader.py` | File names, image detection, `ComicInfo.xml`, CBZ writing, covers, no partial files. |
| `test_importlists.py` | Import list syncs: matching, filters, series already in the library, deleted series not coming back, manual matches, the schedule and the API. |
| `test_list_providers.py` | Each list provider against answers saved from the real sites (`tests/fixtures/lists`). |
| `test_service.py` | Monitor modes, the queue, retries, early-access unlocks, monitoring, and that deleting files never touches files ManhuaScraper didn't create. |
| `test_filters.py` | Library filters and the chapter counts behind them (missing vs queued vs unavailable), the same counts on the series page, Wanted and Statistics, and the 1.0.1 retry-place upgrade. |
| `test_custom_filters.py` | The Sonarr-style filter engine (every field type and test), checking custom filters before they are saved, the custom filter API, `/api/series?filter=` and Update Filtered. |
| `test_multisource.py` | Matching on the indexer and sites, merged chapter lists, download order and fallback, manual links and chapter fixes, ignore, delete, merge. |
| `test_migration.py` | Upgrading a 0.3 database keeps series, chapters, states, files and history. |
| `test_indexer.py` | MangaUpdates against recorded responses, status parsing, title matching rules. |
| `test_api.py`, `test_api_indexer.py` | Every endpoint, status codes and the JSON the UI uses. These (like most API tests) build the app with `create_app(library, start_background=False, auth=False)`; `test_auth.py` covers the login. |
| `test_cli.py` | Every CLI command. |
| `test_app.py` | End-to-end runs: add, download, new chapter, delete. |
| `test_stats.py` | `/api/stats`: counts, file sizes and their cache, the activity per day. |
| `test_library_speed.py` | What keeps a big library quick: the library list built once and kept until the database changes, `fields=`, `ETag` and `304`, gzip, the badge counts in `/api/status`, new indexes added to an older database, and the cover copies (`cover?w=`). The browser side (only the rows on screen are drawn) is in `test_ui.py`. |
| `test_ui.py` | Static files and SPA fallback, nav links vs. routes, `/api/wanted`, and Playwright click-throughs at desktop, tablet and phone sizes: every page, the calendar, import lists, download speed, library filters, the custom filter builder, the chapter tabs on the series page, and the login (skipped without `playwright`). |
| `test_auth.py` | Password hashing, sessions and their expiry, tampered cookies, the API key, the removed home-network setting, lockout, the first-run setup, every `/api/auth` endpoint, `MANHUASCRAPER_AUTH=external`, the `auth` CLI. |
| `test_sidecar.py` | `manhua.json` (content, unchanged files left alone, no folder created, deletes), ComicInfo's 18+ rating and MangaDex names, the download webhook and its test button, the content API being gone. |
| `test_fallback_indexer.py` | MangaDex against recorded answers, and series the main indexer does not list. |
| `test_pornhwadb.py` | PornhwaDB against recorded answers: the API as an 18+ indexer (search, other titles, details, every error code, the key never leaving the server, the Test button, 18+ series only, hidden with 18+), and PornhwaDB Reader as a download site (search, series, list pages, uncensored editions, page data, credits pages, links, errors). |
| `test_parallel.py` | Parallel downloads: per-site limits, images per second, pauses on 429/503, the speed numbers. |
| `test_forecast.py` | Release rhythm and estimates, known dates, delayed and hiatus series, `/api/calendar` and the iCal feed. |
| `test_version.py` | The version agrees in `pyproject.toml`, the package and the TrueNAS YAML. |

To test against the live sites, run the CLI (`manhuascraper info ...`, `manhuascraper download ...`) on a machine that can reach them.

## CI and releases

[`.github/workflows/docker.yml`](../.github/workflows/docker.yml) runs on every push and pull request:

1. `pytest` with coverage.
2. Builds the Docker image for amd64 and arm64, and smoke-tests it the way TrueNAS runs it (as user 568 with mounted folders): the health check answers, a new install asks for a login, the setup works, the API key opens the API and the calendar feed, the UI is served and the database is created.
3. On `main`, pushes `ghcr.io/xpoteka/manhuascraper:latest` and `:sha-<commit>`.
4. Release: when the version in `pyproject.toml` has no GitHub Release yet, tags that image `:X.Y.Z`, `:X.Y` and `:stable`, and creates the release `vX.Y.Z` with generated notes and the TrueNAS update steps.

To release a version, bump `version` in `pyproject.toml`, `manhuascraper/__init__.py` (a test checks they agree) and push to `main`. CI does the rest. Pushing a `vX.Y.Z` tag yourself works too.
