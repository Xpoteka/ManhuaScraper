# Configuration

## Environment variables

Set these on the container or in your shell. They are read at start-up.

| Variable | Default (Python) | Default (Docker image) | Meaning |
| --- | --- | --- | --- |
| `MANHUASCRAPER_DATA` | `./data` | `/config` | Folder for the database and `settings.json`. Created if missing. |
| `MANHUASCRAPER_LIBRARY` | `$MANHUASCRAPER_DATA/library` | `/library` | Where series folders and CBZ files go. |
| `MANHUASCRAPER_HOST` | `0.0.0.0` | `0.0.0.0` | Address the web server binds to. Use `127.0.0.1` to allow local access only. |
| `MANHUASCRAPER_PORT` | `8787` | `8787` | Web UI and API port. |
| `TZ` | system | `UTC` | Time zone for log timestamps. Times in the database are stored in UTC. |

`manhuascraper serve --host ... --port ...` overrides the last two.

## Settings in the web UI

**Settings** in the UI (or `PUT /api/settings`) changes these. They are saved to `settings.json` in the data folder and take effect right away.

| Setting | Default | Meaning |
| --- | --- | --- |
| `check_interval_minutes` | `60` | How often monitored series are checked for new chapters. Minimum 5. The first check runs one minute after start-up. |
| `retry_failed` | `true` | Retry a chapter whose download failed. |
| `max_retries` | `3` | Attempts per chapter before it is marked failed. Retry *n* waits 5 × *n* minutes. |

`settings.json` looks like this, and you may edit it while the app is stopped:

```json
{
  "check_interval_minutes": 60,
  "retry_failed": true,
  "max_retries": 3
}
```

## Files in the data folder

| File | What it is |
| --- | --- |
| `manhuascraper.db` | SQLite database (series, chapters, download states, history). Runs in WAL mode, so you may also see `-wal` and `-shm` files next to it. |
| `settings.json` | The settings above. |

## Rate limits

Each site has its own request rate limit (2 requests per second for MangaHub and Asura Scans), shared by searching, monitoring and downloading. Chapters download one at a time. These limits are part of each site's plugin (`rate_limit` in [Writing a source](writing-a-source.md)) and are not user settings, to keep the load on the sites reasonable.
