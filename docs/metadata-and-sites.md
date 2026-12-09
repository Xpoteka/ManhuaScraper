# Metadata and sites

Since 0.4.0 ManhuaScraper works like Sonarr with TVDB:

- **The indexer** ([MangaUpdates](https://www.mangaupdates.com)) says *what* a series is: title, alternative titles, authors and artists, cover, description, genres, type (manhua, manhwa, manga), year, status and how many chapters exist.
- **The sites** (MangaHub, Asura Scans, WEBTOON, Comizy, MangaDex, the [18+ sites](adult-content.md#18-download-sites), and any [plugin](writing-a-source.md)) only provide the chapter files.

A series in the library is one MangaUpdates entry. ManhuaScraper finds it on every enabled site, merges their chapter lists into one list, and downloads each chapter from the site you prefer, falling back to the next site when the first one doesn't have it, has it locked, or fails.

## Why MangaUpdates

It has the widest coverage of manhua and manhwa of the free databases, lists many alternative titles per series (Chinese and Korean names, romanizations, the English names sites use), which makes finding the series on the sites reliable, and it tracks the latest chapter number. AniList, Kitsu and MangaDex were considered: AniList has nicer covers but fewer manhua and no chapter count for ongoing series; MangaDex lacks most of the chapters these sites carry.

MangaUpdates does not list chapters one by one. The chapter list is the union of what the sites have; the series page shows MangaUpdates' latest chapter number next to it, so a gap stands out.

The indexer is a plugin too (`manhuascraper.indexers`, see `manhuascraper/indexers/base.py`); `MANHUASCRAPER_INDEXER` picks it.

## Series MangaUpdates does not list (0.6.0)

Some series, mostly new Western webtoons such as *Dungeon Crawler Carl*, are not on MangaUpdates at all. For those:

- **MangaDex is the fallback indexer.** When MangaUpdates has no good candidate, the series is looked up on MangaDex and linked there when one entry clearly matches. The badge then reads *Matched · MangaDex*. Turn this off in Settings, *Also look on MangaDex*. MangaDex is only used when MangaUpdates has nothing close: a close call on MangaUpdates (two entries with the same name, say) is still left to you.
- **Pick it by hand.** The match dialog (click the badge) has a MangaUpdates / MangaDex switch, and the Add page can search either one. Pasting a MangaDex link works too.
- **Use the site's details.** If the series is on neither, click *keep the details from <site>* in the warning, or *Use site details* in the match dialog. The warning goes away, the badge reads *Site details*, and title, cover, authors and description come from the download site from then on. Click the badge to pick an entry later.

Series waiting for a match are looked up again once per *Refresh metadata every* (and when you press **Refresh**), so one that gets added to MangaUpdates or MangaDex later links itself.

## PornhwaDB for 18+ series (4.3.0)

[PornhwaDB](https://pornhwadb.com) is a community database of adult Korean manhwa (about 1,600 series) with a documented API. It is a second fallback, for 18+ series only:

- **What it gives**: title and other titles, synopsis, cover, authors and artists, genres, status, first year, the readers' rating and the latest chapter number, which follows its own reader site and is often more current than MangaUpdates'. Like MangaUpdates it has no chapter list: its "chapters" are the scenes readers tagged.
- **It needs your own API key**, which is free: sign in at pornhwadb.com, open your profile settings, *API keys*, and create one with the default `catalogue:read` permission. Paste it into **Settings › Metadata › PornhwaDB API key** and save; **Test** tries it. The key stays in `settings.json` on the server and is never sent back to the browser (the page shows its last four characters). `MANHUASCRAPER_PORNHWADB_API_KEY` works too. Without a key PornhwaDB is left out everywhere.
- **When it is asked**: only about series marked 18+, when MangaUpdates has no good candidate, and then before MangaDex. A series that is not 18+ is never looked up there, so it cannot get an adult entry by a similar name. The badge then reads *Matched · PornhwaDB*, and the series page links to its PornhwaDB entry.
- **By hand**: the Add page and the match dialog get a PornhwaDB choice next to MangaUpdates and MangaDex, and pasting a `pornhwadb.com/pornhwa/...` link works.
- **Their rules**, which ManhuaScraper keeps to: personal, non-commercial use, at most 100 requests a minute per key (ManhuaScraper stays under 90 and waits when told to), no copying of the whole catalogue (only series you search for or have are asked for), and credit with a link where the data is shown. See their [API policy](https://pornhwadb.com/docs#guide/api-policy).

Its sister site, PornhwaDB Reader, is one of the [18+ download sites](adult-content.md#18-download-sites) and needs no key.

## How a series is matched

**On MangaUpdates.** When you add a series from the Add page you pick the MangaUpdates entry yourself. A series added from a site link, or one that came from 0.3, is searched by its title and alternative titles. It is linked automatically when one entry clearly matches (the same name, ignoring case, punctuation, accents and tags like `(Manhwa)` or `[All Chapters]`; novels never win). Otherwise MangaDex is tried (see above; for an 18+ series PornhwaDB first, when you gave it a key); if that has no clear match either, the series shows **Needs a match** and the library filter **Needs a metadata match** lists it: click the badge on the series page and pick the right entry, paste its MangaUpdates or MangaDex link, or use the site's details.

**On the sites.** Each enabled site is searched with the title and a few alternative titles. A result whose title matches well enough (90% or more) is linked. If nothing matches, the site shows **Not found** in the **Sites** box on the series page; ManhuaScraper searches again once a day (Settings, *Refresh metadata every*).

## Fixing a wrong match

Everything you set by hand is kept: refreshes never overwrite it.

| Problem | Fix |
| --- | --- |
| Wrong title, cover, description | Click the match badge (*Matched*) on the series page and pick another MangaUpdates entry. |
| A site has the wrong series | **Sites** box, **Change**: search that site or paste the series link. |
| A site should not be used for this series | **Sites** box, **✕**. **Change**, then *Search automatically again*, undoes it. |
| One chapter is wrong on a site (wrong number, wrong pages) | Open the chapter (click its title or **⋯**). Under that site pick the right chapter from the list or paste the chapter link, then *Use*. It is downloaded again from there. Or **Mark wrong** to never use that site's copy. |
| Prefer one site for a series | **Sites** box, *Preferred*. |
| Prefer one site for one chapter | Chapter dialog, **Try first**. |
| Two library entries are the same series | Pick the MangaUpdates entry on the second one: ManhuaScraper says it is already in the library and offers to **merge**. Sites, chapters and downloaded files move into the first one; nothing is deleted. |

## Artwork, cast and chapter names (2.2.0)

MangaUpdates says what a series is. For [ManhuaReader](https://github.com/Xpoteka/ManhuaReader) ManhuaScraper also looks a series up on two more free databases, in the background:

- **AniList**: a banner, a large cover, the characters and staff with their pictures, ranked tags (spoilers marked), the average score, start and end dates, related series (sequels, the anime ...) and links to the official sites.
- **MangaDex**: a sharp cover, and chapter names and volume numbers, which the download sites often leave out.
- **MangaUpdates** itself now also gives the readers' tags (categories), its rating, publishers and related series.

The entries are found from the surest clue to the weakest: the MangaDex entry that links back to the series' MangaUpdates page, the import list that added the series, MangaDex' link to AniList or MyAnimeList, and only then a title search that must be confident (same country and year). When nothing is sure, nothing is shown, rather than another series' cast.

It runs with the regular checks (details again every week, chapter names when new chapters have none), and right away when the reader opens a series that was never looked up. Pictures are fetched when the reader first shows them and kept in `<data>/artwork`, not in the library folder.

A wrong or missing match: on the series page, **Artwork & cast › Change**, paste the right AniList and/or MangaDex page (or leave one empty for none). **Find automatically** forgets the pick. To switch the whole thing off: **Settings › Metadata › Artwork, cast and chapter names**.

Chapter names: a site's name wins when it has a real one; "Chapter 12" or "Ep. 12" is not a name, so the reader then shows MangaDex' name for it.

## Download order

For each chapter the sites are tried in this order, skipping sites that have it locked or marked wrong:

1. the site the chapter is pinned to (*Try first*, or the site you picked a chapter on),
2. the series' preferred site,
3. the order in **Settings > Sites** (default MangaHub, then Asura Scans),
4. any other enabled site.

If every site fails, the chapter is retried later like before, and the error lists what each site said.

## Upgrading from 0.3

The first start of 0.4 upgrades the database in place, after saving a copy as `manhuascraper.db.pre-0.4.bak` in the data folder:

- every series keeps its id, folder, monitoring and files; the site it was added from becomes its first site link (marked as set by hand),
- every chapter keeps its id, state, file and history; queued chapters stay queued,
- a chapter a site listed twice becomes one chapter.

The first check after start-up (one minute in) then links each series to MangaUpdates and looks for it on the other sites. With a big library this takes a while; **System** shows the progress. Series that can't be matched confidently are listed under the library filter **Needs a metadata match**; they keep working with the details from their site until you pick one.

File names and the `Series` field in `ComicInfo.xml` keep the name a series had when it was added, even if MangaUpdates calls it something else, so Komga and Kavita don't split it into two series. The MangaUpdates title goes in `LocalizedSeries`.

To go back to 0.3, stop the app, put the `.pre-0.4.bak` file back as `manhuascraper.db` and run the old image. Downloads made with 0.4 are kept on disk but 0.3 won't know them.
