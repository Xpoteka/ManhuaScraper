"""Root folders (4.8.0): more folders to download into, managed in Settings, picked per series."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import drain
from fastapi.testclient import TestClient
from manhuascraper import folders, sidecar
from manhuascraper.config import Settings, root_of
from manhuascraper.db import DownloadState, Series
from manhuascraper.service import Library, MonitorMode
from manhuascraper.web import create_app


def mountinfo(tmp_path, points) -> str:
    lines = ["22 28 0:21 / /proc rw,relatime - proc proc rw",
             "28 1 254:0 / / rw,relatime - overlay overlay rw",
             "41 28 0:41 /etc/hosts /etc/hosts rw - ext4 /dev/sda1 rw"]
    lines += [f"{50 + i} 28 8:1 /x {str(p).replace(' ', chr(92) + '040')} rw - zfs pool/x rw" for i, p in enumerate(points)]
    f = tmp_path / "mountinfo"
    f.write_text("\n".join(lines) + "\n")
    return str(f)


@pytest.fixture
def roots(library, tmp_path):
    """Two mounted folders beside the library (library is tmp_path/library), one with a space."""
    a, b = tmp_path / "manga2", tmp_path / "more manga"
    a.mkdir()
    b.mkdir()
    library.mountinfo = mountinfo(tmp_path, [library.settings.library_dir, a, b])
    return a, b


def test_stored_paths_in_root_folders(tmp_path):
    st = Settings(data_dir=tmp_path, library_dir=tmp_path / "lib", extra_roots={3: tmp_path / "r3"})
    assert st.path("@root3/Tower/c1.cbz") == tmp_path / "r3" / "Tower" / "c1.cbz"
    assert st.rel(tmp_path / "r3" / "Tower" / "c1.cbz") == "@root3/Tower/c1.cbz"
    assert st.rel(tmp_path / "lib" / "Tower") == "Tower"
    assert root_of("@root3/Tower") == 3 and root_of("Tower") == 0 and root_of("@latest/T") == 0
    # a root folder that is gone from the settings never sends files outside the library
    assert st.path("@root9/Tower") == tmp_path / "lib" / "_root9" / "Tower"


def test_mountinfo_and_places(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    f = mountinfo(tmp_path, [tmp_path / "more manga", data])
    assert folders.read_mounts(f) == [Path("/etc/hosts"), tmp_path / "more manga", data]
    (tmp_path / "more manga").mkdir()
    assert folders.places(folders.read_mounts(f), [], [data]) == [tmp_path / "more manga"]
    assert "manga-latest:/manga-latest" in folders.mount_how("/mnt/HDDs/Media/manga-latest")


def test_add_pick_and_remove_root_folders(library, roots):
    a, b = roots
    places = library.browse_folders()["places"]
    assert [p["path"] for p in places] == sorted([str(library.settings.library_dir), str(a), str(b)])
    assert next(p for p in places if p["path"] == str(library.settings.library_dir))["root_id"] == 0
    with pytest.raises(ValueError, match="only sees the folders mounted into it"):
        library.add_root_folder("/mnt/HDDs/Media/manga-latest")
    (library.settings.library_dir / "x").mkdir()
    with pytest.raises(ValueError, match="overlaps"):
        library.add_root_folder(str(library.settings.library_dir / "x"))
    with pytest.raises(ValueError, match="mounted into"):
        library.add_root_folder(str(a.parent))
    added = library.add_root_folder(str(a))
    assert added["id"] == 1 and added["writable"] and not added["default"]
    assert library.add_root_folder(str(b))["id"] == 2
    # kept in settings.json
    assert json.loads(library.app_settings_path.read_text())["root_folders"][0] == {"id": 1, "path": str(a)}
    # new series go to the default root folder, or the one picked
    library.set_default_root(1)
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    with library.Session() as s:
        series = s.get(Series, sid)
        assert series.folder.startswith("@root1/")
        files = [c.file_path for c in series.chapters if c.state == DownloadState.DOWNLOADED]
    assert files and all(f.startswith("@root1/") for f in files)
    assert all((a / f[len("@root1/"):]).is_file() for f in files)
    library.sidecars.write([sid])
    assert (a / files[0][len("@root1/"):]).parent.joinpath(sidecar.NAME).is_file()
    assert [r["series"] for r in library.root_folders()] == [0, 1, 0]
    # a root folder with series can't be removed; an empty one can (files untouched)
    with pytest.raises(ValueError, match="1 series"):
        library.remove_root_folder(1)
    library.remove_root_folder(2)
    assert [r["id"] for r in library.root_folders()] == [0, 1]
    with pytest.raises(ValueError, match="can't be removed"):
        library.remove_root_folder(0)


def test_move_a_series_between_root_folders(library, roots):
    a, _ = roots
    library.add_root_folder(str(a))
    sid = library.add_series(source="demo", series_id="tower", monitor=MonitorMode.ALL)
    drain(library)
    with library.Session() as s:
        old_dir = library.downloader.series_dir(s.get(Series, sid))
    assert old_dir.parent == library.settings.library_dir
    (old_dir / "cover.jpg").write_bytes(b"x")
    n = library.move_series_to_root(sid, 1)
    assert n >= 1
    with library.Session() as s:
        series = s.get(Series, sid)
        new_dir = library.downloader.series_dir(series)
        paths = [c.file_path for c in series.chapters if c.file_path]
    assert new_dir.parent == a and (new_dir / "cover.jpg").is_file()
    assert all(p.startswith("@root1/") and library.settings.path(p).is_file() for p in paths)
    assert not old_dir.exists()
    library.sidecars.write([sid])
    assert json.loads((new_dir / sidecar.NAME).read_text())["chapters"]
    # and back into the library
    library.move_series_to_root(sid, 0)
    with library.Session() as s:
        assert root_of(s.get(Series, sid).folder) == 0
    with pytest.raises(ValueError):
        library.move_series_to_root(sid, 7)


def test_api(library, roots):
    a, _ = roots
    c = TestClient(create_app(library, start_background=False, auth=False))
    assert c.get("/api/rootfolders").json()[0]["main"] is True
    browse = c.get("/api/rootfolders/browse").json()
    assert str(a) in [p["path"] for p in browse["places"]]
    (a / "Inner").mkdir()
    inside = c.get("/api/rootfolders/browse", params={"path": str(a)}).json()
    assert [f["name"] for f in inside["folders"]] == ["Inner"] and inside["parent"] is None
    assert c.get("/api/rootfolders/browse", params={"path": "/etc"}).status_code == 400
    r = c.post("/api/rootfolders", json={"path": "/mnt/pool/manga2"})
    assert r.status_code == 400 and "/mnt/pool/manga2:/manga2" in r.json()["detail"]
    assert c.post("/api/rootfolders", json={"path": str(a)}).status_code == 201
    assert c.put("/api/rootfolders/default", json={"root_folder": 1}).json()[1]["default"] is True
    sid = c.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "none", "root_folder": 0}).json()["id"]
    page = c.get(f"/api/series/{sid}").json()
    assert page["root_folder"] == 0
    moved = c.put(f"/api/series/{sid}/root-folder", json={"root_folder": 1}).json()
    assert moved["root_folder"] == 1 and moved["path"].startswith(str(a))
    assert c.delete("/api/rootfolders/1").status_code == 400
    c.put(f"/api/series/{sid}/root-folder", json={"root_folder": 0})
    assert c.delete("/api/rootfolders/1").status_code == 204


def test_settings_survive_a_restart(library, roots, tmp_path):
    a, _ = roots
    library.add_root_folder(str(a))
    library.set_default_root(1)
    again = Library(Settings(data_dir=library.settings.data_dir, library_dir=library.settings.library_dir),
                    indexer_key="demoidx")
    try:
        assert again.settings.extra_roots == {1: a}
        assert again.downloader.extra_roots is again.settings.extra_roots
        assert again.root_folders()[1]["default"] is True
    finally:
        again.stop()
