"""One series, several sites: matching, merged chapter lists, fallback and manual fixes."""

from __future__ import annotations

import pytest
from conftest import drain
from sqlalchemy import select

from manhuascraper.db import Chapter, DownloadState, Event, IndexState, Series, SeriesSource
from manhuascraper.indexers.base import IndexerSummary
from manhuascraper.service import Conflict, MonitorMode


def chapters(lib, sid):
    with lib.Session() as s:
        return {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}


def releases(lib, sid):
    with lib.Session() as s:
        return {c.number: sorted(r.source for r in c.releases)
                for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}


def links(lib, sid):
    with lib.Session() as s:
        return {lk.source: lk.source_series_id for lk in s.scalars(select(SeriesSource).where(SeriesSource.series_id == sid))}


def series(lib, sid):
    with lib.Session() as s:
        return s.get(Series, sid)


# ------------------------------------------------------------------ adding from the indexer


def test_add_by_indexer_finds_every_site_and_merges_chapters(library, second_site):
    sid = library.add_series("1", MonitorMode.NONE)
    s = series(library, sid)
    assert s.index_state == IndexState.LINKED and s.title == "The Tower: Return?" and s.latest_chapter == 100
    assert links(library, sid) == {"demo": "tower", "demo2": "tower-two"}
    # demo has 1, 2, 3, 99 (99 locked); demo2 has 2, 3, 4
    assert releases(library, sid) == {1.0: ["demo"], 2.0: ["demo", "demo2"], 3.0: ["demo", "demo2"],
                                      4.0: ["demo2"], 99.0: ["demo"]}
    assert chapters(library, sid)[99.0].locked
    assert library.add_series("1", MonitorMode.NONE) == sid  # already in the library


def test_preferred_site_first_then_fallback(library, second_site):
    sid = library.add_series("1", MonitorMode.ALL)
    library.source("demo").http.fail_urls.add("https://demo.example/2/0.png")
    drain(library)
    ch = chapters(library, sid)
    assert {n: c.downloaded_from for n, c in ch.items() if n != 99.0} == {
        1.0: "demo", 2.0: "demo2", 3.0: "demo", 4.0: "demo2"}  # 2 failed on demo, so demo2
    assert all(c.state == DownloadState.DOWNLOADED for n, c in ch.items() if n != 99.0)


def test_series_and_chapter_preferences_change_the_order(library, second_site):
    sid = library.add_series("1", MonitorMode.NONE)
    library.update_series(sid, preferred_source="demo2")
    ch = chapters(library, sid)
    library.pin_source(ch[3.0].id, "demo")
    library.set_chapters_state([ch[2.0].id, ch[3.0].id], True)
    drain(library)
    ch = chapters(library, sid)
    assert ch[2.0].downloaded_from == "demo2" and ch[3.0].downloaded_from == "demo"
    with pytest.raises(ValueError):
        library.update_series(sid, preferred_source="nope")


def test_all_sites_failing_reports_each_error(library, second_site):
    library.app_settings.retry_failed = False
    sid = library.add_series("1", MonitorMode.NONE)
    ch = chapters(library, sid)
    library.source("demo").http.fail_urls.add("https://demo.example/2/0.png")
    library.source("demo2").http.fail_urls.add("https://two.example/2/0.png")
    library.set_chapters_state([ch[2.0].id], True)
    drain(library)
    c = chapters(library, sid)[2.0]
    assert c.state == DownloadState.FAILED and "Demo Site:" in c.error and "Demo Two:" in c.error


def test_chapter_only_on_a_site_that_locks_it_is_skipped(library, second_site):
    second_site.state2.chapters = [2.0, 3.0, 4.0, 99.0]
    sid = library.add_series("1", MonitorMode.NONE)
    assert not chapters(library, sid)[99.0].locked  # demo locks it, demo2 does not
    second_site.state2.locked = {99.0}
    library.refresh_series(sid)
    assert chapters(library, sid)[99.0].locked


def test_site_not_found_is_remembered_and_searched_again_later(library, second_site):
    second_site.state2.title = "Something Else Entirely"
    sid = library.add_series("1", MonitorMode.NONE)
    assert links(library, sid) == {"demo": "tower", "demo2": None}
    second_site.state2.title = "Tower Return"
    library.refresh_series(sid)  # searched recently: not again yet
    assert links(library, sid)["demo2"] is None
    library.refresh_series(sid, search_sources=True)
    assert links(library, sid)["demo2"] == "tower-two"


# ------------------------------------------------------------------ fixing links by hand


def test_set_source_link_by_url_and_unlink(library, second_site):
    second_site.state2.title = "Something Else Entirely"
    sid = library.add_series("1", MonitorMode.NONE)
    new = library.set_source_link(sid, "demo2", url="https://two.example/series/tower-two")
    assert new == 1 and links(library, sid)["demo2"] == "tower-two"  # chapter 4 is new
    with pytest.raises(ValueError):
        library.set_source_link(sid, "demo2", url="https://elsewhere.example/x")

    library.unlink_source(sid, "demo2")
    assert links(library, sid)["demo2"] is None
    assert releases(library, sid)[4.0] == []
    library.refresh_series(sid, search_sources=True)  # unlinked by hand: never searched again
    assert links(library, sid)["demo2"] is None

    library.research_source(sid, "demo2")  # ... until asked
    assert links(library, sid)["demo2"] is None  # the title still does not match
    second_site.state2.title = "Tower Return"
    library.research_source(sid, "demo2")
    assert links(library, sid)["demo2"] == "tower-two"


def test_set_release_picks_another_chapter_and_survives_refresh(library, second_site):
    sid = library.add_series("1", MonitorMode.NONE)
    ch3 = chapters(library, sid)[3.0]
    opts = library.chapter_options(ch3.id)
    assert [o["source"] for o in opts["sources"]] == ["demo", "demo2"]
    assert {c["number"] for c in opts["sources"][1]["candidates"]} == {2.0, 3.0, 4.0}

    library.set_release(ch3.id, "demo2", source_chapter_id="4")  # demo2 numbers it differently
    c = chapters(library, sid)[3.0]
    assert c.pinned_source == "demo2" and c.state == DownloadState.QUEUED
    library.refresh_series(sid)
    with library.Session() as s:
        rel = next(r for r in s.get(Chapter, ch3.id).releases if r.source == "demo2")
        assert (rel.source_chapter_id, rel.manual) == ("4", True)
    drain(library)
    assert chapters(library, sid)[3.0].downloaded_from == "demo2"

    library.set_release(ch3.id, "demo", url="https://demo.example/series/tower/chapter-3", redownload=False)
    with pytest.raises(ValueError):
        library.set_release(ch3.id, "demo", url="https://demo.example/series/tower/chapter-55")


def test_block_release_stops_using_a_wrong_copy(library, second_site):
    sid = library.add_series("1", MonitorMode.NONE)
    ch2 = chapters(library, sid)[2.0]
    library.block_release(ch2.id, "demo")
    library.refresh_series(sid)  # stays blocked
    library.set_chapters_state([ch2.id], True)
    drain(library)
    assert chapters(library, sid)[2.0].downloaded_from == "demo2"
    library.block_release(ch2.id, "demo", blocked=False)
    with pytest.raises(KeyError):
        library.block_release(ch2.id, "nope")


# ------------------------------------------------------------------ chapter actions


def test_ignore_and_unignore(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    ch = chapters(library, sid)
    assert library.set_ignored([ch[1.0].id, ch[99.0].id], True) == 2
    assert chapters(library, sid)[1.0].state == DownloadState.SKIPPED
    assert library.queue_missing(sid) == 0 or chapters(library, sid)[1.0].state == DownloadState.SKIPPED
    library.refresh_series(sid)
    assert chapters(library, sid)[1.0].ignored
    assert library.set_ignored([ch[1.0].id, ch[99.0].id], False) == 2
    after = chapters(library, sid)
    assert after[1.0].state == DownloadState.MISSING and after[99.0].state == DownloadState.SKIPPED  # still locked


def test_delete_chapter_file(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    ch = chapters(library, sid)
    path = library.settings.library_dir / ch[1.0].file_path
    assert path.exists()
    assert library.delete_chapter_files([ch[1.0].id]) == 1
    c = chapters(library, sid)[1.0]
    assert not path.exists() and c.state == DownloadState.MISSING and c.file_path is None
    library.delete_chapter_files([ch[2.0].id], ignore=True)
    c = chapters(library, sid)[2.0]
    assert c.ignored and c.state == DownloadState.SKIPPED


def test_redownload_from_another_site_replaces_old_named_file(library, second_site):
    sid = library.add_series("1", MonitorMode.ALL)
    drain(library)
    ch2 = chapters(library, sid)[2.0]
    old = library.settings.library_dir / ch2.file_path
    renamed = old.with_name("old naming.cbz")
    old.rename(renamed)
    with library.Session.begin() as s:
        s.get(Chapter, ch2.id).file_path = str(renamed.relative_to(library.settings.library_dir))
    library.pin_source(ch2.id, "demo2")
    library.set_chapters_state([ch2.id], True)
    drain(library)
    c = chapters(library, sid)[2.0]
    assert c.downloaded_from == "demo2" and not renamed.exists() and (library.settings.library_dir / c.file_path).exists()


# ------------------------------------------------------------------ indexer matching


def test_unclear_indexer_match_asks_for_review(library, demo_indexer):
    demo_indexer.state.results = [
        IndexerSummary("demoidx", "1", "Tower", type="Manhwa"),
        IndexerSummary("demoidx", "2", "Completely different", type="Manhua"),
    ]
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.REVIEW
    with library.Session() as s:
        assert any("pick the right" in e.message for e in s.scalars(select(Event)))
    library.link_indexer(sid, "2")
    s = series(library, sid)
    assert s.index_state == IndexState.LINKED and s.title == "Completely different"
    assert s.file_title == "The Tower: Return?"


def test_novel_entries_lose_to_the_comic(library, demo_indexer):
    demo_indexer.state.results = [
        IndexerSummary("demoidx", "5", "The Tower: Return?", type="Novel"),
        IndexerSummary("demoidx", "6", "The Tower: Return?", type="Manhwa"),
        IndexerSummary("demoidx", "7", "The Tower: Return?", type="Artbook"),
    ]
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    s = series(library, sid)
    assert s.index_state == IndexState.LINKED and s.indexer_id == "6"


def test_indexer_down_leaves_series_pending(library, demo_indexer):
    demo_indexer.state.broken = True
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert series(library, sid).index_state == IndexState.PENDING
    assert len(chapters(library, sid)) == 4  # the site still works
    demo_indexer.state.broken = False
    library.refresh_series(sid)
    assert series(library, sid).index_state == IndexState.LINKED


def test_duplicate_series_conflict_and_merge(library, second_site):
    # Two separate series in the library for the same comic (as 0.3 allowed).
    base = list(library.app_settings.disabled_sources)  # the real sites stay off
    library.app_settings.disabled_sources = [*base, "demo2"]  # a only from demo
    a = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    library.app_settings.disabled_sources = [*base, "demo"]  # b only from demo2
    b = library.add_series(source="demo2", series_id="tower-two", monitor=MonitorMode.ALL)
    library.app_settings.disabled_sources = base
    drain(library)
    assert series(library, b).index_state == IndexState.REVIEW  # the indexer entry is taken by a
    with pytest.raises(Conflict) as exc:
        library.link_indexer(b, "1")
    assert exc.value.series_id == a
    assert b != a and links(library, a) == {"demo": "tower"} and links(library, b) == {"demo2": "tower-two"}

    b_folder = library.settings.library_dir / series(library, b).folder
    library.merge_series(b, a)
    assert series(library, b) is None
    assert links(library, a) == {"demo": "tower", "demo2": "tower-two"}
    ch = chapters(library, a)
    assert sorted(ch) == [1.0, 2.0, 3.0, 4.0, 99.0]
    assert ch[4.0].state == DownloadState.DOWNLOADED and ch[4.0].file_path.startswith("The Tower Return/")
    assert (library.settings.library_dir / ch[4.0].file_path).exists()
    assert releases(library, a)[2.0] == ["demo", "demo2"]
    # b's copies of 2 and 3 stay where they were (a already had them); 4 moved.
    assert sorted(p.name for p in b_folder.glob("*.cbz")) == ["Tower Return - Ch. 0002.cbz", "Tower Return - Ch. 0003.cbz"]
    with pytest.raises(ValueError):
        library.merge_series(a, a)


def test_exact_name_with_tag_breaks_a_tie(library, demo_indexer):
    demo_indexer.state.results = [
        IndexerSummary("demoidx", "20", "Overgeared", type="Manhwa"),
        IndexerSummary("demoidx", "21", "Overgeared (Team Argo)", type="Manhwa"),
        IndexerSummary("demoidx", "22", "Overgeared (Novel)", type="Novel"),
    ]
    best, score, confident = library.match_indexer("Overgeared (Team Argo)", [])
    assert (best.indexer_id, confident) == ("21", True)
    demo_indexer.state.results = demo_indexer.state.results[:1] + [IndexerSummary("demoidx", "23", "Overgeared", type="Manhwa")]
    best, score, confident = library.match_indexer("Overgeared (Team Argo)", [])
    assert not confident  # two entries both called just "Overgeared": ask


def test_blocked_page_list_falls_back_without_waiting(library, second_site, monkeypatch):
    from manhuascraper.sources.http import HttpClient
    sid = library.add_series("1", MonitorMode.NONE)
    ch = chapters(library, sid)[2.0]
    client = HttpClient()
    client.limiter.cool_down(600, 403)
    monkeypatch.setattr(library.source("demo"), "get_pages", lambda chapter: client.get("https://demo.example/2"))
    library.set_chapters_state([ch.id], True)
    drain(library)
    assert chapters(library, sid)[2.0].downloaded_from == "demo2"
    client.close()
