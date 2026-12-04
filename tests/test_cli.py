"""Command line: every command against the demo site."""

from __future__ import annotations

import re
import zipfile

import pytest
from typer.testing import CliRunner

from manhuascraper.cli import app

runner = CliRunner()


def plain(text: str) -> str:
    """Error output without colours and box borders (CI forces Rich colours on)."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    return " ".join(re.sub(r"[│╭╮╰╯─]", " ", text).split())


@pytest.fixture
def env(tmp_path, monkeypatch, demo_site, demo_indexer):
    monkeypatch.setenv("MANHUASCRAPER_DATA", str(tmp_path / "config"))
    monkeypatch.setenv("MANHUASCRAPER_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("MANHUASCRAPER_INDEXER", "demoidx")
    (tmp_path / "config").mkdir()
    # Never search the real sites from the tests.
    (tmp_path / "config" / "settings.json").write_text('{"disabled_sources": ["mangahub", "asurascans"]}')
    return tmp_path


def run(*args):
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_sources(env):
    out = run("sources")
    assert "mangahub" in out and "asurascans" in out and "Demo Site" in out


def test_search(env):
    assert "tower" in run("search", "demo", "tower")


def test_info_by_id_and_url(env):
    out = run("info", "-s", "demo", "tower")
    assert "The Tower: Return?  [ongoing]" in out
    assert "chapters: 4" in out
    assert "Chapter 99 - Ch 99 (locked)" in out
    assert "The Tower: Return?" in run("info", "https://demo.example/series/tower")


def test_info_json(env):
    import json

    data = json.loads(run("info", "-s", "demo", "tower", "--json"))
    assert data["title"] == "The Tower: Return?" and len(data["chapters"]) == 4


def test_info_needs_source_or_url(env):
    result = runner.invoke(app, ["info", "tower"])
    assert result.exit_code != 0 and "Give --source" in plain(result.output)
    result = runner.invoke(app, ["info", "https://unknown.example/x"])
    assert result.exit_code != 0 and "No source recognises" in plain(result.output)


def test_pages(env):
    out = run("pages", "-s", "demo", "tower", "2")
    assert "https://demo.example/2/0.png" in out and "https://demo.example/2/2.png" in out
    result = runner.invoke(app, ["pages", "-s", "demo", "tower", "42"])
    assert result.exit_code != 0 and "Chapter 42 not found" in plain(result.output)


def test_add_and_list(env):
    assert "Added 'The Tower: Return?' (linked): 4 chapters on demo" in run("add", "-s", "demo", "tower")
    assert "4 chapters" in run("add", "-s", "demo", "tower")  # already there: same series
    assert "4 chapters" in run("add", "1")  # by indexer id: the same series again
    assert "The Tower: Return?" in run("lookup", "tower")
    assert "The Tower: Return?" in run("list")


def test_download_range(env):
    out = run("download", "-s", "demo", "tower", "1-2,3")
    assert "downloading 3 chapter(s)" in out
    assert "1: downloaded The Tower Return/The Tower Return - Ch. 0001.cbz" in out
    cbz = env / "library" / "The Tower Return" / "The Tower Return - Ch. 0003.cbz"
    with zipfile.ZipFile(cbz) as zf:
        assert "ComicInfo.xml" in zf.namelist()
