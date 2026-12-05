# HTTP API

The web UI only uses this JSON API, so anything the UI does can be scripted. All paths start with `/api`. Interactive docs generated from the code are at `http://<host>:8787/docs` (Swagger UI) and `/redoc`.

Times are ISO 8601 in UTC. Errors return `{"detail": "..."}` with status 400 (bad input), 401 (no login or API key), 404 (unknown series, chapter or source), 409 (already in the library), 422 (malformed body) or 502 (a site or the indexer failed or answered something unexpected).

## Authentication

Every endpoint needs either the session cookie of a logged-in browser or the API key, sent as the `X-Api-Key` header or the `apikey` query parameter. The key is in **Settings › Security** (or `manhuascraper auth show`). Without either, the API answers `401 {"detail": "...", "setup_required": false}`; `setup_required` is `true` while no login has been created yet. See [Login and API key](security.md).

```bash
curl -H "X-Api-Key: $KEY" localhost:8787/api/queue
```

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/health` | `{"ok": true}`. Open; used by the container health check. |
| `GET` | `/api/auth/status` | Open. `{"enabled", "configured", "authenticated", "username", "role", "local_bypass"}`: whether logins are on (`false` with `MANHUASCRAPER_AUTH=external`), whether an admin login exists, whether this request is let in, the user name and role for a logged-in browser, and whether it was let in because it comes from the home network. |
| `POST` | `/api/auth/setup` | Open, only while there is no login: `{"username", "password", "required"}` creates it and logs in (sets the cookie). `409` once a login exists, `400` for a short password or empty user name. |
| `POST` | `/api/auth/login` | Open. `{"username", "password", "remember": false}` sets the `ms_session` cookie (30 days with `remember`). `401` for a wrong password, `403` for a reader account (they only use ManhuaReader), `429` with `Retry-After` after 10 wrong ones in 15 minutes. |
| `POST` | `/api/auth/logout` | Open. Removes the cookie. |
| `GET` | `/api/auth/settings` | `{"enabled", "username", "user_id", "required", "api_key", "min_password"}` for the logged-in admin. `required` is `enabled` or `disabled_for_local`. |
| `PUT` | `/api/auth/settings` | Any of `required`; your own `username` and/or `password` with `current_password`. A new password ends your other sessions; this request gets a new cookie. |
| `POST` | `/api/auth/apikey` | Make a new API key (the old one stops working). Returns the settings. |
| `POST` | `/api/auth/logout-everywhere` | End every other session of your own account (browsers and reader apps). |

**Users** (2.3.0). Admins only, like every endpoint outside `/api/reader/*`: a reader's token gets `403` here.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/users` | `[{"id", "username", "role", "admin", "allow_adult", "show_adult", "has_password", "created_at", "you", "chapters_read", "last_read_at"}]`. `role` is `admin` or `reader`; `show_adult` is the user's own choice in ManhuaReader (`null`: follow `show_adult` in the settings). |
| `POST` | `/api/users` | `{"username", "password", "role": "reader", "allow_adult": false}` adds a user (`201`). `400` for a taken name or short password. |
| `PUT` | `/api/users/{id}` | Any of `username`, `password` (signs their devices out), `role`, `allow_adult`. `400` when it would leave no admin. |
| `POST` | `/api/users/{id}/logout` | Sign the user out on every device. |
| `DELETE` | `/api/users/{id}` | Remove the user and their reading progress. Not yourself, not the last admin. |

## Sources, indexer and search

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/sources` | Installed sites in download order: `[{"key", "name", "url", "lang", "enabled", "adult"}]`. 18+ sites are left out while `show_adult` is off. |
| `GET` | `/api/indexer` | The main metadata indexer: `{"key": "mangaupdates", "name", "url", "all": [{"key", "name", "url"}]}`. `all` is the main indexer, then the fallbacks (MangaDex). |
| `GET` | `/api/indexer/search?q=<text>&indexer=<key>` | Search MangaUpdates, or the indexer named by `indexer` (e.g. `mangadex`). A link to any indexer as `q` returns that entry. Returns `[{"indexer", "indexer_id", "title", "cover_url", "url", "year", "type", "latest_chapter", "alt_titles", "description", "library_id"}]`. |
| `GET` | `/api/search?source=<key>&q=<text>&page=1` | Search one site (used to fix a series' link to that site). An empty `q` lists popular series. A full URL as `q` looks up that series on whichever site it belongs to. Returns `[{"source", "series_id", "title", "cover_url", "url", "library_id"}]`. An 18+ site answers `403` while `show_adult` is off. |

## Series

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/series?filter=` | All series, sorted by title, with chapter counts and `filters`: the keys of the built-in library filters the series is in (`monitored`, `unmonitored`, `ongoing`, `completed`, `hiatus`, `cancelled`, `missing`, `queued`, `failed`, `downloaded`, `review`, `nosite`) and the ids of the custom filters it is in. `filter` (optional) returns only the series in one filter: a key, or a custom filter id. 404 if there is no such filter. Counts: `chapter_count` (all), `downloaded_count`, `missing_count` (can be downloaded, not queued yet), `queued_count` (queued or downloading), `retrying_count` (the queued ones waiting for another try after a failure), `failed_count`, `locked_count`, `ignored_count`, `unavailable_count` (no site offers it any more), `available_count` (what a complete series has: all but locked, ignored and unavailable). Also `latest_chapter_at`. |
| `POST` | `/api/series` | Add a series. Body `{"indexer_id": "19455438921", "monitor": "all"}` (add `"indexer": "mangadex"` for a MangaDex id), or from a site `{"source": "mangahub", "series_id": "martial-peak", "monitor": "all"}`. `monitor` is `all` (default), `future` or `none`. Returns `201 {"id": 1}`. Adding a series that is already there returns its id. |
| `GET` | `/api/series/{id}` | Series details, the same counts as `/api/series`, site `links` and `chapters` (newest first, each with its `releases`). |
| `PATCH` | `/api/series/{id}` | Change `{"monitored": true}`, `{"preferred_source": "asurascans"}` (`""` = default order) and/or `{"adult": true}` (mark 18+ by hand; `adult_source` becomes `manual`). Returns the series, or `{"id", "adult": true, "hidden": true}` when it was just marked 18+ while those are hidden. |
| `DELETE` | `/api/series/{id}?delete_files=false` | Remove a series. With `delete_files=true` it also deletes the files it downloaded (see [Removing a series](usage.md#removing-a-series)). Returns 204. |
| `POST` | `/api/series/{id}/refresh` | Re-read metadata and every site now. Returns `{"new_chapters": 2}`. |
| `POST` | `/api/series/refresh` | Check several series for new chapters in the background: `{"series_ids": [1, 2]}` (the library's **Update Filtered**; unmonitored series too), or `{}` for every monitored series (**Update All**). Does not move the next scheduled check. |
| `PUT` | `/api/series/{id}/indexer` | Link to a MangaUpdates entry: `{"indexer_id": "..."}`, another indexer's entry: `{"indexer": "mangadex", "indexer_id": "<uuid>"}`, or any indexer link `{"url": "https://mangadex.org/title/..."}`. `409` with `{"detail": {"message", "series_id", "title"}}` when another series already has it. |
| `DELETE` | `/api/series/{id}/indexer` | Use no indexer for this series: its details come from its download site (`index_state` `none`). |
| `POST` | `/api/series/{id}/merge` | `{"into": 7}`: fold this series into series 7 (site links, chapters, files). |
| `PUT` | `/api/series/{id}/sources/{source}` | Link the series to an entry on a site: `{"series_id": "..."}` or `{"url": "..."}`. Kept across refreshes. Returns the series plus `new_chapters`. |
| `DELETE` | `/api/series/{id}/sources/{source}` | Stop using that site for this series. |
| `POST` | `/api/series/{id}/sources/{source}/research` | Forget the link and search the site again. |
| `POST` | `/api/series/{id}/download-missing` | Queue every `missing` and `failed` chapter. Returns `{"queued": 5}`. |
| `GET` | `/api/series/{id}/cover` | The saved cover image, or a redirect to the cover URL until it is saved. |
| `PUT` | `/api/series/{id}/extras` | Pick the AniList and MangaDex entries the reader's artwork, cast, tags and chapter names come from: `{"anilist": "https://anilist.co/manga/105398", "mangadex": "<uuid or link>"}`. An empty value means none. Kept across refreshes. Returns the series. |
| `DELETE` | `/api/series/{id}/extras` | Forget those entries and find them again automatically. Returns the series. |

A series looks like this:

```json
{
  "id": 1, "indexer": "mangaupdates", "indexer_id": "19455438921", "index_state": "linked",
  "title": "Martial Peak", "library_title": "Martial Peak", "url": "https://www.mangaupdates.com/series/...",
  "cover": "/api/series/1/cover", "description": "...",
  "authors": ["Momo (III)"], "artists": ["Pikapi"], "genres": ["Action"], "alt_titles": ["Wu Lian Dian Feng"],
  "status": "hiatus", "type": "Manhua", "year": "2018", "latest_chapter": 3844,
  "monitored": true, "preferred_source": null, "adult": false, "adult_source": "auto", "folder": "Martial Peak",
  "sources": ["mangahub", "asurascans"],
  "links": [{"source": "mangahub", "series_id": "martial-peak", "title": "Martial Peak", "url": "...",
             "manual": false, "score": 1.0, "last_checked_at": "...", "error": null}],
  "added_at": "2026-12-04T10:00:00", "last_checked_at": "2026-12-04T11:00:00"
}
```

`status` is one of `ongoing`, `completed`, `hiatus`, `cancelled`, `unknown`. `index_state` is `linked`, `pending` (not matched yet), `review` (no confident match: pick one) or `none` (the user chose no indexer). `library_title` is the name used for files and `ComicInfo.xml`. `adult` is true for 18+ series; `adult_source` is `auto` (from the indexer or the site's genres) or `manual` (set by hand). While `show_adult` is off, 18+ series are left out of every list (series, queue, wanted, history, calendar, statistics titles) and their pages and covers answer `404`. A link with `series_id: null` means the series was not found on that site (or was unlinked when `manual` is true).

A chapter:

```json
{
  "id": 42, "number": 1.5, "title": "Extra",
  "published_at": "2020-01-01T00:00:00", "locked": false, "ignored": false,
  "state": "downloaded", "file_path": "Martial Peak/Martial Peak - Ch. 0001.5.cbz",
  "page_count": 31, "error": null, "downloaded_from": "mangahub", "pinned_source": null,
  "releases": [{"source": "mangahub", "url": "https://...", "locked": false, "manual": false, "number": 1.5}],
  "blocked": []
}
```

`state` is one of `missing`, `queued`, `downloading`, `downloaded`, `failed`, `skipped` (see [Chapter states](usage.md#chapter-states)). `file_path` is relative to the library folder. `releases` and `blocked` (sites marked wrong) are only in the series details.

## Filters

Library filters work like Sonarr's: a filter is a list of conditions `{"key": field, "type": test, "value": ...}`, all of which must hold. With a list as `value`, any value may match (for `notEqual` and `notContains`: none may). See [Custom filters](ui.md#custom-filters) for the fields and tests.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/filters` | What the filter menu and builder need: `fields` (`key`, `label`, `type`), `operators` per field type, `time_units`, `predefined` filters (with their conditions), `custom` filters, `options` (the values each choice or list field can take in this library), `counts` (series per filter key or custom id) and `total`. |
| `GET` | `/api/customfilter` | Saved custom filters: `[{"id": 1, "type": "series", "label": "...", "filters": [...]}]`. |
| `POST` | `/api/customfilter` | Save one: `{"label": "Ongoing manhwa", "filters": [{"key": "status", "type": "equal", "value": ["ongoing"]}, {"key": "type", "type": "equal", "value": ["manhwa"]}]}`. Returns it with its `id` (201). 400 with a reason if a condition is not valid. |
| `PUT` | `/api/customfilter/{id}` | Replace its label and conditions. |
| `DELETE` | `/api/customfilter/{id}` | Delete it (204). |

## Chapters

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/chapters/{id}/options` | Per enabled site: whether the series is linked there, the release in use, and up to 12 of that site's chapters around this number to pick from. |
| `PUT` | `/api/chapters/{id}/releases/{source}` | Use a specific chapter of a site: `{"chapter_id": "<the site's chapter id>"}` or `{"url": "<chapter link>"}`, plus `"redownload": true` (default). Kept across refreshes; that site is then tried first for the chapter. |
| `POST` | `/api/chapters/{id}/releases/{source}/block` | `{"blocked": true}` never uses that site's copy; `false` undoes it. |
| `PUT` | `/api/chapters/{id}/pin` | `{"source": "asurascans"}` tries that site first for this chapter; `null` clears it. |
| `POST` | `/api/chapters/ignore` | `{"ids": [1, 2], "ignored": true}`. Returns `{"changed": 2}`. |
| `POST` | `/api/chapters/delete-files` | `{"ids": [1, 2], "ignore": false}` deletes the CBZ files; the chapters become missing (or ignored). Returns `{"deleted": 2}`. |

## Queue and history

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/api/chapters/queue` | `{"ids": [1, 2], "queue": true}` queues chapters (also re-downloads downloaded ones); `"queue": false` un-queues them. Locked chapters are ignored. Returns `{"changed": 2}`. |
| `GET` | `/api/queue` | `{"current", "total", "items", "failed"}`: the chapter downloading now (`chapter_id`, `series_title`, `chapter_name`, `done`, `total` pages), the number queued, the first 500 queued chapters in order, and the last 100 failed ones. Items carry `series_id` and `series_title`. |
| `GET` | `/api/wanted?kind=missing&page=1&page_size=50&monitored_only=true` | Chapters not downloaded yet (`kind=missing`) or failed after every retry (`kind=failed`), across the library, newest release first. Locked chapters, and chapters no site offers any more, are left out; `monitored_only=false` includes unmonitored series. `page_size` up to 500. Returns `{"total", "page", "page_size", "items"}`; items are chapters with `series_id` and `series_title`. |
| `GET` | `/api/history?limit=100&series_id=` | Activity, newest first (`limit` up to 1000): `[{"id", "at", "level", "kind", "series_id", "message"}]`. `kind` is `added`, `refreshed`, `linked`, `review`, `fixed`, `merged`, `downloaded`, `failed` or `deleted`; `level` is `info`, `success`, `warning` or `error`. |

## Calendar

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/calendar?start=2026-12-01&end=2027-01-05` | Calendar entries between `start` (inclusive) and `end` (exclusive), at most 120 days; dates (`YYYY-MM-DD`, midnight UTC) or ISO times. Default: a week back to four weeks ahead. Returns `{"start", "end", "now", "entries", "watch", "counts"}`. Each entry has `series_id`, `title`, `monitored`, `status`, `kind`, `at` and `numbers` (chapter numbers). `kind` is `released` (with `downloaded`, `locked`, `ignored` counts), `known` (a locked chapter's free date, with `source`), `estimate` (with `confidence` `high`/`medium`/`low`, and `due: true` when the day has come) or `late` (with `overdue_days`). `watch` lists delayed and on-hiatus series as forecasts (below); `counts` counts series per status. |
| `GET` | `/api/calendar.ics?days=60&unmonitored=false&apikey=<key>` | iCal feed of known and estimated releases for the next `days` days, monitored series only unless `unmonitored=true`. Calendar apps can't log in, so the address carries the API key (the Calendar page's **iCal** dialog adds it). |

`GET /api/series/{id}` includes `forecast`: `status` (`on_schedule`, `delayed`, `hiatus`, `ended`, `unknown`), `hiatus_source` (`indexer` or `detected`), `note`, `last_release_at`, `last_chapter`, `next_chapter`, `next_at`, `next_kind` (`known` or `estimate`), `next_source`, `confidence`, `interval_days`, `rhythm` ("every week"), `releases` (how many it is based on), `expected_at` and `overdue_days`. Chapter releases carry `free_at` when a locked chapter has a known free date.

## Import lists

See [Import lists](import-lists.md). Entry `state` is `new`, `added`, `existing`, `unmatched`, `filtered`, `ignored`, or `removed` (added, then deleted from the library).

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/importlists/providers` | The kinds of lists (`key`, `name`, `url`, `description`, `has_statuses`, `fields`: `name`, `label`, `help`, `placeholder`, `required`), the reading `statuses`, `default_statuses` and the `kinds` a list can be limited to. |
| `GET` | `/api/importlists` | `{"lists", "syncing", "running", "interval_hours", "last_run", "next_run"}`. Each list: `id`, `name`, `provider`, `provider_name`, `settings`, `enabled`, `statuses`, `kinds`, `monitor`, `last_sync_at`, `last_error`, `counts` by entry state plus `total`. `syncing` is `{"list_id", "name", "step", "done", "total"}` while a sync runs. |
| `POST` | `/api/importlists` | Add a list: `{"provider": "anilist", "settings": {"username": "kenny"}, "name": null, "statuses": ["reading", "planning", "completed", "paused"], "kinds": [], "monitor": "all", "enabled": true}`. 201 with the list; 400 for unknown values, a missing field or a list that is already set up. It is read at the next scheduler tick; `POST /api/importlists/{id}/sync` reads it now. |
| `POST` | `/api/importlists/test` | `{"provider", "settings"}`: read a list without saving it. Returns `{"count", "statuses", "sample", "settings"}` (cleaned settings), 422 with a readable message when the list cannot be read. |
| `GET` | `/api/importlists/{id}` | One list. |
| `PATCH` | `/api/importlists/{id}` | Change any of `name`, `settings`, `statuses`, `kinds`, `monitor`, `enabled`. New settings (another user) forget the old entries; new filters look at skipped entries again. |
| `DELETE` | `/api/importlists/{id}` | Remove a list (204). Series it added stay. |
| `POST` | `/api/importlists/{id}/sync` | Read one list now, in the background: `{"started": false}` when a sync is already running. |
| `POST` | `/api/importlists/sync` | Read every enabled list now. |
| `GET` | `/api/importlists/{id}/items?state=` | The entries, A to Z: `id`, `external_id`, `title`, `alt_titles`, `status`, `kind`, `url`, `cover_url`, `state`, `series_id`, `series_title`, `note`, `first_seen_at`, `checked_at`. |
| `POST` | `/api/importlists/items/{id}/match` | `{"indexer_id", "indexer"}` or `{"url"}` (a MangaUpdates or MangaDex link): add the entry as that series (or link it to the one already in the library). |
| `POST` | `/api/importlists/items/{id}/ignore` | `{"ignored": true}` stops importing the entry; `false` looks at it again at the next sync. |
| `POST` | `/api/importlists/items/{id}/retry` | Look the entry up again now; also adds back a series deleted from the library. |

## Reader (ManhuaReader)

The endpoints the [ManhuaReader](https://github.com/Xpoteka/ManhuaReader) apps use (web, Android, iOS). They only see downloaded chapters, and 18+ series are left out while `show_adult` is off.

**Signing in.** `POST /api/reader/login` turns a ManhuaScraper user name and password (admin or reader) into a device token. Send it as `Authorization: Bearer <token>`, or as `?token=<token>` on `GET` requests (page images, which can't carry headers). A token lasts a year; a new password or signing the user out everywhere ends their tokens. The API key works as a token too, as the first admin. An admin's token works on the rest of the API as well; a reader's only here.

**Per user.** Reading progress (`progress`, `read`, `next`, `/continue`) is the signed-in user's own. 18+ series are hidden for users an admin hasn't allowed them for, and otherwise follow the user's own choice (`PUT /api/reader/me`) or the global `show_adult`.

**CORS.** The reader's web app runs on its own address, so `/api/reader/*` (only) answers cross-origin requests from any origin, without credentials. A request from another web site only gets in with a token or the API key: the browser's ManhuaScraper cookie and the home-network login bypass are ignored for it, so a hostile page can't read your library.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/reader/server` | Open. `{"app": "ManhuaScraper", "version", "auth", "configured", "authenticated"}`: lets an app check an address before signing in. |
| `POST` | `/api/reader/login` | Open. `{"username", "password", "device"}` returns `{"token", "username", "user_id", "role", "expires_in", "version"}`. `401` wrong password, `429` after 10 wrong ones, `409` while no login exists. `token` is `null` when the app's logins are off (`MANHUASCRAPER_AUTH=external`). |
| `GET` | `/api/reader/me` | Checks the token: `{"id", "username", "role", "admin", "version", "via", "show_adult", "allow_adult", "show_adult_choice", "can_change_password"}`, or `401`. `show_adult` is what this user sees now; `allow_adult` whether they may choose 18+; `show_adult_choice` their choice (`null`: the global setting). |
| `PUT` | `/api/reader/me` | The user's own settings: `{"show_adult": true}` / `false`, or `{"reset_show_adult": true}` to follow the global setting again (`403` for 18+ when not allowed); `{"password", "current_password"}` (and/or `username`) changes their login, signs their other devices out and returns a new `token` for this one. `400` with logins off or with the API key. |
| `GET` | `/api/reader/library?scope=server&all=false` | The server library: series with downloaded chapters, A to Z (`all=true`: every series). `scope=mine` (2.4.0): the user's own library instead, every series they added (downloaded or not). Each: `{"id", "title", "cover", "poster", "type", "status", "year", "genres", "adult", "chapters", "read", "unread", "last_read_at", "latest_chapter", "next", "in_library"}`. `in_library` (2.4.0) is whether the series is in the user's own library. `poster` (2.2.0) is a sharper cover (`/art/poster`), or `null`: use `cover` then. `next` is where to continue: `{"id", "number", "title", "volume", "label", "progress"}`, or `null` when everything is read. `title` is the chapter's name ("The Weakest Hunter"), never just "Chapter 12"; `null` when no site names it. |
| `PUT` | `/api/reader/shelf/{series_id}` | Adds a series to the user's own library (2.4.0): `{"series_id", "in_library": true, "added_at"}`. Adding it again changes nothing. |
| `DELETE` | `/api/reader/shelf/{series_id}` | Takes it out again (the series stays on the server, and so does its reading progress): `{"series_id", "in_library": false, "added_at": null}`. |
| `GET` | `/api/reader/continue?limit=20` | Series read most recently that still have something to read, same shape. |
| `GET` | `/api/reader/updates?limit=50&scope=server` | Chapters downloaded most recently: `{"id", "number", "title", "volume", "label", "progress", "series_id", "series_title", "cover", "poster", "downloaded_at", "in_library"}`. `scope=mine` (2.4.0): only series in the user's own library. |
| `GET` | `/api/reader/series/{id}` | The library entry plus `description`, `authors`, `artists`, `alt_titles`, `url`, `total_chapters`, the rich metadata below, and `chapter_list` (downloaded chapters, oldest first, each with `title`, `volume`, `pages`, `published_at` and `progress`). |
| `GET` | `/api/reader/series/{id}/cover` | The saved cover, `404` until there is one. |
| `GET` | `/api/reader/series/{id}/art/{name}?v=` | A picture of the series: `banner`, `poster`, `character-N`, `staff-N`, `relation-N`. Use the paths the series gives; `v` changes with the picture. Fetched from AniList or MangaDex on first use, then served from `<data>/artwork`. Cached 30 days (`immutable`). |
| `GET` | `/api/reader/chapters/{id}` | `{"id", "series_id", "series_title", "number", "label", "version", "pages", "prev", "next", "progress"}`. `pages` is `[{"index", "width", "height", "url"}]` in reading order (natural sort of the CBZ's images); sizes let the reader lay out pages before they load. `404` when the chapter isn't downloaded, `500` when its CBZ is damaged. |
| `GET` | `/api/reader/chapters/{id}/pages/{index}?v=<version>` | One page image, straight from the CBZ. Cached for 30 days (`immutable`, with an `ETag`); the `v` changes when the chapter is downloaded again. |
| `GET` | `/api/reader/chapters/{id}/file` | The CBZ file. |
| `PUT` | `/api/reader/progress/{chapter_id}` | `{"page": 4, "pages": 30, "completed": null}` saves where the reader is (`page` counts from 0). Reaching the last page marks the chapter read; opening it again later keeps it read. Returns `{"page", "pages", "completed", "updated_at"}`. |
| `POST` | `/api/reader/progress` | Mark read or unread: `{"chapter_ids": [1, 2], "read": true}`, or a series' downloaded chapters `{"series_id": 3, "up_to": 25}` (`up_to` left out: all of them). Unread deletes the progress. Returns `{"changed": 2}`. |

### Rich metadata (2.2.0)

`GET /api/reader/series/{id}` also returns what ManhuaScraper found on AniList, MangaDex and MangaUpdates (see [Artwork, cast and chapter names](metadata-and-sites.md#artwork-cast-and-chapter-names-220)). Every field can be `null` or empty: the apps must cope with series nobody describes.

```json
{
  "poster": "/api/reader/series/1/art/poster?v=3f2a…", "banner": "/api/reader/series/1/art/banner?v=9c1d…",
  "color": "#e4a15d", "score": 84, "rating": 8.47, "popularity": 290471, "favourites": 33246,
  "start_date": "2018-03-04", "end_date": "2023-05-31", "volumes": 15,
  "publishers": [{"name": "Daum", "type": "Original"}],
  "tags": [{"name": "Dungeon", "rank": 95, "category": "Setting-Scene", "spoiler": false, "description": "…"}],
  "characters": [{"name": "Jin-U Seong", "native": "성진우", "role": "Main", "image": "/api/reader/series/1/art/character-0?v=…", "url": "https://anilist.co/character/129928"}],
  "staff": [{"name": "Seong-Rak Jang", "native": "장성락", "role": "Art (chs 1-179)", "image": "/api/reader/series/1/art/staff-2?v=…", "url": "…"}],
  "relations": [{"relation": "Sequel", "title": "Solo Leveling: Ragnarok", "type": "Manga", "format": "MANGA", "image": "…", "url": "…", "series_id": 12}],
  "links": [{"site": "AniList", "url": "https://anilist.co/manga/105398", "type": "info"}, {"site": "Tappytoon", "url": "…", "type": "streaming"}],
  "metadata": "ready"
}
```

- `score` is AniList's average (0 to 100); `rating` is MangaUpdates' rating out of 10.
- `tags` are AniList's, best ranked first, with `spoiler` set on spoilers (hide them until asked). Without an AniList entry they are MangaUpdates' categories, with `rank` `null`. 18+ tags and 18+ related series are left out while `show_adult` is off.
- `staff` falls back to `authors` (role `Story`) and `artists` (role `Art`) without AniList. `characters` needs AniList.
- `relations[].series_id` is set when the related series is in the library.
- `metadata` is `ready`, `pending` (the first look-up is running: ask again in a minute) or `off` (switched off in Settings).

## System

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/stats?days=30&refresh=false` | Library statistics: `series` (total, monitored, complete, `by_status`, `by_type`, needs_match), `chapters` (total, `by_state`, locked, ignored, pages), `sites` (`source`, `series` linked, chapters `downloaded`), `files` (total `size` in bytes, `average_chapter`, `missing_files`, `measured_at`, `largest` series), `disk` (`total`, `used`, `free` of the library's disk), `activity` (per day for `days` days, 7 to 365: `downloaded`, `failed`), `added` (series added per day) and the top `genres`. File sizes are cached for 10 minutes; `refresh=true` measures again. |
| `GET` | `/api/status` | `{"version", "last_check", "next_check", "checking", "needs_review", "pending_match", "downloading", "import_lists", "show_adult"}`. `import_lists` is `{"syncing", "last_run", "next_run"}`. `checking` is `{"done", "total"}` while a check runs. |
| `POST` | `/api/system/check-now` | Check all monitored series now. |
| `GET` | `/api/settings` | Settings plus `library_dir` and `data_dir`. |
| `PUT` | `/api/settings` | Change any of `check_interval_minutes` (≥ 5), `retry_failed`, `max_retries`, `source_order`, `disabled_sources`, `metadata_refresh_hours` (≥ 1), `fallback_indexers`, `download_limits`, `import_lists_interval_hours` (≥ 1), `show_adult`. See [Configuration](configuration.md). |

## Examples

```bash
KEY=<your API key from Settings › Security>

# Find a series on MangaUpdates, add it and download everything
curl -s -H "X-Api-Key: $KEY" 'localhost:8787/api/indexer/search?q=martial%20peak' | jq '.[0] | {indexer_id, title, type}'
curl -X POST localhost:8787/api/series -H "X-Api-Key: $KEY" -H 'content-type: application/json' \
  -d '{"indexer_id": "19455438921", "monitor": "all"}'

# What is downloading?
curl -s -H "X-Api-Key: $KEY" localhost:8787/api/queue | jq '.current, .total'

# Check every hour at :05 from cron instead of the built-in interval
5 * * * * curl -fsX POST -H "X-Api-Key: <key>" localhost:8787/api/system/check-now
```
