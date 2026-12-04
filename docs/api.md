# HTTP API

The web UI only uses this JSON API, so anything the UI does can be scripted. All paths start with `/api`. Interactive docs generated from the code are at `http://<host>:8787/docs` (Swagger UI) and `/redoc`.

There is no authentication. Times are ISO 8601 in UTC. Errors return `{"detail": "..."}` with status 400 (bad input), 404 (unknown series or source), 422 (malformed body) or 502 (the site failed or answered something unexpected).

## Sources and search

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/sources` | Installed sites: `[{"key", "name", "url", "lang"}]` |
| `GET` | `/api/search?source=<key>&q=<text>&page=1` | Search a site. An empty `q` lists popular series. A full URL as `q` looks up that series on whichever site it belongs to. Returns `[{"source", "series_id", "title", "cover_url", "url", "library_id"}]`; `library_id` is set when the series is already in the library. |

## Series

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/series` | All series, sorted by title, with counts: `chapter_count`, `downloaded_count`, `queued_count`, `failed_count`, `locked_count`, `latest_chapter_at`. |
| `POST` | `/api/series` | Add a series. Body `{"source": "mangahub", "series_id": "martial-peak", "monitor": "all"}`; `monitor` is `all` (default), `future` or `none`. Returns `201 {"id": 1}`. Adding a series that is already there returns its id. |
| `GET` | `/api/series/{id}` | Series details and `chapters`, newest first. |
| `PATCH` | `/api/series/{id}` | Change `{"monitored": true}`. Returns the series. |
| `DELETE` | `/api/series/{id}?delete_files=false` | Remove a series. With `delete_files=true` it also deletes the files it downloaded (see [Removing a series](usage.md#removing-a-series)). Returns 204. |
| `POST` | `/api/series/{id}/refresh` | Check the site now. Returns `{"new_chapters": 2}`. |
| `POST` | `/api/series/{id}/download-missing` | Queue every `missing` and `failed` chapter. Returns `{"queued": 5}`. |
| `GET` | `/api/series/{id}/cover` | The saved cover image, or a redirect to the site's cover until it is saved. |

A series looks like this:

```json
{
  "id": 1, "source": "mangahub", "source_id": "martial-peak",
  "title": "Martial Peak", "url": "https://mangahub.io/manga/martial-peak",
  "cover": "/api/series/1/cover", "description": "...",
  "authors": ["Momo"], "artists": ["Pikapi"], "genres": ["Action"], "alt_titles": ["武炼巅峰"],
  "status": "ongoing", "monitored": true, "folder": "Martial Peak",
  "added_at": "2026-12-04T10:00:00", "last_checked_at": "2026-12-04T11:00:00"
}
```

`status` is one of `ongoing`, `completed`, `hiatus`, `cancelled`, `unknown`.

A chapter:

```json
{
  "id": 42, "number": 1.5, "title": "Extra", "url": "https://...",
  "published_at": "2020-01-01T00:00:00", "locked": false,
  "state": "downloaded", "file_path": "Martial Peak/Martial Peak - Ch. 0001.5.cbz",
  "page_count": 31, "error": null
}
```

`state` is one of `missing`, `queued`, `downloading`, `downloaded`, `failed`, `skipped` (see [Chapter states](usage.md#chapter-states)). `file_path` is relative to the library folder.

## Queue and history

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/chapters/queue` | `{"ids": [1, 2], "queue": true}` queues chapters (also re-downloads downloaded ones); `"queue": false` un-queues them. Locked chapters are ignored. Returns `{"changed": 2}`. |
| `GET` | `/api/queue` | `{"current", "total", "items", "failed"}`: the chapter downloading now (`chapter_id`, `series_title`, `chapter_name`, `done`, `total` pages), the number queued, the first 500 queued chapters in order, and the last 100 failed ones. Items carry `series_id` and `series_title`. |
| `GET` | `/api/wanted?kind=missing&page=1&page_size=50&monitored_only=true` | Chapters not downloaded yet (`kind=missing`) or failed after every retry (`kind=failed`), across the library, newest release first. Locked chapters are left out; `monitored_only=false` includes unmonitored series. `page_size` up to 500. Returns `{"total", "page", "page_size", "items"}`; items are chapters with `series_id` and `series_title`. |
| `GET` | `/api/history?limit=100&series_id=` | Activity, newest first (`limit` up to 1000): `[{"id", "at", "level", "kind", "series_id", "message"}]`. `kind` is `added`, `refreshed`, `downloaded`, `failed` or `deleted`; `level` is `info`, `success`, `warning` or `error`. |

## System

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/status` | `{"version", "last_check", "next_check", "downloading"}`. Used by the container health check. |
| `POST` | `/api/system/check-now` | Check all monitored series now. |
| `GET` | `/api/settings` | Settings plus `library_dir` and `data_dir`. |
| `PUT` | `/api/settings` | Change any of `check_interval_minutes` (≥ 5), `retry_failed`, `max_retries`. See [Configuration](configuration.md). |

## Examples

```bash
# Add a series and download everything
curl -X POST localhost:8787/api/series -H 'content-type: application/json' \
  -d '{"source": "mangahub", "series_id": "martial-peak", "monitor": "all"}'

# What is downloading?
curl -s localhost:8787/api/queue | jq '.current, .total'

# Check every hour at :05 from cron instead of the built-in interval
5 * * * * curl -fsX POST localhost:8787/api/system/check-now
```
