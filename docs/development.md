# Development

## Setup

```bash
git clone https://github.com/Xpoteka/ManhuaScraper && cd ManhuaScraper
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
MANHUASCRAPER_DATA=./data manhuascraper serve   # http://localhost:8787
```

Python 3.11 or newer. CI runs 3.12.

## Layout

| Path | What it is |
| --- | --- |
| `manhuascraper/sources/` | Site plugins. `base.py` has the interface and data classes, `http.py` the rate-limited HTTP client, `__init__.py` the registry. See [Writing a source](writing-a-source.md). |
| `manhuascraper/db.py` | SQLAlchemy models (`Series`, `Chapter`, `Event`) and `upsert_series()`, which merges a fresh chapter list into the database. |
| `manhuascraper/downloader.py` | Pages to CBZ: file names, image checks, tile unscrambling, `ComicInfo.xml`. |
| `manhuascraper/service.py` | `Library`: adding and deleting series, the download queue and worker thread, retries, and the monitor thread. |
| `manhuascraper/web.py` | FastAPI app: the [HTTP API](api.md) and the static UI. |
| `manhuascraper/static/` | The web UI: plain HTML, CSS and JavaScript, no build step. See [Web UI](ui.md#for-developers). |
| `manhuascraper/cli.py` | The `manhuascraper` command (Typer). |
| `deploy/` | TrueNAS install YAML. |

The database schema is created with `create_all()` on start-up. There are no migrations yet: a new column needs a migration step before it ships to existing installs.

## Tests

```bash
pytest                                       # everything, about 3 seconds
pytest tests/test_service.py -k retry        # one area
pytest --cov=manhuascraper --cov-report=term-missing
```

Nothing touches the network. The pieces:

| File | Covers |
| --- | --- |
| `tests/conftest.py` | `DemoSite`, a fake source whose chapter list, locked chapters and failures tests can change; `library` fixture (a `Library` in a temp folder, no background threads); `drain()` runs the queue. |
| `test_sources_fixtures.py` | Both sites against **recorded real responses** in `tests/fixtures/`. |
| `test_sources_offline.py`, `test_sources_more.py` | Parsing edge cases, MangaHub key refresh and decryption, Asura locks and tiles, the plugin registry and entry points. |
| `test_http.py` | Retries, backoff, `Retry-After`, rate limiting, cookies. |
| `test_downloader.py` | File names, image detection, `ComicInfo.xml`, CBZ writing, covers, no partial files. |
| `test_service.py` | Monitor modes, the queue, retries, early-access unlocks, monitoring, and that deleting files never touches files ManhuaScraper didn't create. |
| `test_api.py` | Every endpoint, status codes and the JSON the UI uses. |
| `test_cli.py` | Every CLI command. |
| `test_app.py` | End-to-end runs: add, download, new chapter, delete. |
| `test_ui.py` | Static files and SPA fallback, nav links vs. routes, `/api/wanted`, and a Playwright click-through at desktop and phone sizes (skipped without `playwright`). |

To test against the live sites, run the CLI (`manhuascraper info ...`, `manhuascraper download ...`) on a machine that can reach them.

## CI and releases

[`.github/workflows/docker.yml`](../.github/workflows/docker.yml) runs on every push and pull request:

1. `pytest` with coverage.
2. Builds the Docker image for amd64 and arm64, and smoke-tests it the way TrueNAS runs it (as user 568 with mounted folders): the API answers, the sources load, the UI is served and the database is created.
3. On `main`, pushes `ghcr.io/xpoteka/manhuascraper:latest` and `:sha-<commit>`.
4. Release: when the version in `pyproject.toml` has no GitHub Release yet, tags that image `:X.Y.Z` and `:X.Y`, and creates the release `vX.Y.Z` with generated notes and the TrueNAS update steps.

To release a version, bump `version` in `pyproject.toml`, `manhuascraper/__init__.py` and the image tag in `deploy/truenas-compose.yaml` (a test checks they agree) and push to `main`. CI does the rest. Pushing a `vX.Y.Z` tag yourself works too.
