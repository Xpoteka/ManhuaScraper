"""Tests for the web UI: static files, the SPA fallback, the /api/wanted endpoint, and a browser smoke test.

The browser tests need the optional `playwright` package and a Chromium build (CI installs both). They are
skipped when either is missing. Run them locally with:

    pip install playwright && playwright install chromium
    pytest tests/test_ui.py
"""

from __future__ import annotations

import os
import re
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from conftest import offline_library
from fastapi.testclient import TestClient
from sqlalchemy import select

from manhuascraper import sources
from manhuascraper.config import Settings
from manhuascraper.db import Chapter, DownloadState, IndexState, Series
from manhuascraper.service import MonitorMode
from manhuascraper.sources.base import ChapterInfo, PageInfo, SeriesDetails, SeriesStatus, SeriesSummary, Source
from manhuascraper.web import STATIC, create_app


class NoHttp:
    def get(self, url, **kw):
        raise RuntimeError("offline")

    def close(self):
        pass


class UiSite(Source):
    key = "uifake"
    name = "UI Fake"
    base_url = "https://ui.example"
    chapters = 5

    def __init__(self, http=None):
        super().__init__(NoHttp())

    def search(self, query, page=1):
        return [SeriesSummary(self.key, "one", "Series One", None, "https://ui.example/one")]

    def get_series(self, series_id):
        now = datetime.now(timezone.utc)
        chs = [ChapterInfo(self.key, series_id, f"{series_id}-{n}", float(n), f"Ch {n}", published_at=now - timedelta(days=self.chapters - n, minutes=5))
               for n in range(1, self.chapters + 1)]
        chs.append(ChapterInfo(self.key, series_id, f"{series_id}-99", 99.0, "Locked", locked=True))
        return SeriesDetails(
            source=self.key, series_id=series_id, title=f"Series {series_id.title()}", url=f"https://ui.example/{series_id}",
            cover_url=None, description="Desc", authors=["A"], artists=[], genres=["Action"],
            status=SeriesStatus.ONGOING, chapters=chs,
        )

    def get_pages(self, chapter):
        return [PageInfo(0, "https://ui.example/p.png")]


@pytest.fixture
def ui_lib(tmp_path, demo_indexer):
    sources.available()
    sources._registry["uifake"] = UiSite
    library = offline_library(tmp_path, ["uifake"])
    yield library
    library.stop()
    sources._registry.pop("uifake", None)


@pytest.fixture
def client(ui_lib):
    return TestClient(create_app(ui_lib, start_background=False, auth=False))


# ---------------------------------------------------------------------- static files and routing


def test_index_and_assets_are_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    html = r.text
    for needle in ('id="sidebar"', 'class="tabbar"', 'id="searchInput"', 'name="viewport"', "/app.js", "/app.css"):
        assert needle in html
    assert client.get("/app.js").status_code == 200
    assert "text/css" in client.get("/app.css").headers["content-type"]
    assert client.get("/favicon.svg").status_code == 200


@pytest.mark.parametrize("path", ["/series/1", "/activity/queue", "/some/deep/link"])
def test_unknown_paths_fall_back_to_the_app(client, path):
    r = client.get(path)
    assert r.status_code == 200 and 'id="view"' in r.text


def test_assets_are_versioned_and_revalidated(client):
    """After an update the browser must load the new app.js/app.css, never a cached old one."""
    from manhuascraper import __version__

    for path in ("/", "/statistics"):
        r = client.get(path)
        assert r.headers["cache-control"] == "no-cache"
        assert f'/app.js?v={__version__}"' in r.text and f'/app.css?v={__version__}"' in r.text
    for asset in (f"/app.js?v={__version__}", "/app.css"):
        r = client.get(asset)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and r.headers.get("etag")


def test_api_paths_never_fall_back_to_html(client):
    assert client.get("/api/does-not-exist").status_code == 404


def test_static_path_traversal_is_blocked(client):
    r = client.get("/..%2F..%2Fpyproject.toml")
    assert "hatchling" not in r.text


def test_every_nav_link_has_a_route():
    """Each #/ link in index.html must match one of the routes registered in app.js."""
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "app.js").read_text()
    links = set(re.findall(r'href="#(/[^"]*)"', html))
    assert links, "no nav links found"
    block = js[js.index("const routes = ["): js.index("];", js.index("const routes = ["))]
    patterns = [re.compile(p.replace("\\/", "/")) for p in re.findall(r"\[/(.+?)/,", block)]
    for link in links:
        assert any(p.match(link) for p in patterns), f"no route for {link}"


def test_settings_tabs_match_the_sidebar():
    """The tab switcher on the Settings pages lists the pages of the sidebar's Settings group, in the same order."""
    html = (STATIC / "index.html").read_text()
    js = (STATIC / "app.js").read_text()
    group = html[html.index('<a href="#/settings"'):]
    group = group[: group.index("</div>")]
    sidebar = re.findall(r'href="#(/[^"]*)"', group)
    tabs_src = js[js.index("const settingsTabs"):]
    tabs = re.findall(r'\["#(/[^"]*)", "', tabs_src[: tabs_src.index(".map")])
    assert sidebar == tabs == ["/settings", "/settings/security", "/statistics", "/system"]
    # Import lists live under Library, so their pages do not show the Settings tabs.
    assert 'settingsTabs("lists")' not in js


def test_every_spinner_turns_at_one_speed():
    css = (STATIC / "app.css").read_text()
    spins = re.findall(r"animation:\s*spin\s+([^\s;]+)", css)
    assert spins and set(spins) == {"var(--spin-speed)"}


def test_responsive_breakpoints_exist():
    css = (STATIC / "app.css").read_text()
    assert "@media (max-width: 720px)" in css and "@media (max-width: 1024px)" in css
    assert '[data-theme="light"]' in css


# ---------------------------------------------------------------------- /api/wanted


def _states(lib, mapping):
    with lib.Session.begin() as s:
        for ch in s.scalars(select(Chapter)):
            if ch.number in mapping:
                ch.state = mapping[ch.number]
                if ch.state == DownloadState.FAILED:
                    ch.error = "boom"


def test_wanted_missing_and_failed(client, ui_lib):
    ui_lib.add_series(source="uifake", series_id="one", monitor=MonitorMode.FUTURE)
    _states(ui_lib, {1.0: DownloadState.DOWNLOADED, 2.0: DownloadState.FAILED})

    missing = client.get("/api/wanted").json()
    assert missing["total"] == 3  # 3, 4, 5; not the downloaded, failed or locked ones
    assert [c["number"] for c in missing["items"]] == [5.0, 4.0, 3.0]  # newest first
    assert missing["items"][0]["series_title"] == "Series One"
    assert all(not c["locked"] for c in missing["items"])

    failed = client.get("/api/wanted", params={"kind": "failed"}).json()
    assert failed["total"] == 1 and failed["items"][0]["number"] == 2.0 and failed["items"][0]["error"] == "boom"


def test_wanted_paging(client, ui_lib):
    ui_lib.add_series(source="uifake", series_id="one", monitor=MonitorMode.FUTURE)
    p1 = client.get("/api/wanted", params={"page_size": 2}).json()
    p3 = client.get("/api/wanted", params={"page_size": 2, "page": 3}).json()
    assert p1["total"] == 5 and len(p1["items"]) == 2 and len(p3["items"]) == 1
    assert p1["page"] == 1 and p3["page"] == 3


def test_wanted_skips_unmonitored_series_unless_asked(client, ui_lib):
    ui_lib.add_series(source="uifake", series_id="one", monitor=MonitorMode.NONE)
    assert client.get("/api/wanted").json()["total"] == 0
    assert client.get("/api/wanted", params={"monitored_only": False}).json()["total"] == 5


def test_wanted_rejects_bad_input(client):
    assert client.get("/api/wanted", params={"kind": "nope"}).status_code == 422
    assert client.get("/api/wanted", params={"page": 0}).status_code == 422


# ---------------------------------------------------------------------- browser smoke test


def _chromium(p):
    paths = [os.environ.get("MANHUASCRAPER_CHROMIUM"), None, "/opt/pw-browsers/chromium"]
    for path in paths:
        try:
            return p.chromium.launch(executable_path=path) if path else p.chromium.launch()
        except Exception:
            continue
    pytest.skip("no Chromium available for Playwright")


def _serve(app):
    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, f"http://127.0.0.1:{port}"


@pytest.fixture
def live_server(ui_lib):
    ui_lib.add_series(source="uifake", series_id="one", monitor=MonitorMode.FUTURE)
    ui_lib.add_series(source="uifake", series_id="two", monitor=MonitorMode.ALL)
    server, thread, url = _serve(create_app(ui_lib, start_background=False, auth=False))
    yield url
    server.should_exit = True
    thread.join(5)


@pytest.fixture
def live_server_auth(ui_lib, monkeypatch):
    """Like live_server, but with logins on and no login made yet (a fresh install or an update from 0.x)."""
    from manhuascraper import auth

    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    ui_lib.add_series(source="uifake", series_id="one", monitor=MonitorMode.FUTURE)
    server, thread, url = _serve(create_app(ui_lib, start_background=False, auth=True))
    yield url
    server.should_exit = True
    thread.join(5)


def shot(page, viewport, name):
    """Save a screenshot when MANHUASCRAPER_SHOTS names a folder (handy for reviewing UI changes)."""
    folder = os.environ.get("MANHUASCRAPER_SHOTS")
    if folder:
        page.wait_for_timeout(350)
        page.screenshot(path=str(Path(folder) / f"{viewport['width']}x{viewport['height']}-{name}.png"))


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 820, "height": 1180}, {"width": 1180, "height": 820},
                                      {"width": 390, "height": 844}], ids=["desktop", "tablet", "tablet-landscape", "mobile"])
def test_browser_smoke(live_server, viewport):
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        # Nothing in the header overlaps, at every width (the logo used to collapse into the search box on tablets).
        overlaps = page.evaluate("""() => {
            const els = [...document.querySelectorAll('.header > button, .header .logo img, .header .logo span, .header .search, .header .activity-chip')]
                .filter(e => getComputedStyle(e).display !== 'none' && e.getBoundingClientRect().width);
            const out = [];
            for (let i = 0; i < els.length; i++) for (let j = i + 1; j < els.length; j++) {
                const a = els[i].getBoundingClientRect(), b = els[j].getBoundingClientRect();
                if (a.right > b.left + 1 && b.right > a.left + 1 && a.bottom > b.top + 1 && b.bottom > a.top + 1)
                    out.push(`${els[i].className || els[i].id} / ${els[j].className || els[j].id}`);
            }
            const toolbar = document.querySelector('.toolbar').getBoundingClientRect();
            if (toolbar.left < (document.querySelector('.sidebar').getBoundingClientRect().right - 1) && getComputedStyle(document.querySelector('.sidebar')).transform === 'none')
                out.push('toolbar under sidebar');
            if (document.documentElement.scrollWidth > innerWidth + 1) out.push('page scrolls sideways');
            return out;
        }""")
        assert not overlaps, overlaps
        shot(page, viewport, "library")
        assert page.locator(".poster").count() == 2
        mobile = viewport["width"] < 700
        assert page.locator(".tabbar").is_visible() == mobile
        assert page.locator(".sidebar").is_visible() != mobile or page.locator(".sidebar.open").count() == 0

        # The Sort and Filter dropdowns open on top of the page (on phones the toolbar scrolls
        # sideways, which used to clip them so they never showed) and filter the library.
        for menu in ("#sortMenu", "#filterMenu"):
            page.click(f"{menu} summary")
            pop = page.locator(f"{menu} .menu-pop")
            pop.wait_for(state="visible")
            page.wait_for_timeout(350)  # let the open animation finish
            box = pop.bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"] + 1
            on_top = page.evaluate(
                "([x, y]) => !!document.elementFromPoint(x, y)?.closest('.menu-pop')",
                [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2],
            )
            assert on_top, f"{menu} dropdown is hidden behind other content"
            page.keyboard.press("Escape")
            page.click(f"{menu} summary")
            page.wait_for_selector(f"{menu} .menu-pop", state="hidden")
        page.click("#filterMenu summary")
        page.click("[data-filter=unmonitored]")
        page.wait_for_selector("text=No series match")
        page.click("#filterMenu summary")
        page.click("[data-filter=all]")
        page.wait_for_selector(".poster")

        # Sorting, Sonarr-style: picking the active option again reverses it, and an arrow shows the direction.
        titles = lambda: page.locator(".poster .t").all_inner_texts()
        page.evaluate("() => { localStorage.setItem('ms.ui', JSON.stringify({sort: 'title', sortDir: 'asc'})) }")
        page.reload()
        page.wait_for_selector(".poster")
        first = titles()
        assert first == sorted(first, key=str.lower)
        page.click("#sortMenu summary")
        assert page.locator("[data-sort=title] svg").count() == 1  # arrow on the active option
        page.click("[data-sort=title]")
        page.wait_for_function("() => JSON.parse(localStorage.getItem('ms.ui')).sortDir === 'desc'")
        page.wait_for_function("t => document.querySelector('.poster .t')?.textContent === t", arg=first[-1])
        assert titles() == first[::-1]
        # The explicit Ascending / Descending choice in the same dropdown works too.
        page.click("#sortMenu summary")
        page.click("[data-sortdir=asc]")
        page.wait_for_function("t => document.querySelector('.poster .t')?.textContent === t", arg=first[0])
        assert titles() == first
        page.click("#sortMenu summary")
        shot(page, viewport, "sort-menu")
        page.click("[data-sort=added]")  # a new option starts in its own direction (newest first)
        assert page.evaluate("JSON.parse(localStorage.getItem('ms.ui')).sortDir") == "desc"

        # Switch to table view and back, the choice persists.
        page.goto(live_server + "/#/settings")
        page.click("[data-libv=table]")
        page.goto(live_server + "/#/")
        page.wait_for_selector("table.list")
        # Table headers sort too: click a header to sort by it, click again to reverse.
        page.click("th.sortable [data-sort=title]")
        page.wait_for_selector("th.sorted[aria-sort=ascending] [data-sort=title]")
        rows = page.locator("table.list tbody .poster-cell span").all_inner_texts()
        page.click("th.sortable [data-sort=title]")
        page.wait_for_selector("th.sorted[aria-sort=descending] [data-sort=title]")
        assert page.locator("table.list tbody .poster-cell span").all_inner_texts() == rows[::-1]
        shot(page, viewport, "table-sorted")
        page.goto(live_server + "/#/settings")
        page.click("[data-libv=posters]")

        # Series page: chapters, filter, select and queue.
        page.goto(live_server + "/#/series/1")
        page.wait_for_selector(".group table.list")
        # The series header fits the screen (on tablets it used to run off the right edge).
        cut = page.evaluate("""() => [...document.querySelectorAll('.hero .cover, .hero h1, .hero .facts, .hero .chips, .hero .progress, .toolbar .tbtn')]
            .filter(e => e.getBoundingClientRect().right > innerWidth + 1).map(e => e.className || e.tagName)""")
        assert not cut, f"cut off on the right: {cut}"
        shot(page, viewport, "series")
        assert page.locator(".group tbody tr").count() == 6
        page.click("[data-chf=missing]")
        assert page.locator(".group tbody tr").count() == 5
        page.locator(".group tbody input[type=checkbox]").first.check()
        page.wait_for_selector("#selBar:not([hidden])")
        page.click("#selDl")
        page.wait_for_selector(".toast.success")
        page.click("[data-chf=all]")

        # Monitor toggle.
        page.click("#mon")
        page.wait_for_selector("#mon:not(.on)")

        # Every main page renders without a script error.
        for route, selector in [("#/activity/queue", "#act h2"), ("#/activity/history", "#hist"), ("#/wanted/missing", ".page"),
                                ("#/add", "#addForm"), ("#/system", "#sys .card"),
                                ("#/statistics", "#stats .tiles"), ("#/calendar", "#cal .cal-legend")]:
            page.goto(f"{live_server}/{route}")
            page.wait_for_selector(selector)

        # Statistics: numbers, the per-day chart with a tooltip, and the range switch.
        page.goto(live_server + "/#/statistics")
        page.wait_for_selector("#stats .tile")
        assert page.locator("#stats .tile .tv").first.inner_text() == "2"  # two series
        assert page.locator("#stats .chart .col").count() == 30
        page.locator("#stats .chart .col").last.hover()
        page.wait_for_selector("#stats .chart-tip:not([hidden])")
        page.click("[data-days='7']")
        page.wait_for_function("() => document.querySelectorAll('#stats .chart .col').length === 7")
        shot(page, viewport, "statistics")

        # Header search jumps to a series.
        page.goto(live_server + "/#/history")
        page.fill("#searchInput", "two")
        page.wait_for_selector("#searchResults a")
        page.keyboard.press("Enter")
        page.wait_for_url(re.compile(r"#/series/2$"))

        # Theme toggle switches to the light theme and is remembered.
        page.click("#themeToggle")
        assert page.evaluate("document.documentElement.dataset.theme") == "light"
        page.reload()
        assert page.evaluate("document.documentElement.dataset.theme") == "light"

        browser.close()
        assert not errors, errors


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_download_speed(live_server, ui_lib, viewport):
    """The Queue shows every chapter downloading at once; Settings edits each site's download speed."""
    sync_api = pytest.importorskip("playwright.sync_api")
    jobs = [ui_lib._claim(respect_limits=False) for _ in range(2)]
    assert all(jobs)
    for job, done in zip(jobs, (3, 7)):
        p = ui_lib.active[job[0].id]
        p.done, p.total, p.bytes, p.source = done, 10, done * 2_000_000, "UI Site"
    try:
        with sync_api.sync_playwright() as pw:
            browser = _chromium(pw)
            page = browser.new_page(viewport=viewport)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            page.goto(live_server + "/#/activity/queue")
            page.wait_for_selector(".now-grid .now")
            assert page.locator(".now-grid .now").count() == 2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            shot(page, viewport, "queue-parallel")

            page.goto(live_server + "/#/settings")
            row = page.locator('[data-limits="uifake"]')
            row.wait_for()
            assert row.locator('[data-limit="chapters"]').input_value() == "5"  # 4.9.0 default
            row.locator('[data-limit="images_per_second"]').fill("15")
            row.locator('[data-limit="pages"]').fill("8")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            shot(page, viewport, "settings-speed")
            page.click("#save")
            page.wait_for_selector(".toast")
            assert ui_lib.download_limits()["uifake"] == {"chapters": 5, "pages": 8, "images_per_second": 15.0}
            assert ui_lib.app_settings.download_limits["uifake"] == {"pages": 8, "images_per_second": 15.0}
            assert not errors, errors
            browser.close()
    finally:
        for job in jobs:
            ui_lib.active.pop(job[0].id, None)


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_calendar(live_server, viewport):
    """Month and agenda views: releases that came out, estimates with a confidence, the day list and iCal."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        mobile = viewport["width"] < 700

        page.goto(live_server + "/#/calendar")
        # Phones start in the agenda, bigger screens in the month grid.
        page.wait_for_selector(".cal-list" if mobile else ".cal-month")
        if not mobile:
            assert page.locator(".cal-cell").count() in (35, 42)
            assert page.locator(".cal-ev.rel-missing, .cal-ev.rel-done").count() > 0  # chapters that came out
            assert page.locator(".cal-ev.estimate").count() > 0  # the demo series come out daily
            assert page.locator(".cal-cell.today").count() == 1
            shot(page, viewport, "calendar-month")
            page.click(".cal-cell.today .cal-date")
            page.wait_for_selector(".cal-day .cal-row")
            page.click("[data-calview=agenda]")
        page.wait_for_selector(".cal-group .cal-row")
        assert page.locator(".cal-row.estimate .conf-dots").count() > 0
        assert "Today" in page.locator(".cal-group h2").first.inner_text() or page.locator(".cal-group").count()
        shot(page, viewport, "calendar-agenda")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "page scrolls sideways"

        if mobile:
            page.click("[data-calview=month]")
            page.wait_for_selector(".cal-month")
            assert page.locator(".cal-dots i").count() > 0  # dots instead of chips on phones
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "month grid too wide"
            page.click(".cal-cell.today")
            page.wait_for_selector(".cal-day .cal-row")
            shot(page, viewport, "calendar-month")

        # Options: hide estimates.
        page.click("#calOpts summary")
        page.click("[data-opt=calEstimates]")
        page.wait_for_function("() => !document.querySelector('.cal-ev.estimate, .cal-row.estimate')")
        page.click("#calOpts summary")
        page.click("[data-opt=calEstimates]")
        page.wait_for_function("() => !!document.querySelector('.cal-ev.estimate, .cal-row.estimate')")

        # Next / previous month and back to today.
        title = page.locator("#calTitle").inner_text()
        page.click("#calNext")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent !== t", arg=title)
        page.click("#calToday")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent === t", arg=title)

        # Week view: seven days, today marked; a day header opens the Day view.
        page.click("[data-calview=week]")
        page.wait_for_selector(".cal-week")
        assert page.locator(".cal-wday").count() == 7
        assert page.locator(".cal-wday.today").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "week view too wide"
        shot(page, viewport, "calendar-week")
        week_title = page.locator("#calTitle").inner_text()
        estimates = page.locator(".cal-wday .cal-row.estimate").count()
        page.click("#calNext")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent !== t", arg=week_title)
        # Estimates start tomorrow: on the week's last day (a Sunday) they are all in the next week.
        if not estimates:
            page.wait_for_selector(".cal-wday .cal-row.estimate")
        page.click("#calToday")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent === t", arg=week_title)
        page.click(".cal-wday.today .cal-wday-head")
        page.wait_for_selector("[data-calview=day].on")
        # Day view: today's releases grouped, with their time; Next moves one day.
        page.wait_for_selector(".cal-group h2:has-text('Came out')")
        assert page.locator(".cal-row.rel-missing, .cal-row.rel-done").count() == 2
        shot(page, viewport, "calendar-day")
        day_title = page.locator("#calTitle").inner_text()
        page.click("#calNext")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent !== t", arg=day_title)
        page.wait_for_selector(".cal-group h2:has-text('Estimated')")
        assert page.locator(".cal-row.estimate").count() == 2
        page.click("#calToday")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent === t", arg=day_title)
        page.click("[data-calview=month]")
        page.wait_for_selector(".cal-month")
        page.click(".cal-cell.today .cal-date")
        page.click(".cal-day [data-openday]")
        page.wait_for_function("t => document.querySelector('#calTitle').textContent === t", arg=day_title)

        # iCal subscription address.
        page.click("#calIcal")
        page.wait_for_selector("#icalUrl")
        assert page.input_value("#icalUrl").endswith("/api/calendar.ics")
        page.check("#icalUnmon")
        assert page.input_value("#icalUrl").endswith("?unmonitored=true")
        page.keyboard.press("Escape")

        # The series page shows the next chapter.
        page.goto(live_server + "/#/series/1")
        page.wait_for_selector(".hero .facts")
        facts = page.locator(".hero .facts").inner_text().lower()
        assert "next" in facts and "~ch. 100" in facts and "every day" in facts

        assert not errors, errors
        browser.close()


class UiList:
    """Registered as an import list provider for the browser test."""

    @staticmethod
    def make():
        from manhuascraper.lists.base import ListEntry, ListField, ListProvider

        class _UiList(ListProvider):
            key = "uilist"
            name = "UI List"
            base_url = "https://list.example"
            description = "A list for the browser test."
            fields = [ListField("username", "User name", "Your name there.", "e.g. kenny")]

            def __init__(self, http=None):
                super().__init__(NoHttp())

            def fetch(self, settings):
                return [ListEntry("t", "The Tower: Return?", status="reading", kind="Manhwa"),
                        ListEntry("u", "Unknown Comic", status="reading", kind="Manhua"),
                        ListEntry("d", "Dropped One", status="dropped", kind="Manga")]

        return _UiList


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_import_lists(live_server, ui_lib, viewport):
    """Add an import list, test it, sync it, and fix an entry that was not found."""
    sync_api = pytest.importorskip("playwright.sync_api")
    from manhuascraper import lists

    lists.available()
    lists._registry["uilist"] = UiList.make()
    try:
        with sync_api.sync_playwright() as pw:
            browser = _chromium(pw)
            page = browser.new_page(viewport=viewport)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            page.goto(live_server + "/#/settings/lists")
            page.wait_for_selector("#addList2")
            shot(page, viewport, "lists-empty")
            page.click("#addList")
            page.click("[data-prov=uilist]")
            page.fill("[name=f_username]", "kenny")
            page.click("#lTest")
            page.wait_for_selector(".test-out.ok")
            assert "Found 3 series" in page.inner_text(".test-out")
            shot(page, viewport, "lists-add")
            page.click("#lSave")
            page.wait_for_selector(".list-card")
            for _ in range(100):
                if not ui_lib.import_lists.running:
                    break
                time.sleep(0.05)
            page.wait_for_function("() => document.querySelector('.list-counts')?.textContent.includes('not found')")
            shot(page, viewport, "lists")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

            page.click(".list-card")
            page.wait_for_selector("table.list.items")
            assert page.locator("table.list.items tbody tr").count() == 3
            shot(page, viewport, "list-items")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            page.click("tr:has-text('Unknown Comic') [data-act=find]")
            page.wait_for_selector("#mxRes [data-pick]")
            shot(page, viewport, "list-find")
            page.click("#mxRes [data-pick]")
            page.wait_for_selector(".toast.success")
            with ui_lib.Session() as session:
                from manhuascraper.db import ImportListItem
                states = {i.external_id: i.state.value for i in session.scalars(select(ImportListItem))}
            assert states["u"] in ("added", "existing") and states["d"] == "filtered"

            page.click("#edit")
            page.wait_for_selector("#listForm")
            page.click("[data-st=dropped]")
            page.click("#lSave")
            page.wait_for_selector(".toast.success")

            page.goto(live_server + "/#/system")
            page.wait_for_selector("#runLists")
            assert not errors, errors
            browser.close()
    finally:
        lists._registry.pop("uilist", None)


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_login(live_server_auth, viewport):
    """First visit after the update: create the login, use the app, log out, log in again."""
    sync_api = pytest.importorskip("playwright.sync_api")
    url = live_server_auth
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        # A deep link goes to the setup page first, and comes back to the same page afterwards.
        page.goto(url + "/#/calendar")
        page.wait_for_selector("#form:not([hidden])")
        assert page.url.startswith(url + "/login")
        assert page.locator("h1").inner_text() == "Create your login"
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "login page scrolls sideways"
        shot(page, viewport, "setup")
        page.fill("#username", "reader")
        page.fill("#password", "correct horse")
        page.fill("#confirm", "something else")
        page.click("#submit")
        page.wait_for_selector("#error:not([hidden])")
        assert "not the same" in page.inner_text("#error")
        page.fill("#confirm", "correct horse")
        page.click("#submit")
        page.wait_for_url(url + "/#/calendar")
        page.wait_for_selector(".cal-cell, .cal-group, .cal-agenda", state="attached")

        # The calendar feed address carries the API key, which Settings > Security shows.
        page.click("#calIcal")
        page.wait_for_selector("#icalUrl")
        feed = page.input_value("#icalUrl")
        key = re.search(r"apikey=([0-9a-f]{32})", feed).group(1)
        page.check("#icalUnmon")
        assert page.input_value("#icalUrl").endswith(f"?apikey={key}&unmonitored=true")
        page.keyboard.press("Escape")
        page.goto(url + "/#/settings/security")
        page.wait_for_selector("#apiKey")
        assert page.input_value("#apiKey") == key
        assert "reader" in page.inner_text("#whoami")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "security page scrolls sideways"
        shot(page, viewport, "security")

        # Change the password: needs the current one, and keeps this browser logged in.
        page.fill("#credForm [name=password]", "a new password")
        page.fill("#credForm [name=confirm]", "a new password")
        page.click("#saveCred")
        page.wait_for_selector(".toast.error")
        page.fill("#credForm [name=current]", "correct horse")
        page.click("#saveCred")
        page.wait_for_selector(".toast.success")
        page.goto(url + "/#/")
        page.wait_for_selector(".poster")

        # Log out with the header button, then log in again.
        assert page.is_visible("#logoutBtn")
        page.click("#logoutBtn")
        page.wait_for_url(url + "/login")
        page.wait_for_selector("#form:not([hidden])")
        assert page.locator("h1").inner_text() == "Log in"
        shot(page, viewport, "login")
        page.fill("#username", "reader")
        page.fill("#password", "correct horse")  # the old password
        page.click("#submit")
        page.wait_for_selector("#error:not([hidden])")
        assert "Wrong" in page.inner_text("#error")
        page.fill("#password", "a new password")
        page.click("#submit")
        page.wait_for_url(url + "/")
        page.wait_for_selector(".poster")

        assert not errors, errors
        browser.close()


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}])
def test_browser_library_filters(live_server, ui_lib, viewport):
    """Series One has chapters nobody queued (missing); Series Two has all of its chapters in the queue."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        titles = lambda: sorted(page.locator(".poster .t").all_inner_texts())

        def pick(key):
            page.click("#filterMenu summary")
            pop = page.locator("#filterMenu .menu-pop")
            pop.wait_for(state="visible")
            item = page.locator(f"[data-filter={key}]")
            item.scroll_into_view_if_needed()
            box = pop.bounding_box()
            assert box["y"] + box["height"] <= viewport["height"] + 1 or page.evaluate(
                "() => { const p = document.querySelector('#filterMenu .menu-pop'); return p.scrollHeight > p.clientHeight }"), \
                "the filter menu runs off the screen"
            item.click()
            # The library redraws once the new list is in; the picked filter then carries the check mark.
            page.wait_for_selector(f"[data-filter={key}] .check svg", state="attached")

        pick("missing")
        assert titles() == ["Series One"]
        pick("queued")
        assert titles() == ["Series Two"]
        pick("downloaded")
        page.wait_for_selector("text=No series match")
        pick("ongoing")
        assert titles() == ["Series One", "Series Two"]
        pick("all")
        assert page.locator("#libFooter").inner_text().count("5 missing") == 1  # only Series One's chapters

        _states(ui_lib, {n: DownloadState.DOWNLOADED for n in (1.0, 2.0, 3.0, 4.0, 5.0)})
        page.reload()
        page.wait_for_selector(".poster")
        pick("downloaded")
        assert titles() == ["Series One", "Series Two"]
        pick("all")
        browser.close()
        assert not errors, errors


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_custom_filters(live_server, ui_lib, viewport):
    """Sonarr's custom filters: build one, it is picked and remembered, edit it, delete it (back to All)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        titles = lambda: sorted(page.locator(".poster .t").all_inner_texts())
        assert page.locator("#checkLabel").inner_text() == "Update All"

        # No custom filters yet: "Custom Filters" opens the builder straight away.
        page.click("#filterMenu summary")
        page.click("[data-custom-filters]")
        page.wait_for_selector(".modal .cf-cond")
        assert page.locator(".modal-head h3").inner_text() == "Add Custom Filter"
        page.click("#cfSave")
        assert "label" in page.locator("#cfError").inner_text()
        page.fill("#cfLabel", "Only One")
        page.select_option("[data-field='0']", "title")
        assert page.locator("[data-op='0']").input_value() == "contains"
        page.fill("[data-text='0']", "one")
        page.keyboard.press("Enter")
        page.wait_for_selector(".modal .tag")
        # A second condition: monitored is yes.
        page.click("[data-addrow='0']")
        page.select_option("[data-field='1']", "monitored")
        shot(page, viewport, "filter-builder")
        page.click("#cfSave")
        page.wait_for_selector(".modal-bg", state="detached")

        # Saving picks the new filter, like Sonarr.
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 1")
        assert titles() == ["Series One"]
        assert "Only One" in page.locator(".filter-chip").inner_text()
        assert page.locator("#checkLabel").inner_text() == "Update Filtered"
        assert "1 of 2 series" in page.locator("#libFooter").inner_text()
        assert page.locator("#filterBtn.on").count() == 1

        # It is remembered, and listed under the predefined filters with its count.
        page.reload()
        page.wait_for_selector(".poster")
        assert titles() == ["Series One"]
        page.click("#filterMenu summary")
        custom = page.locator("#filterMenu button[data-filter]").filter(has_text="Only One")
        assert custom.count() == 1 and custom.locator(".count").inner_text() == "1"
        shot(page, viewport, "filter-menu")

        # Edit: look for "two" instead.
        page.click("[data-custom-filters]")
        page.wait_for_selector(".cf-row")
        page.click("[data-edit]")
        page.wait_for_selector(".modal .cf-cond")
        assert page.locator("#cfLabel").input_value() == "Only One"
        page.click("[data-untag='0:0']")
        page.fill("[data-text='0']", "two")
        page.fill("#cfLabel", "Only Two")
        page.click("#cfSave")  # the typed text counts even without Enter
        page.wait_for_function("() => document.querySelector('.poster .t')?.textContent === 'Series Two'")
        assert titles() == ["Series Two"]

        # Clearing from the chip goes back to All; picking the custom filter again from the menu works.
        page.click("#clearChip")
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 2")
        page.click("#filterMenu summary")
        page.locator("#filterMenu button[data-filter]").filter(has_text="Only Two").click()
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 1")

        # Delete it while it is in use: the library goes back to All.
        page.click("#filterMenu summary")
        page.click("[data-custom-filters]")
        page.click("[data-del]")
        page.click("#cOk")
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 2")
        assert page.evaluate("JSON.parse(localStorage.getItem('ms.ui')).filter") == "all"
        assert page.locator(".filter-chip").count() == 0
        page.click("#filterMenu summary")
        assert page.locator("#filterMenu").inner_text().count("Only Two") == 0
        browser.close()
        assert not errors, errors


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}])
def test_browser_series_page_chapter_tabs_match_the_library(live_server, ui_lib, viewport):
    """The chapter tabs on the series page count chapters the way the library and its filters do."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with ui_lib.Session.begin() as s:
        chs = {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == 1))}
        chs[1.0].state = DownloadState.DOWNLOADED
        chs[2.0].state, chs[2.0].error = DownloadState.QUEUED, "boom"  # failed once, waiting for a retry
        chs[3.0].state, chs[3.0].ignored = DownloadState.MISSING, True
        chs[4.0].state = DownloadState.FAILED
    client = TestClient(create_app(ui_lib, start_background=False, auth=False))
    counts = client.get("/api/series/1").json()
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        page.goto(live_server + "/#/series/1")
        page.wait_for_selector("#chFilter button")
        tab = lambda k: int(page.locator(f"[data-chf={k}] .count").inner_text()) if page.locator(f"[data-chf={k}]").count() else 0
        assert tab("missing") == counts["missing_count"] == 1  # chapter 5 only: 3 is ignored
        assert tab("ignored") == counts["ignored_count"] == 1
        assert tab("downloaded") == counts["downloaded_count"] == 1
        assert tab("failed") == counts["failed_count"] + counts["retrying_count"] == 2
        assert tab("locked") == counts["locked_count"] == 1
        bar = page.locator(".hero .progress b").inner_text()
        assert bar == f"{counts['downloaded_count']} / {counts['available_count']}"
        browser.close()


def test_browser_library_redraws_when_downloads_finish(live_server, ui_lib):
    """The library refreshes every 30 s; a series leaves "Missing chapters" once its chapters are in (it used to
    fetch the new data and keep showing the old)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport={"width": 1366, "height": 850})
        page.clock.install()
        page.add_init_script("localStorage.setItem('ms.ui', JSON.stringify({filter: 'missing'}))")
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        assert page.locator(".poster .t").all_inner_texts() == ["Series One"]
        _states(ui_lib, {n: DownloadState.DOWNLOADED for n in (1.0, 2.0, 3.0, 4.0, 5.0)})
        page.clock.run_for(31_000)
        page.wait_for_selector("text=No series match")
        assert "hidden by the applied filter" in page.locator("#grid").inner_text()
        browser.close()


def test_browser_a_slow_library_redraw_does_not_cover_the_next_page(live_server):
    """Sorting redraws the library; if the user opens another page before that finishes, the library must not
    be drawn over it (seen in CI: Settings vanished under a late library redraw)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport={"width": 1366, "height": 850})
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")

        page.evaluate("""() => { const f = window.fetch; window.fetch = (u, ...a) =>
            /api\\/(series|filters)/.test(u) ? new Promise(r => setTimeout(r, 1500)).then(() => f(u, ...a)) : f(u, ...a); }""")
        page.click("#sortMenu summary")
        page.click("[data-sort=added]")
        page.goto(live_server + "/#/settings")
        page.wait_for_selector("[data-libv=table]")
        page.wait_for_timeout(3500)
        assert page.locator("[data-libv=table]").count() == 1 and page.locator(".poster").count() == 0
        browser.close()


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_adult_toggle(live_server, ui_lib, viewport):
    """The 18+ button in the header hides and shows 18+ series; a series can be marked 18+ on its page."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(live_server + "/#/series/2")
        page.wait_for_selector("#adultMark")
        assert page.locator("#adultMark").inner_text() == "Not 18+"
        page.click("#adultMark")
        page.wait_for_selector("#adultMark.adult")
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        assert page.locator(".poster .pill.adult").count() == 1
        toggle = page.locator("#adultToggle")
        assert toggle.is_visible() and "on" in toggle.get_attribute("class")
        shot(page, viewport, "adult-shown")

        toggle.click()
        page.wait_for_function("document.querySelectorAll('.poster').length === 1")
        assert "on" not in toggle.get_attribute("class")
        assert ui_lib.app_settings.show_adult is False
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        shot(page, viewport, "adult-hidden")

        page.goto(live_server + "/#/settings")
        page.wait_for_selector('input[name="show_adult"]', state="attached")
        assert not page.locator('input[name="show_adult"]').is_checked()
        page.locator('input[name="show_adult"] + span').click()
        page.click("#save")
        page.wait_for_selector(".toast")
        page.wait_for_function("document.querySelector('#adultToggle').classList.contains('on')")
        assert ui_lib.app_settings.show_adult is True
        assert not errors, errors
        browser.close()


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
def test_browser_logo_taps_switch_adult_content_with_the_button_hidden(live_server, ui_lib, viewport):
    """With the 18+ button off in Settings it is gone from the header; three quick taps on the logo still switch."""
    sync_api = pytest.importorskip("playwright.sync_api")
    ui_lib.save_app_settings(adult_button=False)
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(live_server + "/#/calendar")
        page.wait_for_function("document.querySelector('#sidebarFoot').textContent.startsWith('v')")
        assert not page.locator("#adultToggle").is_visible()

        page.click(".logo")  # one tap is just the way home
        page.wait_for_selector(".poster")
        page.wait_for_timeout(800)
        assert ui_lib.app_settings.show_adult is True

        page.click(".logo", click_count=3, delay=60)
        page.wait_for_selector(".toast")
        assert ui_lib.app_settings.show_adult is False
        page.wait_for_timeout(800)
        page.click(".logo", click_count=3, delay=60)
        page.wait_for_function("document.querySelectorAll('.toast').length && [...document.querySelectorAll('.toast')].some(t => t.textContent.includes('shown'))")
        assert ui_lib.app_settings.show_adult is True
        assert not page.locator("#adultToggle").is_visible()

        page.goto(live_server + "/#/settings")
        page.wait_for_selector('input[name="adult_button"]', state="attached")
        assert not page.locator('input[name="adult_button"]').is_checked()
        page.locator('input[name="adult_button"] + span').click()
        page.click("#save")
        page.wait_for_selector("#adultToggle:not([hidden])")
        assert ui_lib.app_settings.adult_button is True
        assert not errors, errors
        browser.close()


def test_browser_deleting_the_filter_in_use_takes_it_off_the_menu_at_once(live_server, ui_lib):
    """The library went back to All before the new list of filters was in: opened right then (a slow answer, a
    busy machine: seen in CI), the Filter menu still offered the deleted filter until it was closed."""
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        page.evaluate("""async () => { const r = await fetch('/api/customfilter', {method: 'POST', headers: {'content-type': 'application/json'},
            body: JSON.stringify({label: 'Only Two', filters: [{key: 'title', type: 'contains', value: ['two']}]})});
            localStorage.setItem('ms.ui', JSON.stringify({filter: (await r.json()).id})); }""")
        page.reload()
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 1")
        page.evaluate("""() => { const f = window.fetch; window.fetch = (u, ...a) =>
            /api\\/filters/.test(u) ? new Promise(r => setTimeout(r, 600)).then(() => f(u, ...a)) : f(u, ...a); }""")
        page.click("#filterMenu summary")
        page.click("[data-custom-filters]")
        page.click("[data-del]")
        page.click("#cOk")
        page.wait_for_function("() => document.querySelectorAll('.poster').length === 2")
        assert page.evaluate("JSON.parse(localStorage.getItem('ms.ui')).filter") == "all"
        assert page.locator(".filter-chip").count() == 0
        page.click("#filterMenu summary")
        assert page.locator("#filterMenu").inner_text().count("Only Two") == 0
        browser.close()


# ---------------------------------------------------------------------- a long library

LONG_VIEWS = {  # view: (one item, its title)
    "posters": (".poster", ".t"),
    "overview": (".ov", "h3"),
    "table": ("table.list tbody tr:not(.win-pad)", ".poster-cell > span"),
}


def _bulk(lib, n):
    """A long library, written straight to the database (adding that many series through a site takes a while).
    Some titles are long and every description is: rows must come out the same height all the same."""
    with lib.Session.begin() as s:
        for i in range(n):
            long = " and the Very Long Name That Goes On and On Without End" if i % 7 == 0 else ""
            series = Series(indexer="demoidx", indexer_id=f"bulk-{i}", index_state=IndexState.LINKED, title=f"Bulk {i:04d}{long}",
                            library_title=f"Bulk {i:04d}", status=SeriesStatus.ONGOING, monitored=True, folder=f"Bulk {i:04d}",
                            authors=["Someone"], series_type="Manhwa", description="Words and more words. " * (i % 5) * 12)
            series.chapters = [Chapter(number=float(k), title=f"Ch {k}", state=DownloadState.DOWNLOADED if k == 1 else DownloadState.MISSING)
                               for k in (1, 2)]
            s.add(series)


IN_VIEW = """sel => { const el = [...document.querySelectorAll(sel)].find(e => { const r = e.getBoundingClientRect();
    return r.top > 170 && r.bottom < innerHeight - 70; }); return el ? (el.matches('a') ? el : el.querySelector('a')).getAttribute('href') : null; }"""


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 850}, {"width": 390, "height": 844}], ids=["desktop", "mobile"])
@pytest.mark.parametrize("view", list(LONG_VIEWS))
def test_browser_a_long_library_draws_only_what_is_on_screen(live_server, ui_lib, viewport, view):
    """With hundreds of series only the rows near the screen are in the page, the page is as tall as if all were,
    and scrolling, searching, sorting and coming back from a series all land on the right rows."""
    sync_api = pytest.importorskip("playwright.sync_api")
    _bulk(ui_lib, 400)
    item, title = LONG_VIEWS[view]
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport=viewport)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(f"localStorage.getItem('ms.ui') || localStorage.setItem('ms.ui', JSON.stringify({{libView: '{view}'}}))")
        page.goto(live_server + "/#/")
        page.wait_for_selector(item)
        titles = lambda: page.locator(f"{item} {title}").all_inner_texts()
        drawn = lambda: page.locator(item).count()

        assert 0 < drawn() < 120, "every series was drawn"
        assert titles()[0].startswith("Bulk 0000") and "402 series" in page.locator("#libFooter").inner_text()
        # Every row is the same height, long titles and descriptions or not; the page is as tall as the whole list.
        rows = page.evaluate("""sel => { const r = [...document.querySelectorAll(sel)].map(e => e.getBoundingClientRect());
            const tops = [...new Set(r.map(x => Math.round(x.top)))].sort((a, b) => a - b);
            return { heights: r.map(x => x.height), perRow: r.filter(x => Math.abs(x.top - r[0].top) < 1).length, stride: tops[2] - tops[1] }; }""", item)
        assert max(rows["heights"]) - min(rows["heights"]) <= 1.5, rows["heights"]
        height = page.evaluate("document.documentElement.scrollHeight")
        assert height > (402 / rows["perRow"]) * rows["stride"] * 0.98
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

        # The end of the list is the end of the library.
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_function("([sel, t]) => [...document.querySelectorAll(sel + ' ' + t)].pop()?.textContent.includes('Series Two')", arg=[item, title])
        assert drawn() < 120 and not titles()[0].startswith("Bulk 0000")
        assert abs(page.evaluate("document.documentElement.scrollHeight") - height) <= 2

        # Open a series from the middle and come back: the library is where it was left, at once.
        page.evaluate("window.scrollTo(0, Math.round(document.documentElement.scrollHeight * 0.5))")
        page.wait_for_function(IN_VIEW, arg=item)
        href = page.evaluate(IN_VIEW, item)
        left_at = page.evaluate("Math.round(scrollY)")
        page.click(f"a[href='{href}']", position={"x": 12, "y": 12})
        page.wait_for_selector(".hero")
        page.go_back()
        page.wait_for_selector(item)
        page.wait_for_function("y => Math.abs(scrollY - y) <= 2", arg=left_at)
        box = page.locator(f"a[href='{href}']").bounding_box()
        assert box and 0 <= box["y"] < viewport["height"], "the series that was opened is not on screen"
        assert drawn() < 120

        # A search short enough is drawn whole; clearing it brings the long list back.
        page.fill("#searchInput", "Bulk 03")
        page.wait_for_function("sel => document.querySelectorAll(sel).length === 100", arg=item)
        assert all(t.startswith("Bulk 03") for t in titles())
        page.press("#searchInput", "Escape")
        page.wait_for_function("sel => document.querySelectorAll(sel).length < 100", arg=item)
        assert "402 series" in page.locator("#libFooter").inner_text()

        # Sorting the other way round puts the last series first.
        page.evaluate("window.scrollTo(0, 0)")
        page.click("#sortMenu summary")
        page.click("#sortMenu [data-sort=title]")
        page.wait_for_function("([sel, t]) => document.querySelector(sel + ' ' + t)?.textContent.includes('Series Two')", arg=[item, title])
        assert drawn() < 120
        browser.close()
        assert not errors, errors


def test_browser_the_30_s_refresh_leaves_an_unchanged_library_alone(live_server, ui_lib):
    """Nothing changed on the server: nothing is drawn again and the page stays put. One series changed: its
    card is drawn again, the others stay the very same elements."""
    sync_api = pytest.importorskip("playwright.sync_api")
    _bulk(ui_lib, 300)
    with sync_api.sync_playwright() as p:
        browser = _chromium(p)
        page = browser.new_page(viewport={"width": 1366, "height": 850})
        page.clock.install()
        page.goto(live_server + "/#/")
        page.wait_for_selector(".poster")
        page.evaluate("window.scrollTo(0, 4000)")
        page.wait_for_function("document.querySelector('.poster').getBoundingClientRect().top < 0")
        page.wait_for_function(IN_VIEW, arg=".poster")
        hrefs = page.evaluate("""() => { const on = [...document.querySelectorAll('.poster')].filter(e => { const r = e.getBoundingClientRect();
            return r.top > 0 && r.bottom < innerHeight; }); on.forEach(e => { e.dataset.kept = '1'; }); return on.map(e => e.getAttribute('href')); }""")
        assert len(hrefs) >= 2
        requests = []
        page.on("response", lambda r: requests.append((r.status, r.url)) if "/api/series?" in r.url else None)

        page.clock.run_for(31_000)
        page.wait_for_timeout(400)
        assert requests, "the library was not asked for again"
        assert page.evaluate("Math.round(scrollY)") == 4000
        assert page.locator(".poster[data-kept]").count() == len(hrefs)

        sid = int(hrefs[0].rsplit("/", 1)[1])
        with ui_lib.Session.begin() as s:
            for ch in s.scalars(select(Chapter).where(Chapter.series_id == sid)):
                ch.state = DownloadState.DOWNLOADED
        page.clock.run_for(31_000)
        page.wait_for_function("h => document.querySelector(`.poster[href='${h}'] .progress`)?.textContent.trim() === '2 / 2'", arg=hrefs[0])
        assert page.evaluate("Math.round(scrollY)") == 4000
        assert page.locator(f".poster[href='{hrefs[0]}'][data-kept]").count() == 0   # this one was drawn again
        assert page.locator(".poster[data-kept]").count() == len(hrefs) - 1          # the others were not touched
        browser.close()

