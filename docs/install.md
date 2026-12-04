# Installing ManhuaScraper

ManhuaScraper is one container (or one Python process). It needs two folders:

| Folder | In the container | Holds |
| --- | --- | --- |
| config | `/config` | `manhuascraper.db` (SQLite) and `settings.json`. Back this up. |
| library | `/library` | Series folders with `cover.*` and the `.cbz` files. Point Komga or Kavita here. |

The web UI listens on port **8787**. It has **no login**, so keep it on your home network or put it behind a reverse proxy that adds authentication. Do not forward the port to the internet.

The image is `ghcr.io/xpoteka/manhuascraper`. GitHub Actions builds it for `linux/amd64` and `linux/arm64` after the tests pass. Each [release](https://github.com/Xpoteka/ManhuaScraper/releases) publishes a version tag such as `0.2.0` (and `0.2`); every push to `main` updates `latest`, and every build publishes a `sha-<commit>` tag. Use a version tag on servers so you decide when to update.

## TrueNAS SCALE (24.10 or newer)

1. **Create two datasets**, for example:
   - `tank/apps/manhuascraper` for the config
   - `tank/media/manhua` for the library

   If you already have a media dataset shared with other apps, a sub-folder works too. ManhuaScraper never deletes or reuses files it did not create (see [Usage](usage.md#removing-a-series)).
2. **Permissions.** The container runs as the `apps` user (UID/GID 568). In **Datasets > (dataset) > Permissions > Edit**, make `apps` the owner of both datasets, or add an ACL entry that gives `apps` modify rights.
3. **Install.** Go to **Apps > Discover Apps > ⋮ (top right) > Install via YAML**, name the app `manhuascraper` and paste [`deploy/truenas-compose.yaml`](../deploy/truenas-compose.yaml). Change the two host paths on the left of `:/config` and `:/library` to your datasets, and `TZ` to your time zone.
4. **Open** `http://<truenas-ip>:8787`.

**Updating.** The YAML pins a version (`image: ghcr.io/xpoteka/manhuascraper:0.2.0`). When a new [release](https://github.com/Xpoteka/ManhuaScraper/releases) comes out, open **Apps > manhuascraper > Edit**, change the version at the end of the `image:` line to the new one, and **Save**. TrueNAS pulls that image and restarts the app. Your database and files stay in the datasets. (TrueNAS's own **Update** button for custom apps only appears when it notices a newer image for the same tag, which can take a while or not happen at all with `latest`; changing the tag always works.)

**Komga / Kavita on the same box.** Add the library dataset to their app as a read-only host path and create a library on it. New chapters show up after their next scan.

### Troubleshooting on TrueNAS

| Symptom | Fix |
| --- | --- |
| App stops right away, logs say `unable to open database file` or `Permission denied` | The `apps` user (568) can't write to the config dataset. Fix the dataset permissions. |
| Downloads fail with `Permission denied` | Same for the library dataset. |
| Web UI not reachable | Check that nothing else uses port 8787; change the left side of `8787:8787` if it does. |

## Docker Compose

```bash
git clone https://github.com/Xpoteka/ManhuaScraper && cd ManhuaScraper
docker compose up -d --build
```

[`docker-compose.yml`](../docker-compose.yml) builds the image locally and keeps the data in `./config` and `./library`. To use the published image instead, replace `build: .` with `image: ghcr.io/xpoteka/manhuascraper:latest`.

By default the container runs as root, so new files in `./library` belong to root. Uncomment `user: "1000:1000"` (your own `id -u`:`id -g`) to own them yourself; the two folders must be writable by that user.

## docker run

```bash
docker run -d --name manhuascraper \
  -p 8787:8787 \
  -v /path/to/config:/config \
  -v /path/to/manhua:/library \
  --user 1000:1000 \
  -e TZ=Europe/Zurich \
  --restart unless-stopped \
  ghcr.io/xpoteka/manhuascraper:latest
```

The image has a health check on `/api/status`.

## Python (no container)

Needs Python 3.11 or newer.

```bash
git clone https://github.com/Xpoteka/ManhuaScraper && cd ManhuaScraper
python -m venv .venv && source .venv/bin/activate
pip install -e .
MANHUASCRAPER_DATA=~/manhuascraper MANHUASCRAPER_LIBRARY=~/Comics/Manhua manhuascraper serve
```

Without the variables, data goes to `./data` and the library to `./data/library`. See [Configuration](configuration.md).

## Backups and moving

Everything ManhuaScraper knows is in the config folder. Stop the app, copy `/config`, and you can restore it on another machine. The library folder only holds the downloaded files, so you can move it as long as the new path is mounted at `/library` (chapter paths are stored relative to it).
