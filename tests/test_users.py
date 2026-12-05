"""Several users (2.3.0): admins and readers, per-user reading progress and 18+ choices."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import time

import pytest
from conftest import drain
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from manhuascraper import auth as authmod
from manhuascraper.auth import ADMIN, READER, Auth, AuthError
from manhuascraper.cli import app as cli_app
from manhuascraper.db import ReadProgress, ShelfEntry
from manhuascraper.web import create_app

PASSWORD = "correct horse"
ORIGIN = "http://10.10.10.47:8788"  # the reader's web app


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch):
    monkeypatch.setattr(authmod, "ITERATIONS", 1000)


@pytest.fixture
def guard(tmp_path):
    g = Auth(tmp_path / "auth.json")
    g.setup("owner", PASSWORD)
    return g


# ---------------------------------------------------------------------- the store


def test_login_from_before_2_3_becomes_admin_1_and_its_tokens_keep_working(tmp_path):
    path = tmp_path / "auth.json"
    old_hash = authmod.hash_password(PASSWORD)
    secret = "ab" * 32
    path.write_text(json.dumps({"username": "Owner", "password_hash": old_hash, "api_key": "k" * 32,
                                "secret": secret, "required": "disabled_for_local"}))
    # A device token made by 2.1.0: expires|fingerprint, signed with the secret.
    fingerprint = hashlib.sha256(f"Owner\0{old_hash}".encode()).hexdigest()[:16]
    payload = f"{int(time.time()) + 3600}|{fingerprint}".encode()
    old_token = base64.urlsafe_b64encode(payload).decode().rstrip("=") + "." + hmac.new(
        secret.encode(), payload, hashlib.sha256).hexdigest()

    g = Auth(path)
    assert [(u.id, u.username, u.role, u.may_see_adult) for u in g.users] == [(1, "Owner", ADMIN, True)]
    assert g.configured and g.config.required == "disabled_for_local" and g.config.api_key == "k" * 32
    assert g.session_user(old_token).id == 1
    data = json.loads(path.read_text())
    assert data["users"][0]["id"] == 1 and data["next_user_id"] == 2
    # older versions still find their login in the top-level fields
    assert data["username"] == "Owner" and data["password_hash"] == old_hash
    # a new password ends the old token like before
    g.change(PASSWORD, password="another password", user_id=1)
    assert g.session_user(old_token) is None


def test_users_have_unique_names_and_there_is_always_an_admin(guard):
    alice = guard.add_user("Alice", PASSWORD)
    assert alice.id == 2 and alice.role == READER and not alice.may_see_adult
    with pytest.raises(AuthError, match="already"):
        guard.add_user(" alice ", PASSWORD)
    with pytest.raises(AuthError, match="already"):
        guard.update_user(alice.id, username="OWNER")
    with pytest.raises(AuthError, match="at least"):
        guard.add_user("bob", "short")
    with pytest.raises(AuthError, match="Unknown role"):
        guard.add_user("bob", PASSWORD, role="god")
    with pytest.raises(AuthError, match="Keep at least one admin"):
        guard.update_user(guard.owner.id, role=READER)
    with pytest.raises(AuthError, match="Keep at least one admin"):
        guard.delete_user(guard.owner.id)
    guard.update_user(alice.id, role=ADMIN)
    assert guard.user(alice.id).may_see_adult  # admins always may
    guard.update_user(guard.owner.id, role=READER)  # fine now: Alice is an admin
    assert guard.owner.username == "Alice"
    guard.delete_user(1)
    assert [u.username for u in guard.users] == ["Alice"]
    assert guard.add_user("carol", PASSWORD).id == 3  # ids are never reused


def test_verify_and_sessions_are_per_user(guard):
    alice = guard.add_user("alice", PASSWORD + "!")
    assert guard.verify("ALICE", PASSWORD + "!").id == alice.id
    assert guard.verify("alice", PASSWORD) is None and guard.verify("nobody", PASSWORD) is None
    a_token, o_token = guard.make_session(user=alice), guard.make_session()
    assert guard.session_user(a_token).id == alice.id and guard.session_user(o_token).id == 1
    guard.log_out_everywhere(alice.id)  # only Alice's sessions end
    assert guard.session_user(a_token) is None and guard.session_user(o_token).id == 1
    a_token = guard.make_session(user=alice)
    guard.update_user(alice.id, password="brand new password")
    assert guard.session_user(a_token) is None
    a_token = guard.make_session(user=guard.user(alice.id))
    guard.delete_user(alice.id)
    assert guard.session_user(a_token) is None
    # a forged user id with someone else's fingerprint doesn't get in
    body, _sig = o_token.rsplit(".", 1)
    expires, _uid, fp = base64.urlsafe_b64decode(body + "==").decode().split("|")
    forged = f"{expires}|2|{fp}".encode()
    assert guard.session_user(base64.urlsafe_b64encode(forged).decode() + "." + guard._sign(forged)) is None


def test_reset_keeps_users_and_setup_takes_back_the_first_admin(guard):
    guard.add_user("alice", PASSWORD)
    guard.reset()
    assert not guard.configured and len(guard.users) == 2
    assert guard.verify("owner", PASSWORD) is None and guard.verify("alice", PASSWORD)
    user = guard.setup("boss", "new admin password")
    assert user.id == 1 and guard.owner.username == "boss" and len(guard.users) == 2


def test_adult_choice(guard):
    alice = guard.add_user("alice", PASSWORD)
    assert alice.hides_adult(False) and alice.hides_adult(True)  # not allowed
    alice = guard.update_user(alice.id, allow_adult=True)
    assert not alice.hides_adult(False) and alice.hides_adult(True)  # follows ManhuaScraper
    alice = guard.update_user(alice.id, show_adult=True)
    assert not alice.hides_adult(True)
    alice = guard.update_user(alice.id, show_adult=False)
    assert alice.hides_adult(False)
    alice = guard.update_user(alice.id, show_adult=None)
    assert not alice.hides_adult(False)


# ---------------------------------------------------------------------- the web app


@pytest.fixture
def app(library):
    app = create_app(library, start_background=False, auth=True)
    app.state.auth.setup("owner", PASSWORD)
    return app


@pytest.fixture
def admin(app):
    """The owner's browser, from outside the home network."""
    c = TestClient(app, client=("93.184.216.34", 50000), follow_redirects=False)
    assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
    return c


@pytest.fixture
def series(admin, library):
    r = admin.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"})
    assert r.status_code == 201, r.text
    drain(library)
    return r.json()["id"]


def reader_client(app, username, password=PASSWORD):
    """The reader's web app (another origin), signed in as this user."""
    c = TestClient(app, client=("93.184.216.34", 50001), headers={"Origin": ORIGIN})
    r = c.post("/api/reader/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return c


def test_admin_manages_users(admin, app):
    r = admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    assert r.status_code == 201 and r.json()["role"] == "reader" and r.json()["allow_adult"] is False
    alice = r.json()["id"]
    assert admin.post("/api/users", json={"username": "Alice", "password": PASSWORD}).status_code == 400
    users = admin.get("/api/users").json()
    assert [(u["username"], u["you"]) for u in users] == [("owner", True), ("alice", False)]
    assert all("password_hash" not in u for u in users)
    r = admin.put(f"/api/users/{alice}", json={"allow_adult": True, "password": "alice's new pass"})
    assert r.status_code == 200 and r.json()["allow_adult"] is True
    assert admin.put("/api/users/1", json={"role": "reader"}).json()["detail"] == "Keep at least one admin"
    assert admin.put("/api/users/99", json={"role": "reader"}).status_code == 404
    assert admin.delete("/api/users/1").status_code == 400  # not yourself
    # changing your own password keeps this browser logged in
    assert admin.put("/api/users/1", json={"password": "owner's new pass"}).status_code == 200
    assert admin.get("/api/users").status_code == 200
    assert admin.delete(f"/api/users/{alice}").status_code == 200
    assert [u["username"] for u in admin.get("/api/users").json()] == ["owner"]


def test_readers_only_get_the_reader(admin, app):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    web = TestClient(app, client=("93.184.216.34", 50002), follow_redirects=False)
    r = web.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
    assert r.status_code == 403 and "ManhuaReader" in r.json()["detail"]
    assert "ms_session" not in r.cookies
    alice = reader_client(app, "alice")
    me = alice.get("/api/reader/me").json()
    assert me["username"] == "alice" and me["role"] == "reader" and me["admin"] is False
    assert alice.get("/api/reader/library").status_code == 200
    for path in ("/api/series", "/api/users", "/api/settings", "/api/auth/settings"):
        assert alice.get(path).status_code == 403, path
    assert alice.post("/api/users", json={"username": "x", "password": PASSWORD}).status_code == 403
    r = alice.get("/?token=" + alice.headers["Authorization"][7:], follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login?reader=1"


def test_reading_progress_is_per_user(admin, app, series, library):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    owner, alice = reader_client(app, "owner"), reader_client(app, "alice")
    ids = {c["number"]: c["id"] for c in owner.get(f"/api/reader/series/{series}").json()["chapter_list"]}
    owner.post("/api/reader/progress", json={"series_id": series, "up_to": 2})
    alice.put(f"/api/reader/progress/{ids[1.0]}", json={"page": 1})
    o, a = owner.get("/api/reader/library").json()[0], alice.get("/api/reader/library").json()[0]
    assert (o["read"], o["next"]["id"]) == (2, ids[3.0])
    assert (a["read"], a["next"]["id"], a["next"]["progress"]["page"]) == (0, ids[1.0], 1)
    assert [c["id"] for c in alice.get("/api/reader/continue").json()] == [series]
    users = {u["username"]: u for u in admin.get("/api/users").json()}
    assert users["owner"]["chapters_read"] == 2 and users["alice"]["chapters_read"] == 0
    # Alice marking all unread leaves the owner's progress alone
    alice.post("/api/reader/progress", json={"series_id": series, "read": False})
    assert owner.get("/api/reader/library").json()[0]["read"] == 2
    alice.put(f"/api/reader/progress/{ids[2.0]}", json={"page": 0})
    admin.delete(f"/api/users/{users['alice']['id']}")
    with library.Session() as session:
        assert {p.user_id for p in session.query(ReadProgress)} == {1}
    assert alice.get("/api/reader/me").status_code == 401  # removed users are signed out


def test_adult_series_per_user(admin, app, series):
    admin.patch(f"/api/series/{series}", json={"adult": True})
    admin.post("/api/users", json={"username": "kid", "password": PASSWORD})
    admin.post("/api/users", json={"username": "adult", "password": PASSWORD, "allow_adult": True})
    kid, grown = reader_client(app, "kid"), reader_client(app, "adult")
    assert kid.get("/api/reader/library").json() == []  # not allowed, though ManhuaScraper shows 18+
    assert kid.get(f"/api/reader/series/{series}").status_code == 404
    assert kid.put("/api/reader/me", json={"show_adult": True}).status_code == 403
    assert kid.get("/api/reader/me").json()["allow_adult"] is False
    assert len(grown.get("/api/reader/library").json()) == 1
    me = grown.put("/api/reader/me", json={"show_adult": False}).json()
    assert me["show_adult"] is False and me["show_adult_choice"] is False
    assert grown.get("/api/reader/library").json() == []
    admin.put("/api/settings", json={"show_adult": False})
    me = grown.put("/api/reader/me", json={"show_adult": True}).json()
    assert me["show_adult"] is True and len(grown.get("/api/reader/library").json()) == 1
    me = grown.put("/api/reader/me", json={"reset_show_adult": True}).json()
    assert me["show_adult_choice"] is None and me["show_adult"] is False  # follows ManhuaScraper again
    owner = reader_client(app, "owner")
    assert owner.get("/api/reader/library").json() == []  # the owner follows the setting too


def test_reader_changes_own_password(admin, app):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    phone, tablet = reader_client(app, "alice"), reader_client(app, "alice")
    assert phone.put("/api/reader/me", json={"password": "new pass word",
                                             "current_password": "wrong"}).status_code == 400
    r = phone.put("/api/reader/me", json={"password": "new pass word", "current_password": PASSWORD})
    assert r.status_code == 200 and r.json()["token"]
    assert phone.get("/api/reader/me").status_code == 401  # the old token ended
    phone.headers["Authorization"] = f"Bearer {r.json()['token']}"
    assert phone.get("/api/reader/me").json()["username"] == "alice"
    assert tablet.get("/api/reader/me").status_code == 401  # other devices are signed out
    reader_client(app, "alice", "new pass word")


def test_sign_out_a_users_devices(admin, app):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    alice, owner = reader_client(app, "alice"), reader_client(app, "owner")
    uid = next(u["id"] for u in admin.get("/api/users").json() if u["username"] == "alice")
    assert admin.post(f"/api/users/{uid}/logout").status_code == 200
    assert alice.get("/api/reader/me").status_code == 401
    assert owner.get("/api/reader/me").status_code == 200
    # "log out everywhere" in the owner's settings ends only the owner's other sessions
    alice = reader_client(app, "alice")
    assert admin.post("/api/auth/logout-everywhere").status_code == 200
    assert owner.get("/api/reader/me").status_code == 401 and alice.get("/api/reader/me").status_code == 200
    assert admin.get("/api/users").status_code == 200  # this browser stays logged in


def test_api_key_and_home_network_act_as_the_owner(app, admin, series):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    key = app.state.auth.config.api_key
    r = TestClient(app, client=("93.184.216.34", 50003)).get("/api/reader/me", headers={"X-Api-Key": key})
    assert r.json()["username"] == "owner" and r.json()["via"] == "apikey"
    app.state.auth.set_required("disabled_for_local")
    home = TestClient(app, client=("192.168.1.20", 50004))
    assert home.get("/api/reader/me").json()["username"] == "owner"
    assert home.get("/api/auth/settings").json()["username"] == "owner"


def test_logins_off_uses_the_owners_progress(library):
    app = create_app(library, start_background=False, auth=False)
    c = TestClient(app)
    r = c.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"})
    drain(library)
    sid = r.json()["id"]
    c.post("/api/reader/progress", json={"series_id": sid})
    with library.Session() as session:
        assert {p.user_id for p in session.query(ReadProgress)} == {1}
    assert c.put("/api/reader/me", json={"show_adult": False}).status_code == 400


# ---------------------------------------------------------------------- database upgrade and CLI


def test_progress_of_2_1_moves_to_the_first_admin(library):
    c = TestClient(create_app(library, start_background=False, auth=False))
    sid = c.post("/api/series", json={"source": "demo", "series_id": "tower", "monitor": "all"}).json()["id"]
    drain(library)
    chapter_ids = [ch["id"] for ch in c.get(f"/api/reader/series/{sid}").json()["chapter_list"]]
    library.Session.kw["bind"].dispose()
    lib, s = library, type("S", (), {"id": sid})
    db = lib.settings.data_dir / "manhuascraper.db"
    con = sqlite3.connect(db)
    con.executescript("""
        DROP TABLE read_progress;
        CREATE TABLE read_progress (chapter_id INTEGER NOT NULL PRIMARY KEY REFERENCES chapters(id) ON DELETE CASCADE,
            series_id INTEGER NOT NULL REFERENCES series(id) ON DELETE CASCADE, page INTEGER NOT NULL,
            pages INTEGER, completed BOOLEAN NOT NULL, updated_at DATETIME NOT NULL);
        CREATE INDEX ix_read_progress_series_id ON read_progress (series_id);
        CREATE INDEX ix_read_progress_updated_at ON read_progress (updated_at);
    """)
    con.executemany("INSERT INTO read_progress VALUES (?, ?, 2, 3, ?, '2026-12-05 10:00:00')",
                    [(chapter_ids[0], s.id, 1), (chapter_ids[1], s.id, 0)])
    con.commit()
    con.close()
    from manhuascraper.migrations import migrate

    assert migrate(db) is True
    con = sqlite3.connect(db)
    rows = con.execute("SELECT user_id, chapter_id, page, completed FROM read_progress ORDER BY chapter_id").fetchall()
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    con.close()
    assert rows == [(1, chapter_ids[0], 2, 1), (1, chapter_ids[1], 2, 0)]
    assert "read_progress_old" not in tables and "ix_read_progress_series_id" in tables
    assert migrate(db) is False  # only once


def test_cli_users_and_passwd(tmp_path, monkeypatch):
    monkeypatch.setenv("MANHUASCRAPER_DATA", str(tmp_path))
    runner = CliRunner()
    assert "No users yet" in runner.invoke(cli_app, ["auth", "users"]).output
    g = Auth(tmp_path / "auth.json")
    g.setup("owner", PASSWORD)
    g.add_user("alice", PASSWORD)
    out = runner.invoke(cli_app, ["auth", "users"]).output
    assert "owner" in out and "admin" in out and "alice" in out and "reader" in out
    r = runner.invoke(cli_app, ["auth", "passwd", "ALICE"], input="fresh password\nfresh password\n")
    assert r.exit_code == 0 and "New password set for alice" in r.output
    assert g.verify("alice", "fresh password")
    assert runner.invoke(cli_app, ["auth", "passwd", "nobody", "--password", PASSWORD]).exit_code == 1
    assert runner.invoke(cli_app, ["auth", "passwd", "alice", "--password", "short"]).exit_code == 1


def test_own_library_is_per_user(admin, app, series, library):
    admin.post("/api/users", json={"username": "alice", "password": PASSWORD})
    owner, alice = reader_client(app, "owner"), reader_client(app, "alice")
    assert alice.put(f"/api/reader/shelf/{series}").json()["in_library"] is True
    assert [s["id"] for s in alice.get("/api/reader/library?scope=mine").json()] == [series]
    assert owner.get("/api/reader/library?scope=mine").json() == []
    assert owner.get("/api/reader/library").json()[0]["in_library"] is False
    owner.put(f"/api/reader/shelf/{series}")
    alice_id = {u["username"]: u["id"] for u in admin.get("/api/users").json()}["alice"]
    admin.delete(f"/api/users/{alice_id}")
    with library.Session() as session:
        assert {e.user_id for e in session.query(ShelfEntry)} == {1}  # Alice's library went with her
