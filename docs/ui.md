# Web UI

The web UI runs at `http://<host>:8787`. It works the same on a desktop browser and on a phone: on wide screens there is a sidebar on the left, on tablets the sidebar folds into the ☰ menu, and on phones a tab bar at the bottom gives one-tap access to Library, Calendar, Activity, Wanted and Settings (Add New is in the Library toolbar).

| Desktop | Phone |
| --- | --- |
| ![Library on desktop](screenshots/desktop-library.png) | ![Library on a phone](screenshots/mobile-library.png) |
| ![Series page on desktop](screenshots/desktop-series.png) | ![Series page on a phone](screenshots/mobile-series.png) |

## Header

- **Search** (press <kbd>/</kbd> anywhere) finds series in your library as you type. Use the arrow keys and <kbd>Enter</kbd> to jump to one. On the Library page it also filters the grid. If nothing matches, it offers to search the sites instead.
- **Activity chip**: while a chapter downloads, the header shows which one and its page progress. Click it to open the queue.
- **18+** button shows or hides 18+ series and sites everywhere (red: shown, struck through: hidden). It is the same switch as Settings, *Show 18+ content*. To keep it out of sight, turn off Settings, *18+ button in the header*: tapping or clicking the **logo three times quickly** switches 18+ content then (the first tap still goes to the library). See [18+ content](adult-content.md).
- **Theme** button switches between dark and light. Settings > Interface also has a *System* option that follows your device.
- **Log out** (the door icon) ends the session. It is hidden when no password was needed (`MANHUASCRAPER_AUTH=external`).

## Login

The first visit (also the first after updating from 0.x) shows **Create your login**: a user name, a password twice. After that, a logged-out browser gets the **Log in** page, with *Keep me logged in for 30 days*. Both go back to the page you opened. See [Login and API key](security.md).

## Library

Every series you added, in one of three views (buttons on the right of the toolbar, or **View** on a phone):

| View | Shows |
| --- | --- |
| Posters | Cover grid. Size (small, medium, large) and whether titles show are under **Options**. |
| Overview | Cover, status, author, description and progress in a list. |
| Table | One compact row per series, with its sites, status, progress, latest chapter and date added. |

**Sort** orders by title, latest chapter, date added, status, missing chapters, progress or chapter count. The active option has an arrow showing the direction; pick it again to reverse it (A to Z becomes Z to A, newest first becomes oldest first). A new option starts in its natural direction: A to Z for titles, newest or most first for the rest. In the table view, click a column header to sort by it, and click it again to reverse.

**Filter** works like Sonarr's. The menu lists the built-in filters, each with how many series it shows, then your custom filters, then **Custom Filters** to make and manage them. The built-in ones:

- **Monitored** / **Unmonitored**, and by status: **Ongoing**, **Completed**, **On hiatus**, **Cancelled**.
- **Missing chapters**: monitored series with chapters a site offers that are not downloaded and not in the download queue (the same chapters as *Wanted → Missing*). Locked and ignored chapters, and chapters no site offers any more, never count as missing.
- **Downloading**: series with chapters in the download queue.
- **Has failures**: series with a failed download, including chapters that failed once and wait for another try.
- **All downloaded**: every chapter you can get is on disk.
- **Needs a metadata match**: series ManhuaScraper could not match on its own (also flagged *Match?* on the poster). Series it is still matching are not listed.
- **Not on any site**: series not linked to any download site.

While a filter is on, its name shows above the library (click × to go back to All), the Filter button is highlighted, **Update All** becomes **Update Filtered** (it checks only the series on screen, including unmonitored ones), and the totals at the bottom are for the series on screen. If nothing matches you get a note saying the series are hidden by the filter, with a button to clear it. The library refreshes every 30 seconds while it is open, so a series moves in or out of a filter as its downloads finish.

A library of a thousand series or more stays quick: only the rows on and near the screen are drawn (the scroll bar still covers the whole library), covers load as small copies, and a refresh that finds nothing new changes nothing on the page. Coming back from a series, the library is where you left it. So that every row is the same height, a long title is cut to two lines, the Overview shows up to three lines of description, and the Table drops the *Sites* column, then *Added*, as the window gets narrower.

### Custom filters

**Filter → Custom Filters → Add Custom Filter** opens the filter builder. Give the filter a label and add conditions; a series has to match all of them. Each condition is a field, a test and a value:

| Field type | Fields | Tests |
| --- | --- | --- |
| Yes / no | Monitored, Missing chapters (monitored), Downloading, Has failures, All downloaded, Adult (18+) | is, is not |
| Choice | Status, Type, Metadata | is, is not |
| List | Genres, Authors, Artists, Sites | contains, does not contain |
| Text | Title | contains, does not contain, equals, does not equal, starts with, does not start with, ends with, does not end with |
| Number | Year, Number of sites, Chapter progress (%), Chapters, Downloaded / Missing / Queued / Failed / Locked / Ignored chapters, Chapters on no site | equals, not equal, greater than, greater than or equal, less than, less than or equal |
| Date | Added, Latest chapter out, Last checked | is before, is after, in the last, not in the last, in the next, not in the next (hours, days, weeks, months, years) |

Choices and lists take several values: a series matches when *any* of them matches, and for **is not** and **does not contain** when *none* does. So "Status is not Completed, Cancelled" leaves out both. The values offered (genres, sites, types) come from your library. A series without a date or year never matches a date test, and never "equals" a year.

Saving a filter switches the library to it. Custom filters are saved on the server, so they show on every device; which filter is on is remembered per browser. Edit or delete them under **Custom Filters**; deleting the filter in use goes back to All. Examples:

- *Ongoing manhwa with chapters to get*: Status is Ongoing, Type is manhwa, Missing chapters greater than 0.
- *Stuck*: Has failures is Yes, Last checked not in the last 2 days.
- *Nearly done*: Chapter progress (%) greater than or equal 90, All downloaded is No.

The progress bars and the totals under the library count the same way: locked, ignored and no-longer-offered chapters are left out of the total. Your choices are remembered in this browser.

The bar under each cover shows downloaded / downloadable chapters (locked chapters don't count). Its colour, also explained in the legend at the bottom of the page:

| Colour | Meaning |
| --- | --- |
| Blue | Ongoing, every available chapter downloaded |
| Green | Completed series, every chapter downloaded |
| Orange | Monitored, but chapters are missing |
| Purple | Chapters are queued or downloading |
| Red | A chapter failed to download |
| Grey | Not monitored |

A grey corner on a poster means the series is not monitored. **Update All** checks every monitored series for new chapters right away.

## Series page

The header shows the cover, status, type, authors and artists, the chapter count (and MangaUpdates' latest chapter number), the sites it is on, when it was last checked, the library folder and the description. The badge after the type (*Matched*, *Needs a match*, ...) opens the MangaUpdates entry picker; see [Metadata and sites](metadata-and-sites.md#fixing-a-wrong-match). The bookmark button next to the title (or **Monitor / Unmonitor** in the toolbar) turns monitoring on or off: a monitored series downloads new chapters by itself. The **18+ / Not 18+** chip marks the series as 18+ or not, over what MangaUpdates or MangaDex say.

Toolbar:

| Button | Does |
| --- | --- |
| Refresh | Re-index this series now and queue new chapters if it is monitored |
| Download Missing | Queue every chapter that isn't downloaded yet |
| MangaUpdates | The series page on MangaUpdates |
| Delete | Remove the series; optionally also delete the CBZ files ManhuaScraper downloaded |

Under the header, the **Sites** box lists every enabled site: which series on that site is linked, how many chapters it has, and whether it was found automatically or set by hand. **Change** searches the site (or takes a pasted link) to pick another series, **✕** stops using the site for this series, and *Preferred* picks the site tried first for this series.

Chapters are listed newest first. Long series are split into blocks of 100 chapters (like seasons in Sonarr). Click a block to open or close it; each block has its own progress bar and a button that downloads what is missing in that block. The filter above the list (All, Missing, Downloaded, Queued, Failed, Locked, Ignored, Not on a site) shows how many chapters are in each state, counted the same way as the library: *Failed* includes chapters waiting for another try, and ignored or locked chapters are never *Missing*. The *Sites* column shows which sites have each chapter; the green one is where it was downloaded from, struck through means locked there, ✎ means set by hand.

Each chapter row has a download button (or *download again* for downloaded ones, or remove-from-queue for queued ones) and **⋯** (or click the title) for the chapter's options:

- **Download / Download again**, **Delete file** (optionally also ignore it), **Ignore / Stop ignoring**,
- per site: the chapter it uses there (with a link), a list of that site's chapters around this number to pick the right one, a box to paste a chapter link, **Try first**, and **Mark wrong** to never use that site's copy. Picking another chapter downloads it again from that site.

Tick several chapters, or the box in a block's header to tick all of them, and a bar appears at the bottom to download, un-queue, ignore or delete the files of the selection.

Locked chapters (premium or early access on every site that has them) can't be downloaded until a site unlocks them. They are picked up automatically on a later check.

## Calendar

| Desktop | Phone |
| --- | --- |
| ![Calendar on desktop](screenshots/desktop-calendar.png) | ![Calendar agenda on a phone](screenshots/mobile-calendar.png) |

![Week view on desktop](screenshots/desktop-calendar-week.png)

Sites rarely say when the next chapter comes out, so the calendar shows three kinds of entries:

- **Came out** (solid): chapters released on that day, green when downloaded, orange when not yet, grey when locked or the series isn't monitored.
- **Known date** (solid blue, with a time): a chapter that is out as early access on a site that says when it turns free (Asura Scans).
- **Estimate** (dashed, `~Ch. 12`): worked out from the series' own past releases. Chapters posted within a few hours of each other count as one release, so a back-catalogue upload doesn't skew it. The usual gap is the median of the last dozen gaps; gaps close to whole weeks are rounded, so a weekly series stays on its weekday. Each estimate has a **confidence** (three dots): high for many releases at a steady rhythm, lower for few or irregular releases and for estimates further ahead. A series needs at least three dated releases in the past year.
- **Late** (dashed red): an estimate whose day has passed without a chapter.

**Delayed and on hiatus** under the calendar lists series that need attention:

- *Delayed*: the next chapter is overdue (more than about a third of its usual gap). It shows once, as *Late*, and gets no further estimates until it comes out.
- *On hiatus*: MangaUpdates or MangaDex lists the series as on hiatus (if chapters still come out on time anyway, the chapters win).
- *Probably on hiatus*: nothing for four times the usual gap (at least four weeks more than it), or nothing for 90 days when there is too little history to know the rhythm.

Completed and cancelled series get no estimates. Four views, picked in the toolbar (**Previous** / **Next** move by one month, week, day or five weeks):

- **Month**: a grid (dots on phones); tap a day for its list, and **Open day** for the Day view.
- **Week**: Monday to Sunday side by side (one day under the other on phones). Click a day's header to open it.
- **Day**: one day, grouped into *Late* (today only: every series that owes a chapter), *Known dates*, *Came out* (with the time) and *Estimated*.
- **Agenda**: the next five weeks as a list, late chapters on top.

Phones open in Agenda; the view you pick is remembered. **Options** hides unmonitored series, chapters that came out, or estimates. **iCal** gives an address (`/api/calendar.ics?apikey=...`, with your API key) to subscribe to from Apple, Google or any calendar app on your network: known dates are timed events, estimates all-day events.

The series page shows the same forecast under **Next** (and the rhythm under **Releases**), plus a *Delayed* or *Probably on hiatus* badge.

## Add New

Type a title and press **Search**: results come from MangaUpdates with their type, year and chapter count. You can also paste a MangaUpdates link, or the link of a series page on a supported site. Click **Add** on a result and choose what to monitor:

| Option | Does |
| --- | --- |
| All chapters | Download every chapter now, then new ones as they come out |
| Future chapters | Only download chapters released from now on |
| None | Index the series, download nothing (you can still download chapters by hand) |

Adding finds the series on every enabled site and merges their chapter lists, which can take a few seconds.

## Activity

- **Queue**: the chapter downloading now with its page progress, the chapters waiting, and failed chapters with **Retry** and **Retry all**. It refreshes every 2 seconds. **Check for New** runs the new-chapter check now.
- **History**: what happened, newest first: series added, new chapters found, chapters downloaded, failures. Filter by level (info, success, warning, error).

## Wanted

- **Missing**: chapters of monitored series that are on the site but not downloaded or queued.
- **Failed**: chapters of monitored series whose download failed after every retry.

Download single chapters, a selection, or everything in the list at once.

## Settings and System

The sidebar's last group is **Settings**, **Security**, **Statistics** and **System**. The tabs at the top right of these four pages list the same pages in the same order.

**Settings** has the check interval, **Show 18+ content**, the **Sites** download order (move a site up or down, switch a site off), the metadata settings (*Also look on MangaDex*, *Also look on PornhwaDB* with its API key, refresh interval), retry behaviour, **Download speed** per site (chapters and pages at once, images per second; see [Download speed](configuration.md#download-speed)), and the folders in use (these come from environment variables, see [Configuration](configuration.md)). Settings that live on the server need **Save Changes**. The *Interface* section (theme, default library view, poster size) is stored in your browser and applies right away.

**Security** has the login settings: log out (this or every other device), change the user name or password (needs the current one), and the API key with **Copy** and **New key**. See [Login and API key](security.md#settings--security).

**Import Lists** (under **Library** in the sidebar, and on the Add New page) lists your AniList, MyAnimeList, MangaUpdates, Kitsu and MangaDex lists with how many series each added, found already in the library or could not find, and when it was last read. **Add List** opens a dialog: pick the site, fill in your user name, tick the reading states and types to import, choose how new series are monitored, and press **Test** to see how many series the list has before adding it. A list's page shows every entry and what happened to it, with **Find** for entries that were not found. See [Import lists](import-lists.md).

**System** shows the version, folders, how many series are matched on MangaUpdates (and a link to the ones that need a match), the progress of a running check, what is downloading, the scheduled tasks (the check for new chapters, and the import list sync) with **Run now**, the installed sources with how many series use each, and a link to the interactive API docs at `/docs`.

## Statistics

**Statistics** (in the sidebar, or the tab between Security and System) gives an overview of the whole library:

- **Tiles**: series (monitored, complete), chapters downloaded out of those available, missing / queued / failed, library size and average chapter size, pages, and downloads in the selected period. Click a tile to jump to the matching page.
- **Downloads per day**: chapters downloaded (blue) and failed (red) per day for the last 7, 30 or 90 days or the past year. Hover or tap a day for its numbers.
- **Chapters**: how many chapters are in each state, plus locked and ignored ones.
- **Storage**: space used by ManhuaScraper's CBZ files, by other files on the same disk, and free space, plus an estimate of what the missing chapters will take. File sizes are measured at most every 10 minutes; **Measure** measures again now.
- **Series by status** (and by type), **Sites** (chapters downloaded from each site and series linked to it), **Largest series** on disk, and **Top genres**.

## For developers

The UI is three static files in `manhuascraper/static/`: `index.html` (the shell: header, sidebar, tab bar), `app.css` and `app.js`. There is no framework and no build step; FastAPI serves the files and returns `index.html` for any other path so deep links work.

- Routing is hash based (`#/series/12`). Pages are functions registered in the `routes` table in `app.js`; each renders into `#view` and may start polling timers with `every()`, which are cleared on the next navigation.
- All data comes from the [HTTP API](api.md) through the `api()` helper. A `401` answer sends the browser to `/login`.
- The login page is `login.html`, a separate small page with its own script, served without a login (with `app.css` and the favicon).
- Icons are inline SVG paths in the `ICONS` table.
- Colours, spacing and the light theme are CSS custom properties at the top of `app.css`. Breakpoints: 1024px (sidebar becomes a drawer) and 720px (phone layout with the bottom tab bar, bottom-sheet dialogs and compact tables).
- Preferences that only matter for the UI live in `localStorage` under `ms.ui`.
- The library's three views are drawn through `windowedList()` in `app.js`: above 120 items only the rows near the screen are in the page, and padding (two spacer rows in the table) stands in for the rest. It relies on **every row of a view being the same height**; the CSS of `.poster`, `.ov` and `table.list.lib` sees to that, so keep it that way when changing a card. An item is one element built from an HTML string; elements whose HTML did not change are kept across redraws.
- The library is loaded once and shared (`getLibrary()`): the header search, the pages and the 30 second refresh use the same list, one request at a time, and an unchanged `ETag` keeps the very same array so nothing is drawn again. Covers in lists go through `seriesCover(id, width)`, which asks for a [small copy](api.md#series).

`tests/test_ui.py` checks the static files, the SPA fallback, that every navigation link has a route, and the `/api/wanted` endpoint. It also has browser tests that click through every page at desktop, tablet and phone sizes, including creating the login, changing the password and logging out and in again; it runs in CI, and locally when the optional `playwright` package and a Chromium build are installed (it is skipped otherwise):

```bash
pip install playwright && playwright install chromium
pytest tests/test_ui.py
```

Set `MANHUASCRAPER_CHROMIUM=/path/to/chrome` to use a Chromium that is already installed.
