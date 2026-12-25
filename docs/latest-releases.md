# Latest releases

Latest releases downloads every new chapter your download sites publish, not only those of the series in your library. It is off until you switch it on.

## How it works

Each site runs on its own schedule. By default the next check starts an hour after that site's previous check finishes. A busy feed can keep processing titles while other feeds start their next checks.

During library and feed checks, ManhuaScraper searches sites in parallel and keeps each site's rate limit. When bot protection blocks a request, discovery skips that site until its cooldown expires. The next lookup can try it again. When a chapter has several sources, the downloader can try the next one immediately if the first blocks its page list. The last available source keeps its usual retry policy.

The feeds use these pages and APIs.

| Site | Feed | Gives |
| --- | --- | --- |
| Comizy | `/latest` pages | series, their newest chapters and dates; raw and machine-translation flags |
| MangaHub | `/updates` pages | series and their newest chapter, no dates (the first 4 pages are read) |
| MangaDex | API `/chapter?createdAtSince=` | every English chapter, the series' MangaUpdates id |
| Asura Scans | API `/series?order=update` | series with a new chapter and when (no chapter numbers) |
| WEBTOON | the Originals schedule of today and yesterday | series marked UP (no chapter numbers) |
| PornhwaDB Reader | Homepage, Latest updates | recent chapters and dates, limited to the visible shelf |
| Hentara | its series list | each series' latest episode and date |
| Hentai20 | `/manga/?order=update` | series and their newest chapter, no dates (the first 2 pages) |

Manga18fx, Manhwa18.cc and Manhwa18.com have no feed here: they re-host the same releases as the other 18+ sites, and a series found on another site is still searched on them and downloaded from them when they are first in your order.

For each series in a feed:

1. **Already in your library** (linked to that site, or the same entry on the metadata index): nothing is added. Library series keep being checked by the normal monitor.
2. **New to you**: it is matched on the metadata index the same way as import lists: an id the site knows first (MangaDex gives MangaUpdates and MangaDex ids), then the title on MangaUpdates, then the fallback indexers (PornhwaDB for 18+, MangaDex). A confident match is **added to the latest releases folder**, monitored for **new chapters only**, with the chapters the feed showed queued. The rest of its chapters are known but not downloaded; queue them by hand on its page if you want them.
3. **No confident match**: nothing is downloaded (the metadata index is the source of truth), and the title is looked up again a week later. These show as *Not found*.

Left out on purpose:

- untranslated (raw) uploads and machine translations;
- novels;
- **bulk uploads**: a series new to you with more than 5 new chapters in one read (you can change the number) is a site putting a whole series online, not a new release. It is added once it shows up with a normal new chapter;
- types you did not tick, and 18+ when you switch that off.

Every chapter is downloaded **once**, from the first site in your download order that has it, like every other chapter. A series in the latest folder is checked whenever any feed shows it, and otherwise once a week, so thousands of such series do not slow down the hourly check of your library.

While the folder's disk has less free space than the floor (2,000 GB by default), nothing new is added and the page says so. Chapters already queued still download.

## Setting it up

Without anything else set, the series go into your library, next to your own. To keep them apart instead (your reader app can then show them as a separate library, and you can wipe them in one go), give them their own folder:

1. Make a folder (on TrueNAS, a dataset, for example `/mnt/HDDs/Media/manga-latest`) owned by the same user as the library.
2. Mount it into the app and point `MANHUASCRAPER_LATEST` at it:

   ```yaml
       environment:
         MANHUASCRAPER_LATEST: /latest
       volumes:
         - /mnt/HDDs/Media/manga-latest:/latest
   ```

3. Open **Library › Latest Releases**, switch **Download the latest releases** on and save. **Check Now** reads the feeds right away.
4. In ManhuaReader (or Komga, Kavita), add the same folder as a second library.

**Into the library after all (4.6.0).** Switch on **Put them in the library** so new series go into the library, and press **Move them into the library** to move the series already in the separate folder (files, covers and stored paths). Press it again if a download finished in the old folder meanwhile. Then the folder can be unmounted. Series from the feeds are still checked only when a feed shows them, or once a week.

The first read of a site goes back 24 hours. Each later read starts an hour before the newest update the previous one saw.

## Storage

Measured on 2026-12-10: about 2,000 to 2,300 new chapters a day across these sites once raws, bulk uploads and duplicates are left out, roughly 35 to 40 GB a day at 17 MB a chapter (13 to 14 TB a year). About half of that is Japanese manga.

## The page

**Library › Latest Releases** has the switch and settings, one row per site (follow it or not, when it was last read, how many series its feed showed, the last error) and every series the feeds showed with what happened to it: *Added*, *In library*, *Not found*, *Skipped* (with the reason) or *Failed* (tried again at the next read).

## API

- `GET /api/latest`: status, counts and the sites.
- `GET /api/latest/items?state=added&limit=100&offset=0`: series from the feeds; `state` is `added`, `existing`, `unmatched`, `skipped` or `failed`.
- `POST /api/latest/run` with `{"sites": ["comizy"]}` (optional): read the feeds now.
- Settings (`PUT /api/settings`): `latest_enabled`, `latest_interval_minutes` (minimum 15), `latest_skip_sources`, `latest_include_adult`, `latest_kinds`, `latest_bulk_limit`, `latest_backfill`, `latest_min_free_gb`.

## Writing a source with a feed

Set `has_latest = True` and implement `latest(since, max_pages)`, returning `LatestUpdate` objects (site series id, title, the new chapter numbers if the feed shows them, the update time if it shows one, raw and machine-translation flags, ids on metadata indexers when the site knows them). Feeds without dates return their first pages; ManhuaScraper keeps the highest chapter number it saw per series and ignores what it saw before.

## Older chapters too

Off by default, a series added from a feed gets only its new chapters. Switch on
**Older chapters too** (`latest_backfill`) to download every chapter of a series
when it is added, and keep it complete. It applies to series added from then on
and uses far more space.

## Why some added series get no chapters yet

The chapter check still applies: a site can't add chapters that MangaUpdates
and the other sites don't know. Brand-new series often lag on MangaUpdates
(a live test had about 1 in 5 Comizy series ahead of it), so their newest
chapters wait until MangaUpdates or a second site confirms them. Use
**Trust** on the series' site link if you know the site is right.
