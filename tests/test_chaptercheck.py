"""A site cannot invent chapters: the indexer and the other sites decide which ones exist."""

from __future__ import annotations

from conftest import drain
from sqlalchemy import select

from manhuascraper import chaptercheck
from manhuascraper.db import Chapter, DownloadState, Event, SeriesSource
from manhuascraper.service import MonitorMode

# ------------------------------------------------------------------ the rule itself


def test_one_site_far_ahead_of_indexer_and_other_sites_is_suspect():
    # Magical Girls Never Surrender!: MangaUpdates 15, five sites 1-16, Manhwa18.com 1-145.
    good = [float(n) for n in range(1, 17)]
    lists = {k: good for k in ("manga18fx", "manhwa18cc", "hentai20", "hentara")}
    lists["manhwa18com"] = [float(n) for n in range(1, 146)]
    v = chaptercheck.check(15.0, lists, {"manga18fx": "manga18", "manhwa18cc": "manga18"})
    assert v.confirmed == 16 and v.suspect == {"manhwa18com": 145}
    assert not v.rejects("manhwa18com", 16) and v.rejects("manhwa18com", 17)
    assert not v.rejects("hentai20", 17)
    assert "up to 145" in v.warning("manhwa18com", "MangaUpdates", 15.0)
    assert v.warning("hentai20", "MangaUpdates", 15.0) is None


def test_a_site_a_few_chapters_ahead_is_fine():
    v = chaptercheck.check(15.0, {"a": range(1, 21), "b": range(1, 17)})
    assert v.confirmed == 16 and not v.suspect  # 20 <= 16 + 5
    v = chaptercheck.check(100.0, {"a": range(1, 120)})
    assert not v.suspect  # 119 <= 100 + 20


def test_sister_sites_do_not_vouch_for_each_other():
    junk = [float(n) for n in range(1, 146)]
    v = chaptercheck.check(15.0, {"manga18fx": junk, "manhwa18cc": junk, "hentai20": range(1, 17)},
                           {"manga18fx": "manga18", "manhwa18cc": "manga18"})
    assert v.confirmed == 16 and set(v.suspect) == {"manga18fx", "manhwa18cc"}
    v = chaptercheck.check(15.0, {"manga18fx": junk, "hentai20": junk})
    assert v.confirmed == 145 and not v.suspect  # two independent sites agree


def test_nothing_to_compare_with_means_nothing_is_cut():
    assert not chaptercheck.check(None, {"a": range(1, 300)}).suspect
    assert not chaptercheck.check(None, {}).suspect


def test_a_trusted_site_is_never_cut_and_vouches_for_its_chapters():
    v = chaptercheck.check(15.0, {"a": range(1, 146), "b": range(1, 17)}, trusted={"a"})
    assert not v.suspect and v.confirmed == 145


# ------------------------------------------------------------------ in the library


def chapters(lib, sid):
    with lib.Session() as s:
        return {c.number: c for c in s.scalars(select(Chapter).where(Chapter.series_id == sid))}


def link(lib, sid, key):
    with lib.Session() as s:
        return s.scalar(select(SeriesSource).where(SeriesSource.series_id == sid, SeriesSource.source == key))


def test_extra_chapters_from_one_site_are_not_added(library, second_site, demo_indexer):
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    from conftest import DemoSite
    DemoSite.state.chapters = [float(n) for n in range(1, 146)]
    DemoSite.state.locked = set()
    sid = library.add_series("1", MonitorMode.ALL)
    ch = chapters(library, sid)
    assert sorted(ch) == [float(n) for n in range(1, 17)]
    with library.Session() as s:
        assert sorted(r.source for r in s.get(Chapter, ch[16.0].id).releases) == ["demo", "demo2"]
    lk = link(library, sid, "demo")
    assert lk.warning and "up to 145" in lk.warning
    assert link(library, sid, "demo2").warning is None
    with library.Session() as s:
        assert any("lists chapters up to 145" in e.message for e in s.scalars(select(Event)))


def test_refresh_removes_junk_already_in_the_library(library, second_site, demo_indexer):
    from conftest import DemoSite
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.locked = set()
    sid = library.add_series("1", MonitorMode.NONE)
    # Like 3.1.0 did: the junk got in, and some of it was queued and downloaded.
    DemoSite.state.chapters = [float(n) for n in range(1, 146)]
    library._chapter_verdict = lambda s, fetched=None: chaptercheck.Verdict()  # the old behaviour
    library.refresh_series(sid, queue_new=False)
    assert len(chapters(library, sid)) == 145
    library.set_chapters_state([c.id for n, c in chapters(library, sid).items() if n in (17.0, 18.0, 30.0)], True)
    library.set_chapters_state([chapters(library, sid)[30.0].id], False)
    drain(library)
    assert chapters(library, sid)[17.0].state == DownloadState.DOWNLOADED
    del library._chapter_verdict

    library.refresh_series(sid)
    ch = chapters(library, sid)
    # Downloaded ones stay (with their files) until removed on purpose; the rest is gone.
    assert sorted(ch) == [float(n) for n in range(1, 19)]
    assert link(library, sid, "demo").warning

    report = library.check_chapters(dry_run=True)
    assert report["series"][0]["kept_downloaded"] == [17.0, 18.0] and report["removed"] == 0
    report = library.check_chapters(dry_run=True, delete_files=True)
    assert report["series"][0]["removed"] == [17.0, 18.0]
    path = library.settings.library_dir / ch[17.0].file_path
    assert path.exists()
    assert sorted(chapters(library, sid)) == [float(n) for n in range(1, 19)]  # dry run changed nothing

    report = library.check_chapters(dry_run=False, delete_files=True)
    assert report["removed"] == 2
    assert sorted(chapters(library, sid)) == [float(n) for n in range(1, 17)]
    assert not path.exists()


def test_check_chapters_finds_junk_without_asking_any_site(library, second_site, demo_indexer):
    from conftest import DemoSite
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 146)]
    DemoSite.state.locked = set()
    library._chapter_verdict = lambda s, fetched=None: chaptercheck.Verdict()
    sid = library.add_series("1", MonitorMode.NONE)
    del library._chapter_verdict
    assert len(chapters(library, sid)) == 145
    DemoSite.state.broken = True  # the check reads the database only
    report = library.check_chapters(dry_run=True)
    assert report["removed"] == 129 and report["series"][0]["suspect"] == {"demo": 145.0}
    assert len(chapters(library, sid)) == 145
    library.check_chapters(dry_run=False)
    assert sorted(chapters(library, sid)) == [float(n) for n in range(1, 17)]
    assert link(library, sid, "demo").warning


def test_trusting_a_site_brings_its_chapters_back(library, second_site, demo_indexer):
    from conftest import DemoSite
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 41)]
    DemoSite.state.locked = set()
    sid = library.add_series("1", MonitorMode.NONE)
    assert len(chapters(library, sid)) == 16
    assert library.trust_source(sid, "demo") == 24
    assert len(chapters(library, sid)) == 40
    lk = link(library, sid, "demo")
    assert lk.trusted and lk.warning is None
    library.trust_source(sid, "demo", False)
    assert len(chapters(library, sid)) == 16


def test_a_release_picked_by_hand_is_kept(library, second_site, demo_indexer):
    from conftest import DemoSite
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 41)]
    DemoSite.state.locked = set()
    library._chapter_verdict = lambda s, fetched=None: chaptercheck.Verdict()
    sid = library.add_series("1", MonitorMode.NONE)
    del library._chapter_verdict
    with library.Session.begin() as s:
        ch = s.scalar(select(Chapter).where(Chapter.series_id == sid, Chapter.number == 30.0))
        ch.releases[0].manual = True
    library.refresh_series(sid)
    assert sorted(chapters(library, sid)) == [*[float(n) for n in range(1, 17)], 30.0]


def test_api_trust_and_check(library, second_site, demo_indexer):
    from conftest import DemoSite
    from fastapi.testclient import TestClient

    from manhuascraper.web import create_app

    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 41)]
    DemoSite.state.locked = set()
    sid = library.add_series("1", MonitorMode.NONE)
    client = TestClient(create_app(library, start_background=False, auth=False))
    s = client.get(f"/api/series/{sid}").json()
    demo = next(lk for lk in s["links"] if lk["source"] == "demo")
    assert demo["warning"] and demo["trusted"] is False
    r = client.post("/api/chapters/check", json={}).json()
    assert r["dry_run"] is True and r["series"] == []  # nothing left to remove: the extras never got in
    r = client.put(f"/api/series/{sid}/sources/demo/trust", json={"trusted": True})
    assert r.status_code == 200 and r.json()["new_chapters"] == 24
    assert client.put(f"/api/series/{sid}/sources/nope/trust", json={"trusted": True}).status_code == 404


def test_a_site_linked_by_hand_is_trusted(library, second_site, demo_indexer):
    # 100,000 Levels of Body Refining: MangaUpdates and MangaDex stop at 60, MangaHub (picked by hand) has 430.
    from conftest import DemoSite
    demo_indexer.state.latest_chapter = 15.0
    second_site.state2.chapters = [float(n) for n in range(1, 17)]
    DemoSite.state.chapters = [float(n) for n in range(1, 41)]
    DemoSite.state.locked = set()
    sid = library.add_series("1", MonitorMode.NONE)
    assert len(chapters(library, sid)) == 16
    library.set_source_link(sid, "demo", "tower")
    assert len(chapters(library, sid)) == 40
    assert link(library, sid, "demo").warning is None
