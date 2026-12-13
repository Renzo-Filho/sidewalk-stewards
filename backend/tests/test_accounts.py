import json
import stat
from datetime import datetime, timedelta, timezone

import pytest

import accounts
from conftest import PASSWORD, USER


def invite(auth_dir, purpose="invite", user=None, days=1):
    return accounts.Store(auth_dir).make_code(purpose, user, days)


def signup(client, code, username="helper1", password="a long enough secret"):
    return client.post("/api/auth/signup", json={"code": code, "username": username, "password": password})


def login(client, username=USER, password=PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_everything_but_health_and_login_needs_a_session(make_anonymous, make_client):
    anon = make_anonymous()
    assert anon.get("/api/health").status_code == 200
    for url in ("/api/config", "/api/data/network", "/tiles/16/1/2.jpg", "/api/auth/me", "/api/train/status/x"):
        assert anon.get(url).status_code == 401, url
    assert anon.post("/api/save-network", json={}).status_code == 401
    assert make_client().get("/api/auth/me").json() == {"user": USER}


def test_signup_with_an_invite_logs_in_and_uses_the_code(make_anonymous, auth_dir):
    client, code = make_anonymous(), invite(auth_dir)
    r = signup(client, code, username="Helper1")   # names are lower-cased
    assert r.status_code == 201 and r.json() == {"user": "helper1"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=604800" in cookie
    assert client.get("/api/auth/me").json() == {"user": "helper1"}
    again = signup(make_anonymous(), code, username="helper2")
    assert again.status_code == 400 and again.json() == {"reasons": [accounts.BAD_CODE]}
    assert signup(make_anonymous(), "made-up", username="helper3").status_code == 400


def test_signup_refusals(make_anonymous, auth_dir):
    client = make_anonymous()
    assert signup(client, invite(auth_dir), password="short").json()["reasons"][0].startswith("A password")
    assert signup(client, invite(auth_dir), username="a b").json()["reasons"][0].startswith("A user name")
    assert signup(client, invite(auth_dir)).status_code == 201
    assert signup(make_anonymous(), invite(auth_dir)).json() == {"reasons": ["That user name is taken."]}
    expired = invite(auth_dir, days=-1)
    assert signup(make_anonymous(), expired, username="late1").json() == {"reasons": [accounts.BAD_CODE]}
    assert make_anonymous().post("/api/auth/signup", content=b"[]").status_code == 400


def test_login_wrong_password_then_too_many(make_client, make_anonymous):
    make_client()   # creates the account
    client = make_anonymous()
    assert login(client, password="wrong password").status_code == 401
    assert login(client, username="nobody").json()["detail"] == "Wrong user name or password."
    for _ in range(accounts.FAIL_PER_USER - 1):
        login(client, password="wrong password")
    assert login(client).status_code == 429   # even the right password waits now
    assert login(client, username="nobody").status_code == 401   # other names are not locked


def test_logout_ends_every_session_of_the_user(make_client):
    laptop, phone = make_client(), make_client()
    assert phone.get("/api/config").status_code == 200
    assert laptop.post("/api/auth/logout").status_code == 200
    assert laptop.get("/api/config").status_code == 401
    assert phone.get("/api/config").status_code == 401
    assert login(phone).status_code == 200 and phone.get("/api/config").status_code == 200


def test_reset_code_sets_a_new_password_for_its_user_only(make_client, make_anonymous, auth_dir):
    old = make_client()
    code = invite(auth_dir, "reset", USER)
    assert signup(make_anonymous(), code, username="someone", password="new password 123").status_code == 400
    assert signup(make_anonymous(), code, username=USER, password="new password 123").status_code == 201
    assert old.get("/api/config").status_code == 401           # old sessions end
    assert login(make_anonymous()).status_code == 401           # old password gone
    assert login(make_anonymous(), password="new password 123").status_code == 200


def test_tampered_or_expired_cookie_is_refused(make_client, auth_dir, monkeypatch):
    client = make_client()
    token = client.cookies[accounts.COOKIE]
    raw, sig = token.split(".")
    forged = accounts.b64(accounts.unb64(raw).decode().replace(USER, "admin").encode())
    client.cookies.set(accounts.COOKIE, f"{forged}.{sig}")
    assert client.get("/api/config").status_code == 401
    client.cookies.set(accounts.COOKIE, "garbage")
    assert client.get("/api/config").status_code == 401
    client.cookies.set(accounts.COOKIE, token)
    assert client.get("/api/config").status_code == 200
    later = accounts.time.time() + accounts.SESSION_S + 1
    monkeypatch.setattr(accounts.time, "time", lambda: later)
    assert client.get("/api/config").status_code == 401


def test_check_for_caddy(make_client, make_anonymous):
    anon = make_anonymous()
    r = anon.get("/api/auth/check", headers={"X-Forwarded-Uri": "/?tile=3"}, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/login.html?next=%2F%3Ftile%3D3"
    r = anon.get("/api/auth/check", headers={"X-Forwarded-Uri": "/tiles/16/1/2.jpg"})
    assert r.status_code == 401
    r = make_client().get("/api/auth/check", headers={"X-Forwarded-Uri": "/"})
    assert r.status_code == 200 and r.headers["x-stewards-user"] == USER


def test_files_hold_no_secret_in_the_clear(make_client, auth_dir):
    make_client()
    code = invite(auth_dir)
    text = "".join(p.read_text() for p in auth_dir.glob("*.json"))
    assert PASSWORD not in text and code not in text
    for name in ("secret.key", "users.json", "invites.json"):
        assert stat.S_IMODE((auth_dir / name).stat().st_mode) == 0o600, name


def test_command_line(auth_dir, make_anonymous, monkeypatch, capsys):
    monkeypatch.setenv("AUTH_DIR", str(auth_dir))
    accounts.main(["invite", "--count", "2"])
    codes = capsys.readouterr().out.splitlines()[:2]
    assert signup(make_anonymous(), codes[0], username="helper1").status_code == 201
    accounts.main(["users"])
    assert capsys.readouterr().out.startswith("helper1\t")
    accounts.main(["reset", "helper1"])
    reset = capsys.readouterr().out.splitlines()[0]
    assert signup(make_anonymous(), reset, username="helper1", password="another long secret").status_code == 201
    client = make_anonymous()
    assert login(client, "helper1", "another long secret").status_code == 200
    accounts.main(["remove", "helper1"])
    assert client.get("/api/config").status_code == 401
    with pytest.raises(SystemExit):
        accounts.main(["remove", "helper1"])
    invites = json.loads((auth_dir / "invites.json").read_text())
    assert sum(1 for v in invites.values() if v["used"]) == 2
    assert datetime.fromisoformat(next(iter(invites.values()))["expires"].replace("Z", "+00:00")) > \
        datetime.now(timezone.utc) + timedelta(days=13)
