# 18+ content

Since 2.0.0 ManhuaScraper knows which series are 18+ and can hide them, together with the 18+ download sites, with one switch.

## Which series are 18+

A series is marked **18+** when its metadata says so:

- **MangaUpdates**: the *Adult*, *Hentai* or *Smut* genre. *Mature* or *Ecchi* alone do not count.
- **MangaDex**: the content rating *erotica* or *pornographic*. MangaDex leaves *pornographic* titles out of searches unless asked; ManhuaScraper asks, so they can be found and matched.
- **PornhwaDB** (4.3.0): everything it lists. See [PornhwaDB for 18+ series](metadata-and-sites.md#pornhwadb-for-18-series-430).
- **Series without an indexer** (details from the download site): the site's genres, or the site's own 18+ badge. Everything on Hentai20, Hentara, Manhwa18.com and PornhwaDB Reader counts as 18+.

The series page shows an **18+** chip next to the status. Click it to change it by hand (**Not 18+** marks it again). A choice made by hand is kept: metadata refreshes never change it back.

Updating to 2.0.0 tags the series already in the library by their genres. Series matched on MangaDex get their content rating at their next metadata refresh (within a day, or press **Refresh** on the series).

## Showing and hiding

**Show 18+ content** (Settings, the **18+** button in the header, or three quick taps on the logo) is on by default, so nothing disappears after the update. Turned off, 18+ series are hidden everywhere:

- the library and the header search, series pages and covers,
- MangaUpdates and MangaDex search results on *Add New*, and PornhwaDB altogether (its switch and key in Settings too),
- the calendar and the iCal feed, the queue, *Wanted* and *History*,
- the titles and genres in *Statistics* (the totals still count the whole library),
- the 18+ download sites in Settings, on series pages and in site search.

Hiding only changes what is shown. 18+ series stay monitored and keep downloading, and the settings of hidden sites (order, download speed) are kept when you save Settings. The switch applies to every browser and the API at once, since it is one server setting (`show_adult`).

### A switch nobody sees (4.10.0)

Turn off **18+ button in the header** in Settings and the button is gone, so the header no longer hints that there is 18+ content. To show or hide it then, tap or click the **ManhuaScraper logo three times quickly** (within about a second, on a phone too). A short message says which way it went. The first tap still takes you to the library, as always.

## 18+ download sites

| Key | Site | Notes |
| --- | --- | --- |
| `manga18fx` | [Manga18fx](https://manga18fx.com) | Korean raw uploads are skipped |
| `manhwa18cc` | [Manhwa18.cc](https://manhwa18.cc) | Sister site of Manga18fx: same software and often the same series ids, but its own image servers, so it is a real fallback |
| `hentai20` | [Hentai20](https://hentai20.io) | WordPress MangaReader theme |
| `hentara` | [Hentara](https://hentara.com) | Many uncensored editions. Reads the JSON files the site's app uses; the series list is kept for 30 minutes |
| `manhwa18com` | [Manhwa18.com](https://manhwa18.com) | Original-quality pages (often 2 to 5 MB each), so the download defaults are gentler: 2 chapters and 3 pages at once, 4 images per second |
| `pornhwareader` | [PornhwaDB Reader](https://pornhwareader.com) | The reader of [PornhwaDB](https://pornhwadb.com) (4.3.0), about 5,400 series. Where a chapter exists in a standard and an uncensored edition, the uncensored one is downloaded. Pages are 720 pixels wide in the standard edition and 1440 in the uncensored one. Credits pages of scan groups are left out |

They are only **searched for series marked 18+**, so a normal series never gets linked to an 18+ site by a similar title. You can still link any series to one by hand (*Find* in the series' Sites box).

PornhwaDB Reader turns away programs that pose as a web browser (Cloudflare's check) but answers ones that say who they are, so ManhuaScraper asks it as `ManhuaScraper/<version>`. If your network gets the check anyway, the site shows the error on the series page and the other sites are used.

How the first five were chosen (December 2026): the competitors of toonily.com on Similarweb and the "manhwa hentai" sites on ThePornDude were tested with 60 popular adult manhwa. These five answered without a browser check and had the most titles (Hentara 57, Manga18fx and Manhwa18.cc 44, Hentai20 42, Manhwa18.com 35). Toonily itself, ManhwaRead, Manhwa-Raw, Manga18.club and Manhwa68 sit behind Cloudflare's browser check, Webtoonscan did not answer, Hiperdex's API needs a key, and the doujin sites (nHentai and the like) post one-off galleries, not chapters.
