"""Login, sessions, the API key and the first-run setup (1.0.0)."""

from __future__ import annotations

import json
import os
import stat

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from manhuascraper import auth as authmod
from manhuascraper.auth import Auth, AuthError, check_password, hash_password, is_local_address
from manhuascraper.cli import app as cli_app
from manhuascraper.web import create_app

PASSWORD = "correct horse"


@pytest.fixture(autouse=True)
def fast_hashing(monkeypatch):
    """Real installs use 600k PBKDF2 rounds; tests do not need to wait for that."""
    monkeypatch.setattr(authmod, "ITERATIONS", 1000)


@pytest.fixture
def auth_file(tmp_path):
    return tmp_path / "auth.json"


@pytest.fixture
def guard(auth_file):
    return Auth(auth_file)


def make_client(library, host="93.184.216.34"):
    """A client from a public (not home network) address unless told otherwise."""
    return TestClient(create_app(library, start_background=False, auth=True), client=(host, 50000),
                      follow_redirects=False)


@pytest.fixture
def client(library):
    return make_client(library)


@pytest.fixture
def ready(client):
    """A client after the first-run setup: logged in."""
    r = client.post("/api/auth/setup", json={"username": "reader", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return client


# ---------------------------------------------------------------------- password hashing and the Auth store


def test_passwords_are_hashed_and_salted():
    h1, h2 = hash_password(PASSWORD), hash_password(PASSWORD)
    assert PASSWORD not in h1 and h1 != h2 and h1.startswith("pbkdf2_sha256$1000$")
    assert check_password(PASSWORD, h1) and check_password(PASSWORD, h2)
    assert not check_password("wrong", h1)
    for broken in (None, "", "md5$1$aa$bb", "pbkdf2_sha256$x$zz$yy", "a$b"):
        assert not check_password(PASSWORD, broken)


def test_default_iterations_follow_owasp_advice(monkeypatch):
    monkeypatch.undo()  # the autouse fixture lowered it
    assert authmod.ITERATIONS >= 600_000


def test_new_store_has_an_api_key_but_no_login(guard, auth_file):
    assert not guard.configured
    assert len(guard.config.api_key) == 32
    data = json.loads(auth_file.read_text())
    assert data["api_key"] == guard.config.api_key and data["username"] is None
    if os.name == "posix":
        assert stat.S_IMODE(auth_file.stat().st_mode) == 0o600
    # The same key after a restart.
    assert Auth(auth_file).config.api_key == guard.config.api_key


def test_setup_checks_the_input(guard):
    with pytest.raises(AuthError, match="user name"):
        guard.setup("  ", PASSWORD)
    with pytest.raises(AuthError, match="at least 8"):
        guard.setup("reader", "short")
    with pytest.raises(AuthError, match="at most"):
        guard.setup("x" * 65, PASSWORD)
    with pytest.raises(AuthError, match="Unknown"):
        guard.setup("reader", PASSWORD, required="sometimes")
    guard.setup(" reader ", PASSWORD, required=authmod.REQUIRED_NOT_LOCAL)
    assert guard.configured and guard.config.username == "reader"
    assert guard.config.required == authmod.REQUIRED_NOT_LOCAL
    with pytest.raises(AuthError, match="already"):
        guard.setup("other", PASSWORD)


def test_verify_ignores_user_name_case(guard):
    assert not guard.verify("reader", PASSWORD)  # nothing set up yet
    guard.setup("Reader", PASSWORD)
    assert guard.verify("reader", PASSWORD) and guard.verify(" READER ", PASSWORD)
    assert not guard.verify("reader", PASSWORD + "!") and not guard.verify("someone", PASSWORD)


def test_sessions_expire_and_end_with_a_new_password(guard):
    guard.setup("reader", PASSWORD)
    now = 1_000_000.0
    short, long = guard.make_session(False, now=now), guard.make_session(True, now=now)
    assert guard.check_session(short, now=now + 60) and guard.check_session(long, now=now + 60)
    assert not guard.check_session(short, now=now + authmod.SESSION_SECONDS + 1)
    assert guard.check_session(long, now=now + authmod.SESSION_SECONDS + 1)
    assert not guard.check_session(long, now=now + authmod.REMEMBER_SECONDS + 1)
    cookie = guard.make_session(True)
    guard.change(PASSWORD, password="another password")
    assert not guard.check_session(cookie)
    assert guard.check_session(guard.make_session(True))


def test_tampered_or_foreign_cookies_are_refused(guard, tmp_path):
    guard.setup("reader", PASSWORD)
    cookie = guard.make_session(True)
    body, sig = cookie.rsplit(".", 1)
    for bad in (None, "", "nodot", body + "." + "0" * 64, "!!!." + sig, body[:-2] + "AA." + sig):
        assert not guard.check_session(bad)
    other = Auth(tmp_path / "other.json")
    other.setup("reader", PASSWORD)
    assert not other.check_session(cookie)  # signed with another secret
    guard.log_out_everywhere()
    assert not guard.check_session(cookie)


def test_change_needs_the_current_password(guard):
    guard.setup("reader", PASSWORD)
    with pytest.raises(AuthError, match="current password"):
        guard.change("nope", username="new")
    with pytest.raises(AuthError, match="at least"):
        guard.change(PASSWORD, password="short")
    guard.change(PASSWORD, username="newname")
    assert guard.verify("newname", PASSWORD)


def test_api_key_and_reset(guard):
    key = guard.config.api_key
    assert guard.check_api_key(key) and not guard.check_api_key("") and not guard.check_api_key(None)
    assert not guard.check_api_key(key[:-1] + ("0" if key[-1] != "0" else "1"))
    new = guard.regenerate_api_key()
    assert new != key and guard.check_api_key(new) and not guard.check_api_key(key)
    guard.setup("reader", PASSWORD)
    cookie = guard.make_session(True)
    guard.reset()
    assert not guard.configured and not guard.check_session(cookie) and guard.check_api_key(new)


@pytest.mark.parametrize("host,local", [
    ("127.0.0.1", True), ("::1", True), ("192.168.1.20", True), ("10.10.10.5", True), ("172.20.0.1", True),
    ("169.254.3.3", True), ("fd12::1", True), ("fe80::1%eth0", True), ("::ffff:192.168.1.2", True),
    ("8.8.8.8", False), ("93.184.216.34", False), ("2001:4860::1", False), ("::ffff:8.8.8.8", False),
    ("100.64.1.1", False), ("testclient", False), ("", False), (None, False),
])
def test_local_addresses(host, local):
    assert is_local_address(host) is local


def test_local_bypass_only_when_chosen(guard):
    assert not guard.local_bypass("192.168.1.2")  # not even before setup
    guard.setup("reader", PASSWORD)
    assert not guard.local_bypass("192.168.1.2")
    guard.set_required(authmod.REQUIRED_NOT_LOCAL)
    assert guard.local_bypass("192.168.1.2") and not guard.local_bypass("8.8.8.8")


def test_lockout_after_many_wrong_passwords(guard):
    now = 5_000.0
    for i in range(authmod.MAX_FAILURES - 1):
        guard.failed("1.2.3.4", now=now + i)
    assert guard.locked_out("1.2.3.4", now=now + 10) == 0
    guard.failed("1.2.3.4", now=now + 10)
    wait = guard.locked_out("1.2.3.4", now=now + 11)
    assert 0 < wait <= authmod.LOCKOUT_SECONDS
    assert guard.locked_out("5.6.7.8", now=now + 11) == 0  # other addresses are not affected
    assert guard.locked_out("1.2.3.4", now=now + authmod.LOCKOUT_SECONDS + 11) == 0
    guard.failed("1.2.3.4")
    guard.succeeded("1.2.3.4")
    assert guard.locked_out("1.2.3.4") == 0


def test_changes_on_disk_are_picked_up_without_a_restart(guard, auth_file):
    guard.setup("reader", PASSWORD)
    Auth(auth_file).reset()  # what `manhuascraper auth reset` does while the app runs
    assert not guard.configured
    auth_file.unlink()  # deleting the file starts over, with a new key
    old_key = guard._config.api_key
    assert not guard.configured and guard.config.api_key != old_key and auth_file.exists()


def test_broken_values_in_the_file_are_repaired(auth_file):
    auth_file.write_text(json.dumps({"username": "r", "password_hash": hash_password(PASSWORD), "api_key": "",
                                     "secret": "", "required": "weird", "unknown": 1}))
    g = Auth(auth_file)
    assert g.configured and g.config.required == authmod.REQUIRED_ALWAYS
    assert len(g.config.api_key) == 32 and g.config.secret
    assert json.loads(auth_file.read_text())["api_key"] == g.config.api_key


# ---------------------------------------------------------------------- the web app


def test_first_visit_after_update_asks_for_a_login(client):
    r = client.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    r = client.get("/series/3")
    assert r.status_code == 303
    r = client.get("/api/series")
    assert r.status_code == 401 and r.json()["setup_required"] is True
    assert client.post("/api/chapters/queue", json={"ids": []}).status_code == 401
    st = client.get("/api/auth/status").json()
    assert st == {"enabled": True, "configured": False, "authenticated": False, "username": None, "role": None, "local_bypass": False}
    page = client.get("/login")
    assert page.status_code == 200 and 'id="form"' in page.text and "Create your login" in page.text
    assert client.post("/api/auth/login", json={"username": "a", "password": "b"}).status_code == 409


def test_login_page_and_health_need_no_login(client):
    assert client.get("/api/health").json() == {"ok": True}
    assert client.get("/favicon.svg").status_code == 200
    assert client.get("/app.css").status_code == 200
    assert client.get("/app.js").status_code == 303  # the app itself is behind the login
    assert client.get("/docs").status_code == 303
    assert client.get("/openapi.json").status_code == 303


def test_setup_logs_in_and_cannot_run_twice(client):
    bad = client.post("/api/auth/setup", json={"username": "reader", "password": "short"})
    assert bad.status_code == 400 and "at least" in bad.json()["detail"]
    r = client.post("/api/auth/setup", json={"username": "reader", "password": PASSWORD, "required": "enabled"})
    assert r.status_code == 200 and r.json()["username"] == "reader"
    cookie = r.headers["set-cookie"]
    assert "ms_session=" in cookie and "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    assert "Max-Age" in cookie and "Secure" not in cookie  # plain http on the home network
    assert client.get("/api/series").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/login").status_code == 303  # already logged in
    again = client.post("/api/auth/setup", json={"username": "evil", "password": PASSWORD})
    assert again.status_code == 409
    st = client.get("/api/auth/status").json()
    assert st["configured"] and st["authenticated"] and st["username"] == "reader"


def test_login_logout_and_remember_me(ready, library):
    ready.post("/api/auth/logout")
    ready.cookies.clear()
    assert ready.get("/api/series").status_code == 401
    page = ready.get("/login")
    assert page.status_code == 200 and "Log in" in page.text
    wrong = ready.post("/api/auth/login", json={"username": "reader", "password": "nope"})
    assert wrong.status_code == 401 and wrong.json()["detail"] == "Wrong user name or password"
    r = ready.post("/api/auth/login", json={"username": "READER", "password": PASSWORD})
    assert r.status_code == 200 and "Max-Age" not in r.headers["set-cookie"]  # until the browser closes
    assert ready.get("/api/series").status_code == 200
    r = ready.post("/api/auth/login", json={"username": "reader", "password": PASSWORD, "remember": True})
    assert f"Max-Age={authmod.REMEMBER_SECONDS}" in r.headers["set-cookie"]
    out = ready.post("/api/auth/logout")
    assert out.status_code == 200 and 'ms_session=""' in out.headers["set-cookie"]


def test_secure_cookie_over_https(library):
    c = TestClient(create_app(library, start_background=False, auth=True), base_url="https://nas.example")
    r = c.post("/api/auth/setup", json={"username": "reader", "password": PASSWORD})
    assert "Secure" in r.headers["set-cookie"]
    c2 = make_client(library)
    r = c2.post("/api/auth/login", json={"username": "reader", "password": PASSWORD},
                headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in r.headers["set-cookie"]


def test_too_many_wrong_passwords_wait(ready, monkeypatch):
    monkeypatch.setattr(authmod, "MAX_FAILURES", 3)
    ready.cookies.clear()
    for _ in range(3):
        assert ready.post("/api/auth/login", json={"username": "reader", "password": "x"}).status_code == 401
    r = ready.post("/api/auth/login", json={"username": "reader", "password": PASSWORD})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0 and "minute" in r.json()["detail"]


def test_api_key_in_header_or_query(ready, library):
    key = ready.get("/api/auth/settings").json()["api_key"]
    anon = make_client(library)
    assert anon.get("/api/series").status_code == 401
    assert anon.get("/api/series", headers={"X-Api-Key": key}).status_code == 200
    assert anon.get("/api/series", params={"apikey": key}).status_code == 200
    assert anon.get("/api/series", params={"apikey": "wrong"}).status_code == 401
    assert anon.post("/api/system/check-now", headers={"X-Api-Key": key}).status_code == 200


def test_ical_feed_works_with_the_key(ready, library):
    key = ready.get("/api/auth/settings").json()["api_key"]
    anon = make_client(library)
    assert anon.get("/api/calendar.ics").status_code == 401
    r = anon.get("/api/calendar.ics", params={"apikey": key, "unmonitored": "true"})
    assert r.status_code == 200 and r.text.startswith("BEGIN:VCALENDAR")


def test_new_api_key_stops_the_old_one(ready, library):
    old = ready.get("/api/auth/settings").json()["api_key"]
    new = ready.post("/api/auth/apikey").json()["api_key"]
    assert new != old
    anon = make_client(library)
    assert anon.get("/api/status", headers={"X-Api-Key": old}).status_code == 401
    assert anon.get("/api/status", headers={"X-Api-Key": new}).status_code == 200


def test_security_settings(ready, library):
    s = ready.get("/api/auth/settings").json()
    assert s["enabled"] and s["username"] == "reader" and s["required"] == "enabled" and s["min_password"] == 8
    # Another device logged in with the old password.
    other = make_client(library, host="93.184.216.35")
    assert other.post("/api/auth/login", json={"username": "reader", "password": PASSWORD}).status_code == 200
    assert ready.put("/api/auth/settings", json={"password": "new password"}).status_code == 400  # no current password
    r = ready.put("/api/auth/settings", json={"password": "short", "current_password": PASSWORD})
    assert r.status_code == 400
    r = ready.put("/api/auth/settings", json={"username": "boss", "password": "new password 1",
                                              "current_password": PASSWORD})
    assert r.status_code == 200 and r.json()["username"] == "boss"
    assert ready.get("/api/series").status_code == 200  # this browser got a new cookie
    assert other.get("/api/series").status_code == 401  # the other one is logged out
    assert ready.put("/api/auth/settings", json={"required": "maybe"}).status_code == 400
    assert ready.put("/api/auth/settings", json={"required": "disabled_for_local"}).json()["required"] == "disabled_for_local"


def test_log_out_other_devices(ready, library):
    other = make_client(library, host="93.184.216.35")
    other.post("/api/auth/login", json={"username": "reader", "password": PASSWORD})
    assert ready.post("/api/auth/logout-everywhere").status_code == 200
    assert ready.get("/api/series").status_code == 200
    assert other.get("/api/series").status_code == 401


def test_home_network_can_skip_the_login(ready, library):
    home = make_client(library, host="192.168.1.30")
    assert home.get("/api/series").status_code == 401  # "Always" is the default
    ready.put("/api/auth/settings", json={"required": "disabled_for_local"})
    assert home.get("/api/series").status_code == 200
    assert home.get("/").status_code == 200
    assert home.get("/login").status_code == 303
    st = home.get("/api/auth/status").json()
    assert st["authenticated"] and st["local_bypass"] and st["username"] is None  # no log-out button
    assert make_client(library).get("/api/series").status_code == 401  # the internet still needs it


def test_reset_brings_back_the_setup(ready, library):
    Auth(library.settings.data_dir / "auth.json").reset()
    assert ready.get("/api/series").status_code == 401
    assert ready.get("/api/auth/status").json()["configured"] is False
    assert ready.post("/api/auth/setup", json={"username": "again", "password": PASSWORD}).status_code == 200


def test_external_auth_turns_logins_off(library, monkeypatch):
    library.settings.auth_method = "external"
    c = TestClient(create_app(library, start_background=False), follow_redirects=False)
    assert c.get("/").status_code == 200 and c.get("/api/series").status_code == 200
    st = c.get("/api/auth/status").json()
    assert st["enabled"] is False and st["authenticated"] is True
    assert c.get("/api/auth/settings").json()["enabled"] is False
    assert c.get("/login").status_code == 200  # the page itself sends the browser on


def test_auth_mode_from_the_environment(tmp_path, monkeypatch):
    from manhuascraper.config import Settings

    monkeypatch.setenv("MANHUASCRAPER_DATA", str(tmp_path))
    monkeypatch.delenv("MANHUASCRAPER_AUTH", raising=False)
    assert Settings.from_env().auth_method == "forms"
    monkeypatch.setenv("MANHUASCRAPER_AUTH", " External ")
    assert Settings.from_env().auth_method == "external"
    monkeypatch.setenv("MANHUASCRAPER_AUTH", "none")  # anything else keeps the login
    assert Settings.from_env().auth_method == "forms"


def test_create_app_defaults_to_requiring_a_login(library):
    c = TestClient(create_app(library, start_background=False), follow_redirects=False)
    assert c.get("/api/series").status_code == 401


# ---------------------------------------------------------------------- command line


def test_cli_show_reset_and_new_key(tmp_path, monkeypatch):
    monkeypatch.setenv("MANHUASCRAPER_DATA", str(tmp_path))
    runner = CliRunner()
    out = runner.invoke(cli_app, ["auth", "show"]).output
    assert "none yet" in out and "always" in out
    g = Auth(tmp_path / "auth.json")
    g.setup("reader", PASSWORD, required="disabled_for_local")
    out = runner.invoke(cli_app, ["auth", "show"]).output
    assert "reader" in out and "home network" in out and g.config.api_key in out
    assert runner.invoke(cli_app, ["auth", "reset"], input="n\n").exit_code == 1
    assert g.configured
    r = runner.invoke(cli_app, ["auth", "reset", "--yes"])
    assert r.exit_code == 0 and "login removed" in r.output and not g.configured
    r = runner.invoke(cli_app, ["auth", "new-api-key"])
    assert r.exit_code == 0 and r.output.strip() == g.config.api_key
