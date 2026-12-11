# Using ManhuaScraper

## Adding a series

To add every series on your AniList, MyAnimeList, MangaUpdates, Kitsu or MangaDex list, and keep adding new ones, use [Import lists](import-lists.md).

Search for a title on **Add New**: the results come from MangaUpdates, with type, year and chapter count to tell similar names apart. You can also paste a MangaUpdates link, or a link to the series on one of the [supported sites](../README.md#supported-sites) (for example `https://mangahub.io/manga/martial-peak`); a site link is then matched to MangaUpdates by its title. See [Metadata and sites](metadata-and-sites.md).

When you add a series, choose what to monitor:

| Monitor | What happens |
| --- | --- |
| **All chapters** (`all`) | Every chapter that exists now is queued, and new chapters are downloaded when they appear. |
| **Future chapters** (`future`) | Nothing is downloaded now. Only chapters released after adding are downloaded. Use this to start reading from today, or when you already have the old chapters. |
| **None** (`none`) | Index only: metadata and the chapter list are kept up to date when you refresh by hand, but nothing downloads unless you queue it. |

Adding a series fetches its metadata from MangaUpdates (title, cover, description, authors, artists, genres, status, alternative titles), finds it on every enabled site, merges their chapter lists, and creates the series folder. The folder name comes from the title. If a folder with that name already exists, for example from another tool, the series gets `Title (2)` instead, so its files never mix with someone else's.

You can turn monitoring on or off later on the series page.

## Chapter states

| State | Meaning |
| --- | --- |
| `missing` | Known, not downloaded, not queued. |
| `queued` | Waiting for the download worker. |
| `downloading` | Being downloaded now. |
| `downloaded` | The CBZ is in the library. |
| `failed` | All download attempts failed. The error is shown on the chapter. Queue it again to retry. |
| `skipped` | Locked (premium or early access on every site that has it), or ignored by you. |

**Early access.** Some sites publish chapters for paying readers first. A chapter is only locked when every site that has it has it locked: if another site has it free, it downloads from there. Locked chapters are `skipped`. When a later check finds the chapter free, it goes back to `missing`, and on a monitored series it is queued and downloaded automatically.

## The queue

One chapter downloads at a time, newest release first (chapters without a release date after those with one), so new chapters are readable even behind a big backlog. Every page is fetched, checked to really be an image (not a Cloudflare or error page), and written into a CBZ. The CBZ is first written to a temporary `.part` file and only renamed when complete, so a crash never leaves a broken chapter behind.

If a download fails it is retried later (after 5, then 10 minutes by default), up to the number of attempts in [Settings](configuration.md#settings-in-the-web-ui). After the last attempt it is marked `failed` and shows up in the queue's failed list and in History.

From a series page you can queue single chapters, un-queue them, re-download a downloaded chapter, or **download missing** to queue every `missing` and `failed` chapter at once.

Each chapter has its own options (click its title or **⋯**): download (again), delete the file, ignore (never download it automatically; *Stop ignoring* undoes it), and per site which chapter to use, a pasted chapter link, *Try first*, or *Mark wrong*. Select several chapters to download, un-queue, ignore or delete their files together.

A chapter downloads from the first site in the [download order](metadata-and-sites.md#download-order) that has it; if that fails, the next site is tried right away, before the retry delay.

If the app stops during a download, that chapter is queued again on the next start.

## Monitoring

Every monitored series is checked for new chapters on an interval (60 minutes by default, first check one minute after start-up). A check reads the chapter list from every linked site; once a day (Settings, *Refresh metadata every*) it also re-reads the metadata from MangaUpdates and looks again on sites where the series was not found. The series folder and the file names never change after adding, even if the title changes, so Komga and Kavita keep their read progress.

**Check now** in the UI runs a check right away. **Refresh** on a series page checks just that series. If one series fails (the site is down, the series was removed), the others are still checked, and the failure is logged in History.

## Release calendar

The **Calendar** page estimates when each series' next chapter comes out, from its own release history, shows known dates when a site gives one (early access ending on Asura Scans), and flags series that are late or on hiatus. See [Web UI, Calendar](ui.md#calendar) for how the estimates work and what *Delayed* and *Probably on hiatus* mean.

## The library

```
library/
  Martial Peak/
    cover.jpg
    Martial Peak - Ch. 0001.cbz
    Martial Peak - Ch. 0001.5.cbz
    Martial Peak - Ch. 0002.cbz
```

Every CBZ holds the pages (`001.jpg`, `002.webp`, ...) in reading order and a `ComicInfo.xml` with:

| ComicInfo field | Value |
| --- | --- |
| `Series`, `Title`, `Number` | Series title (as when it was added), chapter title (or "Chapter N"), chapter number (`1.5` for half chapters) |
| `LocalizedSeries` | The MangaUpdates title, when it differs from `Series` |
| `Summary`, `Genre` | Series description and genres |
| `Writer`, `Penciller` | Authors and artists |
| `Year`, `Month`, `Day` | Release date of the chapter, when the site gives one |
| `Web` | Link to the chapter on the site it was downloaded from |
| `PageCount`, `LanguageISO`, `Format` | Page count, `en`, `Web Comic` |

Komga and Kavita read these, and order chapters by `Number`. Some sites scramble images into tiles; those pages are put back together and saved as WebP.

### Komga

Create a library whose root folder is the ManhuaScraper library folder. Each series folder becomes a series. In the library settings, turn on **Import ComicInfo** for series and books.

### Kavita

Create a library of type **Comic** (or **Manga**) pointing to the library folder. Kavita reads the `ComicInfo.xml` on scan.

## Removing a series

**Delete** removes the series and its chapters from ManhuaScraper. Files stay on disk unless you tick **Delete files**. Even then, ManhuaScraper only deletes what it downloaded itself:

- the CBZ files it recorded for that series, and only inside the series folder,
- the `cover.*` file in that folder,
- the folder itself, and only if it is empty afterwards.

Other files in the folder, other series' folders, and the library root are never touched.

## Command line

The same package has a CLI, handy for checking a site or downloading a few chapters without the UI. It uses the same environment variables as the server.

```bash
manhuascraper sources                                     # list sites
manhuascraper lookup "martial peak"                       # search MangaUpdates (ids for `add`)
manhuascraper lookup -i mangadex "dungeon crawler carl"   # search MangaDex (add with `add -i mangadex <id>`)
manhuascraper add 19455438921 --monitor all               # add by MangaUpdates id
manhuascraper search mangahub "martial peak"              # search a site (empty query: popular)
manhuascraper info https://mangahub.io/manga/martial-peak # metadata + latest chapters
manhuascraper info -s asurascans solo-max-level-newbie --json
manhuascraper pages -s mangahub martial-peak 1            # page image URLs of chapter 1
manhuascraper add https://asurascans.com/comics/<slug>    # add from a site link (index only)
manhuascraper list                                        # series in the library
manhuascraper download -s mangahub martial-peak 1-3,5     # download chapters right now
manhuascraper serve --port 8787                           # web UI, worker and monitor
manhuascraper auth show                                   # user name and API key
manhuascraper auth reset                                  # forgot the password: the web UI asks for a new login
manhuascraper auth passwd                                 # set a new password from the shell
manhuascraper write-sidecars                             # write manhua.json into every series folder now
manhuascraper auth new-api-key                            # replace the API key
```

Inside the container: `docker exec -it manhuascraper manhuascraper list`.
