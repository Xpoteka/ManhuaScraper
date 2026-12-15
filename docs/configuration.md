# Configuration

## Environment variables

Set these on the container or in your shell. They are read at start-up.

| Variable | Default (Python) | Default (Docker image) | Meaning |
| --- | --- | --- | --- |
| `MANHUASCRAPER_DATA` | `./data` | `/config` | Folder for the database and `settings.json`. Created if missing. |
| `MANHUASCRAPER_LIBRARY` | `$MANHUASCRAPER_DATA/library` | `/library` | Where series folders and CBZ files go. More folders can be added in **Settings › Root folders** (4.8.0, see below). |
| `MANHUASCRAPER_LATEST` | not set | not set | Separate folder for series added from the sites' latest releases (4.4.0). Not set: they go into the library (4.6.0). See [Latest releases](latest-releases.md). |
| `MANHUASCRAPER_HOST` | `0.0.0.0` | `0.0.0.0` | Address the web server binds to. Use `127.0.0.1` to allow local access only. |
| `MANHUASCRAPER_PORT` | `8787` | `8787` | Web UI and API port. |
| `MANHUASCRAPER_INDEXER` | `mangaupdates` | `mangaupdates` | Metadata indexer plugin. |
| `MANHUASCRAPER_PORNHWADB_API_KEY` | none | none | Your PornhwaDB API key, if you would rather not keep it in `settings.json`. A key saved in Settings wins. See [PornhwaDB for 18+ series](metadata-and-sites.md#pornhwadb-for-18-series-430). |
| `MANHUASCRAPER_AUTH` | `forms` | `forms` | `forms`: the web UI asks for a login. `external`: a reverse proxy in front already does, so ManhuaScraper asks nothing. See [Login and API key](security.md). |
| `TZ` | system | `UTC` | Time zone for log timestamps. Times in the database are stored in UTC. |

`manhuascraper serve --host ... --port ...` overrides the last two.

## Root folders (4.8.0)

Like Sonarr's root folders: **Settings › Root folders** lists the library and any other folder series are downloaded into, with how many series each holds and its free space. **Add root folder** opens a list of the folders mounted into the container: open one, then *Add this folder*. A root folder must be writable and must not sit inside another (or hold one). New series go into the *default* one, or the one picked in the Add dialog; **Move** on a series page moves its folder (chapter files, cover, `manhua.json`) to another root folder. A root folder can be removed once no series is in it; nothing on disk is deleted.

The app can't mount folders itself: add the folder as a volume in the app's YAML first (writable, for example `- /mnt/HDDs/Media/manga2:/manga2`), restart, then pick `/manga2`. A folder it doesn't see gets an answer with that line. Root folders are kept in `settings.json` (`root_folders`, `default_root`); stored paths of series in them start with `@root<id>/`. Point ManhuaReader (or Komga, Kavita) at each root folder too.

API: `GET/POST /api/rootfolders`, `DELETE /api/rootfolders/{id}`, `PUT /api/rootfolders/default`, `GET /api/rootfolders/browse?path=`, `PUT /api/series/{id}/root-folder`, and `root_folder` on `POST /api/series`.

## Settings in the web UI

**Settings** in the UI (or `PUT /api/settings`) changes these. The login and API key are in **Settings › Security** instead (see [Login and API key](security.md)). They are saved to `settings.json` in the data folder and take effect right away.

| Setting | Default | Meaning |
| --- | --- | --- |
| `check_interval_minutes` | `60` | How often monitored series are checked for new chapters. Minimum 5. The first check runs one minute after start-up. |
| `retry_failed` | `true` | Retry a chapter whose download failed. |
| `max_retries` | `3` | Attempts per chapter before it is marked failed. Retry *n* waits 5 × *n* minutes. |
| `source_order` | `["mangahub", "asurascans"]` | Sites to download from, best first. Sites not listed come after, A to Z. A series or chapter can prefer another site. |
| `disabled_sources` | `[]` | Sites never searched or downloaded from. |
| `metadata_refresh_hours` | `24` | How often metadata is re-read from MangaUpdates, and how often a series is searched again on sites where it was not found. |
| `fallback_indexers` | `["mangadex", "pornhwadb"]` | Indexers tried for series MangaUpdates does not list (Settings, *Also look on MangaDex* and *Also look on PornhwaDB*). `[]` turns the fallback off. PornhwaDB is only asked about 18+ series, and only once it has a key. An install from before 4.3.0 keeps its list: saving a first PornhwaDB key adds it. |
| `indexer_api_keys` | `{}` | API keys of the indexers that need one: `{"pornhwadb": "pwdb_..."}`. Write-only through the API: `GET /api/settings` never returns it. |
| `use_free_sites` | `true` | Start a chapter from the next site that has it when its first site is busy (4.9.0). |
| `one_site_per_series` | `true` | Download every chapter of a series from the site it was downloaded from so far; other series use other sites at the same time (4.9.0). |
| `download_limits` | each site's defaults | Per site download speed (Settings, *Download speed*). See [Download speed](#download-speed). |
| `latest_enabled`, `latest_interval_minutes`, `latest_skip_sources`, `latest_include_adult`, `latest_kinds`, `latest_bulk_limit`, `latest_backfill`, `latest_into_library`, `latest_min_free_gb` | off, `60`, `[]`, on, `[]` (all), `5`, off, off, `2000` | Latest releases; see [Latest releases](latest-releases.md). |
| `import_lists_interval_hours` | `6` | How often every import list is read again for new series. Minimum 1. See [Import lists](import-lists.md). |
| `show_adult` | `true` | Show 18+ series, covers, search results and the 18+ sites. `false` hides them everywhere (downloads keep running). See [18+ content](adult-content.md). |
| `adult_button` | `true` | Show the 18+ button in the header. `false` hides it; three quick taps on the logo still switch `show_adult` (4.10.0). |

`settings.json` looks like this, and you may edit it while the app is stopped:

```json
{
  "check_interval_minutes": 60,
  "retry_failed": true,
  "max_retries": 3,
  "source_order": ["mangahub", "asurascans"],
  "disabled_sources": [],
  "metadata_refresh_hours": 24,
  "fallback_indexers": ["mangadex", "pornhwadb"],
  "indexer_api_keys": {"pornhwadb": "pwdb_..."},
  "download_limits": {"mangahub": {"pages": 8}},
  "import_lists_interval_hours": 6,
  "show_adult": true
}
```

## Files in the data folder

| File | What it is |
| --- | --- |
| `manhuascraper.db` | SQLite database (series, site links, chapters and where each site has them, download states, history, import lists and their entries). Runs in WAL mode, so you may also see `-wal` and `-shm` files next to it. |
| `settings.json` | The settings above, your PornhwaDB API key included when you saved one: keep the file private. |
| `auth.json` | The login (user name and password hash), the API key and the cookie secret (see [Login and API key](security.md#what-is-stored)). Readable only by the app's user. `manhuascraper auth reset` removes the password from it. |
| `cache/covers/` | Small copies of the covers for the library's lists (4.2.0), made when first asked for. Safe to delete: they are made again. No need to back it up. |
| `manhuascraper.db.pre-0.4.bak` | Copy of a 0.3 database, made once by the upgrade to 0.4. Delete it when you're happy with 0.4. |

## Download speed

Every site has three download limits, set in **Settings > Download speed**:

| Limit | Default | Range | Meaning |
| --- | --- | --- | --- |
| Chapters at once | 5 | 1 to 10 | Chapters downloading from this site at the same time. |
| Pages at once | 6 | 1 to 16 | Page images fetched at the same time within one chapter. |
| Images per second | 20 | 0.5 to 50 | Page images per second from this site, all chapters together. |

MangaDex, WEBTOON and Manhwa18.com have lower defaults of their own. Only limits that differ from a site's defaults are saved, so better defaults in a later version still apply.

When a chapter's first site has no free slot, it starts from the next site that has it and a free slot (**Settings > Downloads > Use other sites when one is busy**, `use_free_sites`, on by default). Chapters pinned to a site wait for that site. With **Keep each series on one site** (`one_site_per_series`, on by default) a series waits for its own site (the one most of its chapters came from), so only different series spread over the free sites. A download's page list goes ahead of the library check and the feeds on the same site.

*Images per second* is the real limit on how hard a site is hit; the other two only help reach it (with slow image servers, more at once keeps the rate up). Each site also has a small connection pool (chapters × pages), so connections are kept alive and reused.

When a site answers *429 Too Many Requests* or *503*, every request to that site pauses (for the time the site asks, or 1, 2, 4 s), and **System** shows how often it happened. If you see that often, lower *Images per second*.

When a site's bot protection (Cloudflare, DDoS-Guard) turns a request away with *403*, the site is **blocking** us, which is not the same as a missing series (4.11.0). Every request to that site pauses for 30 s, then 1, 2, 4 … up to 10 minutes if it keeps blocking, and the site runs at half its speed for each block (down to an eighth) until 50 requests in a row go through, then speeds up again step by step. **System** shows how often each site blocked us, and the error reads *Blocked by &lt;site&gt; (HTTP 403, bot protection)*. Chapters that site can't give come from the other sites in your download order meanwhile. A 403 without those signs (a file store answering *Access Denied* for a missing file) stays an ordinary error.

The download threads are the sum of every enabled site's *Chapters at once* (at most 32). A chapter is downloaded from its first site in the preferred order; when that site is busy, chapters for other sites go first, so one site never holds up another. The **Queue** page shows every chapter downloading, the chapters per hour and MB/s of the last 10 minutes, and how long the queue will take at that speed.

Changes apply right away, without a restart.

## Rate limits

Apart from page images, each site has its own request rate limit for its site or API (2 requests per second for MangaHub and Asura Scans, 1 per second for MangaUpdates), shared by searching, monitoring and finding a chapter's pages. These are part of each site's plugin (`rate_limit` in [Writing a source](writing-a-source.md)) and are not user settings.
