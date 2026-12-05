# Installing ManhuaScraper

ManhuaScraper is one container (or one Python process). It needs two folders:

| Folder | In the container | Holds |
| --- | --- | --- |
| config | `/config` | `manhuascraper.db` (SQLite), `settings.json` and `auth.json` (the login and API key). Back this up. |
| library | `/library` | Series folders with `cover.*` and the `.cbz` files. Point Komga or Kavita here. |

The web UI listens on port **8787**. The first visit asks you to create a user name and password; after that every page and API call needs the login or the API key (see [Login and API key](security.md)). Even so, it is meant for your home network: reach it from outside over a VPN, or put it behind a reverse proxy with HTTPS, rather than forwarding the port.

The image is `ghcr.io/xpoteka/manhuascraper`. GitHub Actions builds it for `linux/amd64` and `linux/arm64` after the tests pass. Each [release](https://github.com/Xpoteka/ManhuaScraper/releases) publishes a version tag such as `0.3.0` (and `0.3`) and moves `stable` to it; every push to `main` updates `latest`, and every build publishes a `sha-<commit>` tag. Use a version tag on servers so you decide when to update.

## TrueNAS SCALE (24.10 or newer)

1. **Create two datasets**, for example:
   - `tank/apps/manhuascraper` for the config
   - `tank/media/manhua` for the library

   If you already have a media dataset shared with other apps, a sub-folder works too. ManhuaScraper never deletes or reuses files it did not create (see [Usage](usage.md#removing-a-series)).
2. **Permissions.** The container runs as the `apps` user (UID/GID 568). In **Datasets > (dataset) > Permissions > Edit**, make `apps` the owner of both datasets, or add an ACL entry that gives `apps` modify rights.
3. **Install.** Go to **Apps > Discover Apps > ⋮ (top right) > Install via YAML**, name the app `manhuascraper` and paste [`deploy/truenas-compose.yaml`](../deploy/truenas-compose.yaml). Change the two host paths on the left of `:/config` and `:/library` to your datasets, and `TZ` to your time zone.
4. **Open** `http://<truenas-ip>:8787` and create your login.

**Updating.** The YAML uses the `stable` tag, which moves to each new [release](https://github.com/Xpoteka/ManhuaScraper/releases). TrueNAS checks the tag it runs for a newer image, so after a release **Apps** shows *Update available* for manhuascraper; click **Update**. The check runs on TrueNAS's own schedule (it needs *Check for docker image updates* on in **Apps > Configuration > Settings**), so it can take a while to appear. To update right away, or to stay on a fixed version, use **Edit** and put a version number in the `image:` line (for example `:0.3.0`), then **Save**. TrueNAS never offers a different tag as an update, so a pinned version only changes when you edit it. Your database and files stay in the datasets.

**Updating from 0.x to 1.0.** 1.0 adds a login. The first visit after the update asks you to create one (series, settings and downloads are untouched). Calendar subscriptions need the new address with the API key from **Calendar › iCal**. Details: [Login and API key](security.md#first-start-and-updating-from-0x).

**Komga / Kavita on the same box.** Add the library dataset to their app as a read-only host path and create a library on it. New chapters show up after their next scan.

### Troubleshooting on TrueNAS

| Symptom | Fix |
| --- | --- |
| App stops right away, logs say `unable to open database file` or `Permission denied` | The `apps` user (568) can't write to the config dataset. Fix the dataset permissions. |
| Downloads fail with `Permission denied` | Same for the library dataset. |
| Web UI not reachable | Check that nothing else uses port 8787; change the left side of `8787:8787` if it does. |
| Forgot the password | **Apps › manhuascraper › Shell**, run `manhuascraper auth passwd YOUR-NAME`, or `manhuascraper auth reset` and then create a new login in the web UI. See [Forgot the password](security.md#forgot-the-password). |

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

The image has a health check on `/api/health`.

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
