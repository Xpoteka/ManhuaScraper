# Reader apps

ManhuaScraper downloads; reader apps read. Since 4.0.0 there is no reading API here: [ManhuaReader](https://github.com/Xpoteka/ManhuaReader), Komga, Kavita or anything else reads the library folder directly, and each works without ManhuaScraper running. ManhuaScraper helps them with two files in every series folder and an optional webhook.

```
<library>/
  Solo Leveling/
    cover.jpg
    manhua.json                      what ManhuaScraper knows about the series
    Solo Leveling - Ch. 0001.cbz     pages + ComicInfo.xml
    Solo Leveling - Ch. 0002.cbz
```

## ComicInfo.xml

Inside every CBZ, the standard file Komga and Kavita read: series, number, chapter name (from the site, else MangaDex), `Volume` when MangaDex knows it, summary, authors, genres, release date, page count, and `AgeRating` = `Adults Only 18+` for [18+ series](adult-content.md) (4.0.0).

## manhua.json

One per series folder, next to the CBZ files. Every field is optional and readers ignore fields they don't know; `format` only changes for a breaking change.

```json
{
  "format": "manhua-series/1",
  "written_by": "ManhuaScraper 4.0.0",
  "updated_at": "2026-12-06T16:00:00Z",
  "title": "Solo Leveling",
  "alt_titles": ["Na Honjaman Level Up"],
  "ids": {"anilist": 105398, "mal": 121496, "mangadex": "32d76d19-8a05-4db0-9fc2-e0b0648fe9d0", "mangaupdates": 1234567},
  "adult": false,
  "status": "completed",
  "type": "Manhwa",
  "year": "2018",
  "latest_chapter": 179,
  "scraper": {"series_id": 42},
  "chapters": [
    {"file": "Solo Leveling - Ch. 0001.cbz", "number": 1, "title": null, "volume": "1",
     "published_at": "2018-03-04", "scraper_chapter_id": 901}
  ]
}
```

| Field | What |
| --- | --- |
| `ids` | The series on AniList, MyAnimeList (numbers), MangaDex (a UUID) and MangaUpdates (a number). `null` when unknown. With these a reader app needs no title search. A series whose details come from PornhwaDB also has `pornhwadb` (a number, 4.3.0); other series do not have that key. |
| `alt_titles` | Other titles (not `title`). |
| `adult` | 18+, as ManhuaScraper decided it (or as you set it on the series page). |
| `status` | `ongoing`, `completed`, `hiatus`, `cancelled` or `unknown`. |
| `latest_chapter` | The newest chapter the indexer knows, downloaded or not. |
| `chapters` | The downloaded chapter files (relative to the folder), oldest first, with number, name, volume and release date. |
| `scraper` | ManhuaScraper's own ids of the series and its chapters. ManhuaReader uses them once to carry over reading state it kept under these ids before 4.0.0, and to link a series to the optional requests and calendar. |

The file is written by a background sweep at start and every 15 minutes, and right after each download or deleted file. It is written to a temp file and renamed, and only when something changed, so other tools see no churn. No folder is made just for it: a series with nothing downloaded has none. Deleting a series with its files deletes it too.

Turn it off, or write every file now, in **Settings › Reader apps** (or `manhuascraper write-sidecars`).

## Webhook after each download

**Settings › Reader apps › Webhook after each download**: an address called after every download, so a reader app shows the chapter at once instead of at its next scan. Generic, like Sonarr's *Connect*: anything can listen. The body:

```json
{"event": "chapter.downloaded", "app": "ManhuaScraper", "version": "4.0.0",
 "series": {"id": 42, "title": "Solo Leveling", "folder": "Solo Leveling"},
 "chapter": {"id": 901, "number": 1.0, "file": "Solo Leveling/Solo Leveling - Ch. 0001.cbz"}}
```

`event` is `test` for **Send a test**. With a secret it carries `Authorization: Bearer <secret>`. Calls time out after 10 seconds and are not retried.

For ManhuaReader: its **Settings › Library** shows the address and secret to paste here.

## ManhuaReader's optional extras

With ManhuaScraper's address and API key in its settings, ManhuaReader can also request series, show missing chapters and the release calendar. These use the normal [API](api.md#reader-apps); without them ManhuaReader still reads everything.
