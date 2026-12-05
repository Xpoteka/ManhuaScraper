# Configuration

## Environment variables

Set these on the container or in your shell. They are read at start-up.

| Variable | Default (Python) | Default (Docker image) | Meaning |
| --- | --- | --- | --- |
| `MANHUASCRAPER_DATA` | `./data` | `/config` | Folder for the database and `settings.json`. Created if missing. |
| `MANHUASCRAPER_LIBRARY` | `$MANHUASCRAPER_DATA/library` | `/library` | Where series folders and CBZ files go. |
| `MANHUASCRAPER_HOST` | `0.0.0.0` | `0.0.0.0` | Address the web server binds to. Use `127.0.0.1` to allow local access only. |
| `MANHUASCRAPER_PORT` | `8787` | `8787` | Web UI and API port. |
| `MANHUASCRAPER_INDEXER` | `mangaupdates` | `mangaupdates` | Metadata indexer plugin. |
| `TZ` | system | `UTC` | Time zone for log timestamps. Times in the database are stored in UTC. |

`manhuascraper serve --host ... --port ...` overrides the last two.

## Settings in the web UI

**Settings** in the UI (or `PUT /api/settings`) changes these. They are saved to `settings.json` in the data folder and take effect right away.

| Setting | Default | Meaning |
| --- | --- | --- |
| `check_interval_minutes` | `60` | How often monitored series are checked for new chapters. Minimum 5. The first check runs one minute after start-up. |
| `retry_failed` | `true` | Retry a chapter whose download failed. |
| `max_retries` | `3` | Attempts per chapter before it is marked failed. Retry *n* waits 5 × *n* minutes. |
| `source_order` | `["mangahub", "asurascans"]` | Sites to download from, best first. Sites not listed come after, A to Z. A series or chapter can prefer another site. |
| `disabled_sources` | `[]` | Sites never searched or downloaded from. |
| `metadata_refresh_hours` | `24` | How often metadata is re-read from MangaUpdates, and how often a series is searched again on sites where it was not found. |
| `fallback_indexers` | `["mangadex"]` | Indexers tried, in order, for series MangaUpdates does not list. `[]` turns the fallback off (Settings, *Also look on MangaDex*). |

`settings.json` looks like this, and you may edit it while the app is stopped:

```json
{
  "check_interval_minutes": 60,
  "retry_failed": true,
  "max_retries": 3,
  "source_order": ["mangahub", "asurascans"],
  "disabled_sources": [],
  "metadata_refresh_hours": 24,
  "fallback_indexers": ["mangadex"]
}
```

## Files in the data folder

| File | What it is |
| --- | --- |
| `manhuascraper.db` | SQLite database (series, site links, chapters and where each site has them, download states, history). Runs in WAL mode, so you may also see `-wal` and `-shm` files next to it. |
| `settings.json` | The settings above. |
| `manhuascraper.db.pre-0.4.bak` | Copy of a 0.3 database, made once by the upgrade to 0.4. Delete it when you're happy with 0.4. |

## Rate limits

Each site has its own request rate limit (2 requests per second for MangaHub and Asura Scans, 1 per second for MangaUpdates), shared by searching, monitoring and downloading. Chapters download one at a time. These limits are part of each site's plugin (`rate_limit` in [Writing a source](writing-a-source.md)) and are not user settings, to keep the load on the sites reasonable.
