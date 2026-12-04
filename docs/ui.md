# Web UI

The web UI runs at `http://<host>:8787`. It works the same on a desktop browser and on a phone: on wide screens there is a sidebar on the left, on tablets the sidebar folds into the ☰ menu, and on phones a tab bar at the bottom gives one-tap access to Library, Add, Activity, Wanted and Settings.

| Desktop | Phone |
| --- | --- |
| ![Library on desktop](screenshots/desktop-library.png) | ![Library on a phone](screenshots/mobile-library.png) |
| ![Series page on desktop](screenshots/desktop-series.png) | ![Series page on a phone](screenshots/mobile-series.png) |

## Header

- **Search** (press <kbd>/</kbd> anywhere) finds series in your library as you type. Use the arrow keys and <kbd>Enter</kbd> to jump to one. On the Library page it also filters the grid. If nothing matches, it offers to search the sites instead.
- **Activity chip**: while a chapter downloads, the header shows which one and its page progress. Click it to open the queue.
- **Theme** button switches between dark and light. Settings > Interface also has a *System* option that follows your device.

## Library

Every series you added, in one of three views (buttons on the right of the toolbar, or **View** on a phone):

| View | Shows |
| --- | --- |
| Posters | Cover grid. Size (small, medium, large) and whether titles show are under **Options**. |
| Overview | Cover, status, author, description and progress in a list. |
| Table | One compact row per series, with source, status, progress, latest chapter and date added. |

**Sort** orders by title, latest chapter, date added, most missing, progress or chapter count. **Filter** narrows to monitored, unmonitored, ongoing, completed, series with missing chapters, or series with failed downloads. Your choices are remembered in this browser.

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

The header shows the cover, status, source, authors, latest chapter, when it was last checked, the library folder and the description. The bookmark button next to the title (or **Monitor / Unmonitor** in the toolbar) turns monitoring on or off: a monitored series downloads new chapters by itself.

Toolbar:

| Button | Does |
| --- | --- |
| Refresh | Re-index this series now and queue new chapters if it is monitored |
| Download Missing | Queue every chapter that isn't downloaded yet |
| Open Site | The series page on the source site |
| Delete | Remove the series; optionally also delete the CBZ files ManhuaScraper downloaded |

Chapters are listed newest first. Long series are split into blocks of 100 chapters (like seasons in Sonarr). Click a block to open or close it; each block has its own progress bar and a button that downloads what is missing in that block. The filter above the list (All, Missing, Downloaded, Queued, Failed, Locked) shows how many chapters are in each state.

Each chapter row has a download button (or *download again* for downloaded ones, or remove-from-queue for queued ones). Tick several chapters, or the box in a block's header to tick all of them, and a bar appears at the bottom to download or un-queue the selection.

Locked chapters (premium or early access on the site) can't be downloaded until the site unlocks them. They are picked up automatically on a later check.

## Add New

Pick a site, type a title and press **Search**, or paste the link of a series page from any supported site. Click **Add** on a result and choose what to monitor:

| Option | Does |
| --- | --- |
| All chapters | Download every chapter now, then new ones as they come out |
| Future chapters | Only download chapters released from now on |
| None | Index the series, download nothing (you can still download chapters by hand) |

Adding indexes the series and all its chapters, which can take a few seconds on long series.

## Activity

- **Queue**: the chapter downloading now with its page progress, the chapters waiting, and failed chapters with **Retry** and **Retry all**. It refreshes every 2 seconds. **Check for New** runs the new-chapter check now.
- **History**: what happened, newest first: series added, new chapters found, chapters downloaded, failures. Filter by level (info, success, warning, error).

## Wanted

- **Missing**: chapters of monitored series that are on the site but not downloaded or queued.
- **Failed**: chapters of monitored series whose download failed after every retry.

Download single chapters, a selection, or everything in the list at once.

## Settings and System

**Settings** has the check interval, retry behaviour, and the folders in use (these come from environment variables, see [Configuration](configuration.md)). Settings that live on the server need **Save Changes**. The *Interface* section (theme, default library view, poster size) is stored in your browser and applies right away.

**System** shows the version, folders, what is downloading, the scheduled check with **Run now**, the installed sources with how many series use each, and a link to the interactive API docs at `/docs`.

## For developers

The UI is three static files in `manhuascraper/static/`: `index.html` (the shell: header, sidebar, tab bar), `app.css` and `app.js`. There is no framework and no build step; FastAPI serves the files and returns `index.html` for any other path so deep links work.

- Routing is hash based (`#/series/12`). Pages are functions registered in the `routes` table in `app.js`; each renders into `#view` and may start polling timers with `every()`, which are cleared on the next navigation.
- All data comes from the [HTTP API](api.md) through the `api()` helper.
- Icons are inline SVG paths in the `ICONS` table.
- Colours, spacing and the light theme are CSS custom properties at the top of `app.css`. Breakpoints: 1024px (sidebar becomes a drawer) and 720px (phone layout with the bottom tab bar, bottom-sheet dialogs and compact tables).
- Preferences that only matter for the UI live in `localStorage` under `ms.ui`.

`tests/test_ui.py` checks the static files, the SPA fallback, that every navigation link has a route, and the `/api/wanted` endpoint. It also has a browser test that clicks through every page at a desktop and a phone size; it runs in CI, and locally when the optional `playwright` package and a Chromium build are installed (it is skipped otherwise):

```bash
pip install playwright && playwright install chromium
pytest tests/test_ui.py
```

Set `MANHUASCRAPER_CHROMIUM=/path/to/chrome` to use a Chromium that is already installed.
