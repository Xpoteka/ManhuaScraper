# Import lists

Import lists add the series you keep on another site to the library, and keep doing it: every few hours (6 by default) ManhuaScraper reads each list again and adds what is new. It works like Sonarr's import lists.

Open **Library > Import Lists** (or **Settings > Import Lists**), press **Add List**, pick where your list is, fill in your user name, press **Test** to check it, then **Add List**. The list is read right away.

ManhuaScraper never asks for a password. It reads lists that are public, by user name or by link.

## Supported sites

| Site | What to fill in | What is read | Notes |
| --- | --- | --- | --- |
| [AniList](https://anilist.co) | User name, or the link to the profile | The manga list (Reading, Planning, Completed, Paused, Dropped, Rereading and custom lists) | The list must be public, which is the AniList default. |
| [MyAnimeList](https://myanimelist.net) | User name, or the link to the list or profile. Optional *Client ID* | The manga list (Reading, Plan to Read, Completed, On Hold, Dropped) | The list must be public (the default). Without a Client ID the list is read like the list page does; if MyAnimeList ever blocks that, create a Client ID at [myanimelist.net/apiconfig](https://myanimelist.net/apiconfig) (App Type *other*) and paste it in. A Client ID is not a password. |
| [MangaUpdates](https://www.mangaupdates.com) | User name, or the link to the profile | Every public list: Reading, Wish, Complete, Unfinished, On Hold and custom lists | Make the lists public in your MangaUpdates list options. Entries carry the MangaUpdates id, so nothing needs guessing. |
| [Kitsu](https://kitsu.app) | Profile name, or the link to the profile | The manga library (Current, Planned, Completed, On Hold, Dropped) | |
| [MangaDex](https://mangadex.org) | The link to a public MDList | Every series on that list | Your followed series ("Library") need a MangaDex login, which ManhuaScraper does not ask for: put them in a public MDList instead. Most entries carry the MangaUpdates id. |

Each site is a plugin; see [Writing a list provider](#writing-a-list-provider).

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| Name | site and user | Shown in the UI and in History. |
| Import series that are | Reading, Plan to read, Completed, Paused | Reading states to import. Dropped is left out unless you tick it. MangaDex lists have no states: every series is imported. |
| Only these types | all | Manga, Manhwa, Manhua, One-shot, Other. Leave all unticked to import every type. Novels and light novels are never imported. When a list does not say the type (MangaUpdates), the type from the metadata index is used. |
| Monitor new series | All chapters | Like **Add New**: *All chapters* downloads every chapter, *Future chapters* only new ones, *None* indexes without downloading. Series already in the library are left as they are. |
| Sync this list on the schedule | on | Off keeps the list and what it added, but stops reading it. |

**Read the lists again every** (on the Import Lists page, `import_lists_interval_hours`) sets the schedule for all lists: 6 hours by default, at least 1. **Sync Now** reads a list right away; **System > Scheduled tasks** has **Run now** for all of them.

## How entries are matched

Each entry on a list is looked up once:

1. **Already in the library?** Same MangaUpdates or MangaDex id, or the same title. Then it is marked *In library* and nothing changes.
2. **Known id.** MangaUpdates lists, and MangaDex lists whose series link to MangaUpdates, are added by id.
3. **By title**, on MangaUpdates first, then on MangaDex (when *Also look on MangaDex* is on in Settings), with the same rules as the library's own matching: only a confident match is used.
4. Otherwise the entry is **Not found**. It is looked up again after *Refresh metadata every* (24 hours by default), and you can press **Find** to pick the right series yourself, or **Ignore** it.

Adding a series works like **Add New**: the details come from MangaUpdates (or MangaDex), the series is found on every download site, and its chapters are queued.

The list page shows every entry and what happened to it:

| Result | Meaning | Action |
| --- | --- | --- |
| Added | Added to the library by this list | Click the series to open it |
| In library | Was already in the library | |
| Not found | No confident match on the metadata index | **Find** picks the series by hand; **Ignore** stops trying |
| Skipped | Left out by the list's reading states or types | **Add anyway** picks the series by hand |
| Ignored | You chose not to import it | **Unignore** |
| Removed | Added once, then deleted from the library | **Add again** |
| Waiting | Not looked up yet (the sync is still running, or adding failed and is retried next time) | |

## What a sync never does

- It never adds back a series you deleted from the library (it shows as *Removed*; use **Add again** if you change your mind).
- It never deletes a series from the library when you remove it from the list. The entry just disappears from the list page.
- It never changes series that are already in the library (monitoring, sites, chapters).
- Deleting an import list keeps every series it added.

A large list takes a while the first time: each new series is looked up on MangaUpdates (about one request per second) and searched on every download site. The list page and **System** show the progress.

## Writing a list provider

A provider reads one kind of list and returns its entries. It subclasses `manhuascraper.lists.ListProvider`:

```python
from manhuascraper.lists import ListEntry, ListError, ListField, ListProvider


class MyList(ListProvider):
    key = "mylist"                       # unique, lowercase
    name = "My List Site"
    base_url = "https://mylist.example"
    description = "Shown under the site's button in the Add List dialog."
    fields = [ListField("username", "User name", "Help text under the field.", "e.g. kenny")]
    has_statuses = True                  # False when entries have no reading state

    def fetch(self, settings):
        data = self._json("GET", f"https://api.mylist.example/users/{settings['username']}/list", "this user")
        return [ListEntry(
            external_id=str(row["id"]),               # stable id on the site
            title=row["title"],
            alt_titles=row.get("synonyms", []),        # help title matching
            status="reading",                          # reading, planning, completed, paused, dropped or None
            kind="Manhwa",                             # Manga, Manhwa, Manhua, One-shot, Novel ...
            url=row["url"], cover_url=row.get("cover"),
            ids={"mangaupdates": "123"},               # optional: ids on metadata indexers skip title matching
        ) for row in data["entries"]]
```

Raise `ListError` with a sentence the user can act on ("the list is private") when the list cannot be read. `self._json` already turns 404 and 403 answers into such errors. Built-in providers live in `manhuascraper/lists/`; a separate package can register one through the `manhuascraper.lists` entry point group:

```toml
[project.entry-points."manhuascraper.lists"]
mylist = "my_package.mylist:MyList"
```

Never add a password field: read public lists, or take an API key or token the user creates on the site.
