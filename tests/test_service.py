"""The library: adding series, the download queue, retries, monitoring and deleting."""

from __future__ import annotations

import json
from datetime import timedelta

from conftest import drain
from sqlalchemy import select

from manhuascraper.db import Chapter, DownloadState, Event, Series, utcnow
from manhuascraper.service import AppSettings, MonitorMode


def chapters(lib, series_id=None):
    """{number: Chapter} for a series (or all chapters)."""
    with lib.Session() as s:
        q = select(Chapter)
        if series_id is not None:
            q = q.where(Chapter.series_id == series_id)
        return {c.number: c for c in s.scalars(q)}


def states(lib, series_id=None):
    return {n: c.state for n, c in chapters(lib, series_id).items()}


def events(lib, kind=None):
    with lib.Session() as s:
        q = select(Event).order_by(Event.id)
        if kind:
            q = q.where(Event.kind == kind)
        return list(s.scalars(q))


def series_row(lib, sid):
    with lib.Session() as s:
        return s.get(Series, sid)


# ------------------------------------------------------------------ settings


def test_app_settings_round_trip_and_ignore_unknown_keys(tmp_path):
    path = tmp_path / "settings.json"
    assert AppSettings.load(path) == AppSettings()  # defaults when missing
    AppSettings(check_interval_minutes=15, retry_failed=False, max_retries=7).save(path)
    data = json.loads(path.read_text())
    data["removed_in_a_later_version"] = 1
    path.write_text(json.dumps(data))
    assert AppSettings.load(path) == AppSettings(15, False, 7)


def test_save_app_settings_ignores_none_and_unknown(library):
    library.save_app_settings(check_interval_minutes=30, retry_failed=None, bogus=5)
    assert library.app_settings.check_interval_minutes == 30
    assert library.app_settings.retry_failed is True
    assert AppSettings.load(library.app_settings_path).check_interval_minutes == 30


# ------------------------------------------------------------------ adding


def test_add_all_queues_every_unlocked_chapter(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    assert states(library, sid) == {1.0: DownloadState.QUEUED, 2.0: DownloadState.QUEUED,
                                    3.0: DownloadState.QUEUED, 99.0: DownloadState.SKIPPED}
    s = series_row(library, sid)
    assert s.monitored and s.folder == "The Tower Return"
    assert "3 queued" in events(library, "added")[0].message


def test_add_future_queues_nothing_but_monitors(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.FUTURE)
    assert DownloadState.QUEUED not in states(library, sid).values()
    assert series_row(library, sid).monitored


def test_add_none_is_index_only(library, demo_site):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    assert not series_row(library, sid).monitored
    demo_site.state.chapters.append(4.0)
    assert library.refresh_all() == 0  # unmonitored series are not checked
    assert library.refresh_series(sid) == 1  # a manual refresh still indexes
    assert states(library, sid)[4.0] == DownloadState.MISSING  # ...but does not queue


def test_adding_twice_returns_the_same_series(library):
    first = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    assert library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE) == first
    with library.Session() as s:
        assert len(s.scalars(select(Series)).all()) == 1


def test_two_series_with_the_same_title_get_their_own_folders(library):
    a = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    b = library.add_series(source="demo", series_id="tower-2", monitor=MonitorMode.NONE)
    assert series_row(library, a).folder == "The Tower Return"
    assert series_row(library, b).folder == "The Tower Return (2)"


def test_one_shared_instance_per_source(library):
    assert library.source("demo") is library.source("demo")


def test_search_by_pasted_url(library):
    results = library.search("mangahub", "https://demo.example/series/tower")
    assert [(r.source, r.series_id, r.title) for r in results] == [("demo", "tower", "The Tower: Return?")]
    assert library.search("demo", "https://unknown.example/x") == []


# ------------------------------------------------------------------ queue


def test_queue_unqueue_and_requeue(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    ids = {n: c.id for n, c in chapters(library, sid).items()}

    assert library.set_chapters_state([ids[1.0], ids[99.0]], True) == 1  # locked chapters can't be queued
    assert library.set_chapters_state([ids[1.0], ids[2.0]], False) == 1  # only queued ones un-queue
    assert states(library, sid)[1.0] == DownloadState.MISSING

    library.set_chapters_state([ids[1.0]], True)
    drain(library)
    assert states(library, sid)[1.0] == DownloadState.DOWNLOADED
    # Downloaded chapters can be queued again (re-download).
    assert library.set_chapters_state([ids[1.0]], True) == 1


def test_queue_missing_skips_locked_and_downloaded(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    ids = {n: c.id for n, c in chapters(library, sid).items()}
    library.set_chapters_state([ids[1.0]], True)
    drain(library)
    assert library.queue_missing(sid) == 2  # chapters 2 and 3


def test_queue_runs_newest_release_first(library):
    """Even behind a big backlog, the newest releases download first (4.7.0)."""
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    ids = {n: c.id for n, c in chapters(library, sid).items()}
    now = utcnow()
    with library.Session.begin() as s:
        s.get(Chapter, ids[1.0]).published_at = now - timedelta(days=30)
        s.get(Chapter, ids[2.0]).published_at = now - timedelta(days=1)
        s.get(Chapter, ids[3.0]).published_at = None  # no date: after the dated ones
    for n in (2.0, 3.0, 1.0):
        library.set_chapters_state([ids[n]], True)
    order = []
    run = library._run_download
    library._run_download = lambda ch, *rest: (order.append(ch.number), run(ch, *rest))
    while library.process_one():
        pass
    assert order == [2.0, 1.0, 3.0]


def test_without_dates_the_newest_chapter_goes_first(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    chs = chapters(library, sid)
    library.set_chapters_state([chs[n].id for n in (1.0, 2.0, 3.0)], True)  # a whole backlog at once
    assert library._claim()[0].number == 3.0


def test_download_records_file_and_event(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    ch = chapters(library, sid)[2.0]
    assert ch.file_path == "The Tower Return/The Tower Return - Ch. 0002.cbz"
    assert ch.page_count == 3 and ch.error is None
    assert (library.settings.library_dir / ch.file_path).is_file()
    assert len(events(library, "downloaded")) == 3


def test_failed_download_is_retried_later_then_marked_failed(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    library.source("demo").http.fail_urls.add("https://demo.example/1/0.png")
    library.app_settings.max_retries = 2
    library.set_chapters_state([chapters(library, sid)[1.0].id], True)

    assert library.process_one()
    ch = chapters(library, sid)[1.0]
    assert ch.state == DownloadState.QUEUED and "boom" in ch.error
    assert ch.retry_at > (utcnow() + timedelta(minutes=4)).replace(tzinfo=None)  # SQLite drops the zone  # waits before the retry
    assert ch.queued_at < utcnow().replace(tzinfo=None)  # but keeps its place in the queue
    assert library._claim() is None  # not ready yet
    assert not events(library, "failed")  # no noise while it is still retrying

    assert library.process_one()  # second and last try
    assert chapters(library, sid)[1.0].state == DownloadState.FAILED
    assert len(events(library, "failed")) == 1

    # Queueing by hand resets the retry counter.
    library.source("demo").http.fail_urls.clear()
    library.set_chapters_state([ch.id], True)
    drain(library)
    assert chapters(library, sid)[1.0].state == DownloadState.DOWNLOADED


def test_a_retry_keeps_its_place_in_the_queue(library):
    """A chapter that failed once must not wait behind older releases queued after it."""
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    chs = chapters(library, sid)
    with library.Session.begin() as s:
        for n, days in ((1.0, 1), (2.0, 5), (3.0, 9)):
            s.get(Chapter, chs[n].id).published_at = utcnow() - timedelta(days=days)
    library.source("demo").http.fail_urls.add("https://demo.example/1/0.png")
    library.set_chapters_state([chs[1.0].id], True)
    assert library.process_one()  # fails, waits for a retry
    library.set_chapters_state([chs[2.0].id, chs[3.0].id], True)  # queued after it
    library.source("demo").http.fail_urls.clear()

    with library.Session.begin() as s:  # the retry time has come
        s.get(Chapter, chs[1.0].id).retry_at = utcnow() - timedelta(seconds=1)
    job = library._claim()
    assert job and job[0].id == chs[1.0].id


def test_retries_can_be_turned_off(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    library.source("demo").http.fail_urls.add("https://demo.example/1/0.png")
    library.app_settings.retry_failed = False
    library.set_chapters_state([chapters(library, sid)[1.0].id], True)
    library.process_one()
    assert chapters(library, sid)[1.0].state == DownloadState.FAILED


def test_progress_is_cleared_after_each_chapter(library):
    library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    library.process_one()
    assert library.current is None


def test_start_requeues_chapters_left_downloading(library, monkeypatch):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session.begin() as s:
        s.get(Chapter, chapters(library, sid)[1.0].id).state = DownloadState.DOWNLOADING
    monkeypatch.setattr(library, "_worker_loop", lambda: None)
    monkeypatch.setattr(library, "_monitor_loop", lambda: None)
    library.start()
    assert states(library, sid)[1.0] == DownloadState.QUEUED


# ------------------------------------------------------------------ monitor


def test_refresh_queues_new_chapters_of_monitored_series(library, demo_site):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.FUTURE)
    demo_site.state.chapters += [4.0, 5.0]
    assert library.refresh_all() == 2
    assert states(library, sid)[4.0] == DownloadState.QUEUED
    assert states(library, sid)[1.0] == DownloadState.MISSING  # old ones stay untouched
    assert "2 new chapter(s) (4, 5)" in events(library, "refreshed")[0].message
    assert library.last_monitor_run is not None


def test_refresh_keeps_metadata_up_to_date(library, demo_site, demo_indexer):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    demo_indexer.state.title = "The Tower Returns"
    library.refresh_series(sid, force_metadata=True)
    s = series_row(library, sid)
    assert s.title == "The Tower Returns"
    assert s.file_title == "The Tower: Return?"  # file names and ComicInfo keep the first name
    assert s.folder == "The Tower Return"  # the folder never moves under Komga's feet


def test_without_indexer_the_site_provides_metadata(library, demo_site):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    library.unlink_indexer(sid)
    demo_site.state.title = "The Tower Returns"
    library.refresh_series(sid)
    s = series_row(library, sid)
    assert s.title == "The Tower Returns" and s.authors == ["A"] and s.index_state.value == "none"


def test_early_access_chapter_is_downloaded_once_it_unlocks(library, demo_site):
    demo_site.state.chapters.append(4.0)
    demo_site.state.locked = {4.0}
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    assert states(library, sid)[4.0] == DownloadState.SKIPPED

    demo_site.state.locked = set()
    library.refresh_all()
    assert states(library, sid)[4.0] == DownloadState.QUEUED
    drain(library)
    assert states(library, sid)[4.0] == DownloadState.DOWNLOADED


def test_unlocked_chapter_is_not_queued_for_unmonitored_series(library, demo_site):
    demo_site.state.chapters.append(4.0)
    demo_site.state.locked = {4.0}
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    demo_site.state.locked = set()
    library.refresh_series(sid)
    assert states(library, sid)[4.0] == DownloadState.MISSING


def test_one_broken_series_does_not_stop_the_monitor(library, demo_site):
    a = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.FUTURE)
    demo_site.state.broken = True
    library.refresh_all()
    assert "site is down" in events(library, "failed")[0].message
    demo_site.state.broken = False
    demo_site.state.chapters.append(4.0)
    assert library.refresh_all() == 1
    assert states(library, a)[4.0] == DownloadState.QUEUED


def test_refresh_unknown_series_raises_key_error(library):
    import pytest

    with pytest.raises(KeyError):
        library.refresh_series(12345)
    with pytest.raises(KeyError):
        library.update_series(12345, monitored=False)
    with pytest.raises(KeyError):
        library.delete_series(12345)


def test_run_monitor_now_makes_the_next_check_due(library):
    library.run_monitor_now()
    assert library._wake_monitor.is_set()
    assert library.last_monitor_run < utcnow() - timedelta(hours=1)


# ------------------------------------------------------------------ deleting


def downloaded_series(library):
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    folder = library.settings.library_dir / "The Tower Return"
    (folder / "cover.png").write_bytes(b"cover")
    return sid, folder


def test_delete_without_files_keeps_everything_on_disk(library):
    sid, folder = downloaded_series(library)
    before = sorted(p.name for p in folder.iterdir())
    library.delete_series(sid)
    assert sorted(p.name for p in folder.iterdir()) == before
    assert chapters(library) == {}  # chapters go with the series
    assert "Removed The Tower: Return?" in events(library, "deleted")[0].message


def test_delete_files_removes_only_our_files(library):
    sid, folder = downloaded_series(library)
    (folder / "Notes.txt").write_text("mine")
    (folder / "The Tower Return - Ch. 0050.cbz").write_bytes(b"from another tool")
    library.delete_series(sid, delete_files=True)
    assert sorted(p.name for p in folder.iterdir()) == ["Notes.txt", "The Tower Return - Ch. 0050.cbz"]


def test_delete_files_removes_the_folder_when_empty(library):
    sid, folder = downloaded_series(library)
    library.delete_series(sid, delete_files=True)
    assert not folder.exists()
    assert library.settings.library_dir.exists()


def test_delete_files_never_leaves_the_library(library, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.cbz").write_bytes(b"x")
    (outside / "cover.jpg").write_bytes(b"x")
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.NONE)
    with library.Session.begin() as s:
        row = s.get(Series, sid)
        row.folder = "../outside"  # a tampered or corrupted database row
        for c in row.chapters:
            c.file_path = "../outside/keep.cbz"
    library.delete_series(sid, delete_files=True)
    assert sorted(p.name for p in outside.iterdir()) == ["cover.jpg", "keep.cbz"]


def test_delete_files_ignores_paths_outside_the_series_folder(library):
    sid, folder = downloaded_series(library)
    other = library.settings.library_dir / "Other Series"
    other.mkdir()
    (other / "Other - Ch. 0001.cbz").write_bytes(b"x")
    with library.Session.begin() as s:
        s.get(Series, sid).chapters[0].file_path = "Other Series/Other - Ch. 0001.cbz"
    library.delete_series(sid, delete_files=True)
    assert (other / "Other - Ch. 0001.cbz").exists()


def test_delete_files_never_touches_the_library_root(library):
    root = library.settings.library_dir
    (root / "cover.jpg").write_bytes(b"x")
    (root / "loose.cbz").write_bytes(b"x")
    library._delete_series_files(root, ["loose.cbz"])
    assert sorted(p.name for p in root.iterdir()) == ["cover.jpg", "loose.cbz"]


def test_delete_files_when_folder_is_already_gone(library):
    sid, folder = downloaded_series(library)
    for p in folder.iterdir():
        p.unlink()
    folder.rmdir()
    library.delete_series(sid, delete_files=True)  # must not raise


def test_monitor_resumes_oldest_first(library, monkeypatch):
    with library.Session.begin() as session:
        for days in (1, 7, 4):
            session.add(Series(title=str(days), folder=str(days), monitored=True,
                               last_checked_at=utcnow() - timedelta(days=days)))
    seen = []
    monkeypatch.setattr(library, "refresh_series", lambda sid: seen.append(sid) or 0)
    library.refresh_all()
    assert seen == [2, 3, 1]


def test_scheduled_monitor_checks_known_chapters_before_secondary_search(library, demo_site, second_site, monkeypatch):
    sid = library.add_series("1", MonitorMode.FUTURE)
    demo_site.state.chapters.append(5.0)
    library.app_settings.extra_metadata = True
    extras = []
    monkeypatch.setattr(library.extras, "refresh", extras.append)
    assert library.refresh_all(scheduled=True) == 1
    assert states(library, sid)[5.0] == DownloadState.QUEUED
    assert not extras
    assert list(library._maintenance_ids) == [sid]
    library._refresh_series(sid, None, False, False, maintenance=True)
    assert extras == [sid]
