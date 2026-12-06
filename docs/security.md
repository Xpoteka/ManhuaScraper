# Login and API key

Since 1.0.0 ManhuaScraper asks for a user name and password, like Sonarr's *Forms* login. There is one login: yours, the owner who runs ManhuaScraper. Scripts, other apps (ManhuaReader's optional requests and calendar) and calendar subscriptions use the API key instead.

People who only read don't sign in here: [ManhuaReader](https://github.com/Xpoteka/ManhuaReader) has its own accounts, reading progress and "My library", and reads the library folder itself (4.0.0; 2.3.0 to 2.4.x kept readers here, see [Upgrading from 2.x](#upgrading-from-2x)).

## First start, and updating from 0.x

| First visit | Settings › Security |
| --- | --- |
| ![Create your login](screenshots/desktop-setup.png) | ![Settings, Security](screenshots/desktop-security.png) |

A new install, or the first start after updating from a 0.x version, has no login yet. The first visit to the web UI opens **Create your login**:

1. Choose a user name and a password (at least 8 characters), twice.
2. **Create login**. You are logged in and land on the page you opened.

Nothing else changes: series, settings and the download queue stay as they were, and downloads keep running before the login is created. Until then, every page shows the setup screen and the API answers `401`, so create the login right after updating.

Calendar subscriptions made before 1.0 stop updating, because the feed now needs the API key. Copy the new address from **Calendar › iCal** (it includes the key) and subscribe again.

## Logging in

The login page asks for the user name (not case sensitive) and password. **Keep me logged in for 30 days** keeps the session cookie for 30 days; without it the session ends when the browser closes (and after a day at most). The log-out button is at the top right, next to the theme button, and in **Settings › Security**.

After 10 wrong passwords from one address within 15 minutes, that address has to wait 15 minutes. Failed logins are logged with the address.

## Settings › Security

| Setting | What it does |
| --- | --- |
| Sessions | **Log out**, and **Log out other devices**: ends every other browser session. |
| User name and password | Change them; needs the current password. A new password logs your other devices out. |
| API key | Shows the key, **Copy**, and **New key** (the old key stops working at once: give ManhuaReader and your scripts the new one). |

## Always a login

Every browser needs the login, also on your home network. Before 2.4.1 there was a choice to skip it for devices with a private address (**Not on my home network**); it was removed because it let anyone on the network in. After updating, an install that used it asks for the login again: log in with your user name and password (forgotten: see [below](#forgot-the-password)). **Keep me logged in for 30 days** keeps you from typing it often.

## API key

Every API call and the calendar feed work with the API key instead of a login. Send it as a header or as a query parameter:

```bash
curl -H "X-Api-Key: <key>" http://nas:8787/api/queue
curl "http://nas:8787/api/calendar.ics?apikey=<key>"
```

The key is created on first start and kept in `auth.json`. See it in **Settings › Security**, or on the server with `manhuascraper auth show`.

## ManhuaReader

ManhuaReader reads the library folder itself and needs nothing from ManhuaScraper (4.0.0). Only its optional extras (requests, the release calendar, missing chapters) use ManhuaScraper's API key: paste the key from **Settings › Security** into ManhuaReader's settings to turn them on. Everyone signs in to ManhuaReader with a ManhuaReader account. The download webhook (**Settings › Reader apps**) sends its own secret, not the API key.

## Upgrading from 2.x

2.3.0 to 2.4.x kept ManhuaReader's accounts (admins and readers), reading progress and "My library" here. 3.0.0 moves them out, without losing anything:

- The first admin stays the login, with the same user name, password and sessions. **Settings › Users** is gone.
- Every 2.x account, with its password hash, role and 18+ choices, is kept in `auth.json` as `former_users`; the reading progress and shelves are renamed to the `legacy_read_progress` and `legacy_reader_shelf` tables. Nothing is deleted.
- ManhuaReader 0.5.0 to 0.9.x imported all of it once from 3.x's `/api/content/reader-export`. Everyone then signs in to ManhuaReader with the user name and password they had. 4.0.0 removed that export: to move a 2.x install, update to 3.1.0 first, let ManhuaReader import, then update to 4.0.0.

Going back to 2.4.x finds its admin login; the reader tables then need renaming back (`legacy_read_progress` to `read_progress`, `legacy_reader_shelf` to `reader_shelf`).

## Forgot the password

On the server, `manhuascraper auth passwd` sets a new password (it asks for it twice; `--username` changes the name too).

Or remove the login, then open the web UI and create a new one: `manhuascraper auth reset` forgets the password, and **Create your login** then makes a new one. The API key stays the same, so scripts and ManhuaReader's extras keep working.

- **TrueNAS:** **Apps › manhuascraper › Shell** (pick the container), then run `manhuascraper auth reset`.
- **Docker:** `docker exec -it manhuascraper manhuascraper auth reset`
- **Python:** `manhuascraper auth reset` with the same `MANHUASCRAPER_DATA` as the server.

No restart is needed: the running app notices the change. Deleting `auth.json` from the config folder works too, but also makes a new API key.

Until the new login is created, whoever opens the web UI first can create it, so do it right away.

## A reverse proxy that logs in for you

If Authelia, Authentik or a similar proxy already asks for a login in front of ManhuaScraper, set `MANHUASCRAPER_AUTH=external` on the container. ManhuaScraper then asks for nothing itself and every request is let in, so the port must only be reachable through that proxy. **Settings › Security** shows that the proxy handles logins.

## What is stored

`auth.json` in the config folder, readable only by the app's user:

| Field | What it is |
| --- | --- |
| `username`, `password_hash` | The login. The hash is `pbkdf2_sha256$<rounds>$<salt>$<hash>`: PBKDF2-HMAC-SHA256 with 600,000 rounds and a random salt. The password itself is never stored. |
| `users` | The same login as the one entry of a list (`id`, `session_nonce`, `created_at`, and `role: admin`), the way 2.3.0 to 2.4.x read it, so going back still works. `session_nonce` changes with **Log out other devices**. |
| `former_users` | The accounts of 2.3.0 to 2.4.x, kept from 3.0.0's move to ManhuaReader (see [Upgrading from 2.x](#upgrading-from-2x)). Empty on other installs. |
| `next_user_id` | Kept for 2.x. |
| `api_key` | 32 hex characters. |
| `secret` | Signs the session cookies. A new one (a reset) ends every session. |
| `required` | Always `enabled`. (`disabled_for_local` from before 2.4.1 is switched to `enabled` on start.) |

The session cookie (`ms_session`) is `HttpOnly` and `SameSite=Lax`, and `Secure` when the page is served over HTTPS (also when a proxy sends `X-Forwarded-Proto: https`). It holds an expiry time, the login's id and a fingerprint of the login, signed with `secret`, so a new password or user name ends old sessions.

Without a login: the login page and the files it needs (`/login`, `/app.css`, `/favicon.svg`), `/api/auth/status`, `/api/auth/login`, `/api/auth/setup` (only while there is no login), `/api/auth/logout`, and `/api/health` for the container health check. Everything else, including `/docs` and the app's JavaScript, needs a login or the API key.
