# Users, login and API key

Since 1.0.0 ManhuaScraper asks for a user name and password, like Sonarr's *Forms* login. Since 2.3.0 it can have several users, each with their own reading progress in ManhuaReader. Scripts, other apps and calendar subscriptions use an API key instead.

## First start, and updating from 0.x

| First visit | Settings › Security |
| --- | --- |
| ![Create your login](screenshots/desktop-setup.png) | ![Settings, Security](screenshots/desktop-security.png) |

A new install, or the first start after updating from a 0.x version, has no login yet. The first visit to the web UI opens **Create your login**. This first login is an admin:

1. Choose a user name and a password (at least 8 characters), twice.
2. Choose when to ask for it: **Always** (the default), or **Only from outside my home network** (see [below](#not-on-my-home-network)).
3. **Create login**. You are logged in and land on the page you opened.

Nothing else changes: series, settings and the download queue stay as they were, and downloads keep running before the login is created. Until then, every page shows the setup screen and the API answers `401`, so create the login right after updating.

Calendar subscriptions made before 1.0 stop updating, because the feed now needs the API key. Copy the new address from **Calendar › iCal** (it includes the key) and subscribe again.

## Logging in

The login page asks for the user name (not case sensitive) and password. **Keep me logged in for 30 days** keeps the session cookie for 30 days; without it the session ends when the browser closes (and after a day at most). The log-out button is at the top right, next to the theme button, and in **Settings › Security**.

After 10 wrong passwords from one address within 15 minutes, that address has to wait 15 minutes. Failed logins are logged with the address.

## Settings › Security

| Setting | What it does |
| --- | --- |
| Ask for the login | **Always**, or **Not on my home network**. Takes effect right away. |
| Sessions | **Log out**, and **Log out other devices**: ends every other session of your own account (browsers and reader apps), not other users'. |
| User name and password | Change your own; needs the current password. A new password logs your other devices out. |
| API key | Shows the key, **Copy**, and **New key** (the old key stops working at once). |

## Users

![Settings, Users](screenshots/desktop-users.png)

**Settings › Users** lists everyone who can sign in, with their role, whether they may see 18+ series, how many chapters they read in ManhuaReader and when they last read. Only admins see it.

| Role | Can do |
| --- | --- |
| **Admin** | Everything: the web UI, the whole API, Settings › Users. Reads in ManhuaReader like anyone else. |
| **Reader** | Only sign in to ManhuaReader: read, keep their own progress, choose whether to show 18+ series (when allowed) and change their own password. The web UI refuses their login, and the rest of the API answers `403`. |

- **Add User**: a user name (not case sensitive, unique), a password (at least 8 characters) to pass on to them, the role, and **May see 18+ series in ManhuaReader**. Readers start without 18+; admins always may.
- **Edit**: rename, set a new password (signs their devices out), change the role or the 18+ permission, **Sign out their devices**, or **Remove** (also deletes their reading progress). There is always at least one admin, and you can't remove yourself.

**Reading progress is per user.** Each user's devices share their progress; other users don't see it. After updating from 2.2 or older, the progress so far belongs to the first admin (your existing login).

**18+ per user.** A user who may see 18+ series chooses in ManhuaReader's settings: show them, hide them, or follow **Show 18+ content** in ManhuaScraper (the default). A user who may not never sees 18+ series in ManhuaReader, whatever the global setting. The web UI keeps using the global **Show 18+ content** switch.

The API key and the home-network bypass act as the first admin.

From the shell: `manhuascraper auth users` lists the users, `manhuascraper auth passwd NAME` sets a password.

## Not on my home network

With **Not on my home network**, requests from private addresses need no password and act as the first admin: `127.0.0.1`, `192.168.x.x`, `10.x.x.x`, `172.16.x.x` to `172.31.x.x`, link-local and IPv6 private addresses (`fc00::/7`, `fe80::/10`). Everything else must log in.

ManhuaScraper uses the address the connection comes from. Behind a reverse proxy on the same network, every visitor (also from the internet) arrives from the proxy's private address, so keep **Always** there. The same goes for a VPN or Tailscale exit on your network if you don't want those devices let in. With other users on your home network, choose **Always** too, or anyone there can open the web UI as admin. (ManhuaReader always signs in, whatever this setting.)

## API key

Every API call and the calendar feed work with the API key instead of a login. Send it as a header or as a query parameter:

```bash
curl -H "X-Api-Key: <key>" http://nas:8787/api/queue
curl "http://nas:8787/api/calendar.ics?apikey=<key>"
```

The key is created on first start and kept in `auth.json`. See it in **Settings › Security**, or on the server with `manhuascraper auth show`.

## Reader apps (ManhuaReader)

[ManhuaReader](https://github.com/Xpoteka/ManhuaReader) signs in with a ManhuaScraper user name and password, admin or reader. Each device gets its own token, kept by the app and valid for a year; the password itself is never stored on the device. A new password, **Log out other devices** or **Sign out their devices** signs that user's reader apps out. Tokens made before 2.3.0 keep working (they belong to the first admin). With `MANHUASCRAPER_AUTH=external` the apps can sign in with the API key instead, and everyone shares the first admin's progress.

The reader's web app runs on another address, so `/api/reader/*` accepts requests from other web sites (CORS), but only with a token or the API key. Those requests never get in through your browser's ManhuaScraper cookie or the "not on the home network" setting, so a page you happen to visit can't read your library.

## Forgot the password

Another admin can set a new password in **Settings › Users**. On the server, `manhuascraper auth passwd NAME` sets one for any user (it asks for the new password twice).

Or remove the admin login, then open the web UI and create a new one: `manhuascraper auth reset` forgets every admin's password, and **Create your login** then takes over the first admin account (with its reading progress). Readers, their progress and the API key stay the same.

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
| `users` | Each user: `id` (never reused), `username`, `password_hash`, `role` (`admin` or `reader`), `allow_adult`, `show_adult` (their own choice, `null` to follow the global setting), `session_nonce` (changed by signing them out everywhere), `created_at`. |
| `password_hash` | `pbkdf2_sha256$<rounds>$<salt>$<hash>`: PBKDF2-HMAC-SHA256 with 600,000 rounds and a random salt. The password itself is never stored. |
| `username`, `password_hash` (top level) | A copy of the first admin, so going back to a version before 2.3.0 still finds its login. |
| `next_user_id` | The id the next user gets. |
| `api_key` | 32 hex characters. |
| `secret` | Signs the session cookies and device tokens. A new one (a reset) ends every session of every user. |
| `required` | `enabled` (always) or `disabled_for_local`. |

The session cookie (`ms_session`) is `HttpOnly` and `SameSite=Lax`, and `Secure` when the page is served over HTTPS (also when a proxy sends `X-Forwarded-Proto: https`). It holds an expiry time, the user's id and a fingerprint of their login, signed with `secret`, so a new password or user name ends that user's old sessions.

Without a login: the login page and the files it needs (`/login`, `/app.css`, `/favicon.svg`), `/api/auth/status`, `/api/auth/login`, `/api/auth/setup` (only while there is no login), `/api/auth/logout`, `/api/reader/server` and `/api/reader/login` (for the reader apps), and `/api/health` for the container health check. Everything else, including `/docs` and the app's JavaScript, needs a login or the API key.
