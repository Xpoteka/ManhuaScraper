"""The version must agree everywhere a release uses it."""

import re
import tomllib
from pathlib import Path

from manhuascraper import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_versions_agree():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert project == __version__
    compose = (ROOT / "deploy" / "truenas-compose.yaml").read_text()
    tag = re.search(r"image:\s*ghcr\.io/xpoteka/manhuascraper:(\S+)", compose).group(1)
    assert tag in ("stable", __version__), "deploy/truenas-compose.yaml should use :stable or the current release"
