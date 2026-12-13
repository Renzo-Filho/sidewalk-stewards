"""Accounts: invite codes, users and sessions (a signed cookie), and the commands that manage them.

    python accounts.py invite [--count N] [--days D]   one-time codes that each create one account
    python accounts.py users                           the accounts
    python accounts.py reset NAME [--days D]           a one-time code with which NAME sets a new password
    python accounts.py remove NAME                     delete an account and end its sessions

In Docker: docker compose exec api python accounts.py invite

AUTH_DIR (default ./auth at the repository root) holds users.json, invites.json and secret.key. Passwords are
kept as salted scrypt hashes and codes as SHA-256 hashes; nothing in the folder can be used to log in as someone.
"""
import argparse
import base64
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
COOKIE = "stewards_session"
SESSION_S = 7 * 24 * 3600
USER_RE = re.compile(r"[a-z0-9][a-z0-9_.-]{2,31}")
PASSWORD_MIN, PASSWORD_MAX = 10, 256
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
FAIL_WINDOW_S, FAIL_PER_USER, FAIL_PER_IP = 15 * 60, 10, 50
# Paths under /api and /tiles that answer without a session.
OPEN_PATHS = {"/api/health", "/api/auth/login", "/api/auth/signup", "/api/auth/check"}
BAD_CODE = "This code is not valid, was already used, or has expired."


def auth_dir(env=os.environ) -> Path:
    path = Path(env.get("AUTH_DIR") or "auth").expanduser()
    return (path if path.is_absolute() else REPO_ROOT / path).resolve()


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${b64(salt)}${b64(key)}"


def check_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, key = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=unb64(salt), n=int(n), r=int(r), p=int(p), dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, unb64(key))


DUMMY_HASH = hash_password(secrets.token_hex(8))   # unknown users cost the same time as known ones


def code_key(code: str) -> str:
    return hashlib.sha256(code.strip().encode()).hexdigest()


class Store:
    """The account files. A lock file serialises the server and the command line, which are separate processes."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._thread_lock = threading.Lock()

    @contextmanager
    def locked(self):
        with self._thread_lock, open(self.folder / ".lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def read(self, name: str) -> dict:
        path = self.folder / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def write(self, name: str, data: dict) -> None:
        fd, tmp = tempfile.mkstemp(dir=self.folder, prefix=f".{name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:   # mkstemp makes it 0600
                json.dump(data, f, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.folder / name)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def secret(self) -> bytes:
        path = self.folder / "secret.key"
        with self.locked():
            if not path.is_file():
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(os.urandom(32))
            return path.read_bytes()

    # ── Codes ──

    def make_code(self, purpose: str, user: str | None, days: float) -> str:
        code = secrets.token_urlsafe(12)
        expires = datetime.now(timezone.utc) + timedelta(days=days)
        with self.locked():
            invites = self.read("invites.json")
            invites[code_key(code)] = {"purpose": purpose, "user": user, "created": now_iso(),
                                       "expires": expires.strftime("%Y-%m-%dT%H:%M:%SZ"), "used": None}
            self.write("invites.json", invites)
        return code

    def use_code(self, code: str, username: str, password: str) -> str:
        """Create an account (invite) or set a new password (reset). Raises ValueError with the reason."""
        with self.locked():
            invites, users = self.read("invites.json"), self.read("users.json")
            entry = invites.get(code_key(code))
            if not entry or entry["used"] or entry["expires"] < now_iso():
                raise ValueError(BAD_CODE)
            if entry["purpose"] == "reset":
                if username != entry["user"] or username not in users:
                    raise ValueError(BAD_CODE)
                users[username].update(hash=hash_password(password), gen=users[username]["gen"] + 1)
            else:
                if username in users:
                    raise ValueError("That user name is taken.")
                users[username] = {"hash": hash_password(password), "created": now_iso(), "gen": 0}
            entry["used"] = {"by": username, "at": now_iso()}
            self.write("users.json", users)
            self.write("invites.json", invites)
        return username


def password_reasons(username: str, password) -> list[str]:
    reasons = []
    if not USER_RE.fullmatch(username):
        reasons.append("A user name has 3 to 32 characters: lower-case letters, digits, '.', '_' or '-', "
                       "starting with a letter or digit.")
    if not isinstance(password, str) or not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        reasons.append(f"A password has {PASSWORD_MIN} to {PASSWORD_MAX} characters.")
    return reasons


# ── The web side ─────────────────────────────────────────────────────────────

def make_auth(folder: Path, cookie_secure: bool):
    """(router, middleware) for create_app. The middleware refuses /api and /tiles without a session."""
    from fastapi import APIRouter, HTTPException, Request
    from fastapi.responses import JSONResponse, RedirectResponse, Response

    store = Store(folder)
    secret = store.secret()
    fails: dict[str, deque] = defaultdict(deque)
    fails_lock = threading.Lock()
    users_memo: dict = {}

    def users() -> dict:
        path = folder / "users.json"
        key = path.stat().st_mtime_ns if path.is_file() else None
        if users_memo.get("key") != key or "users" not in users_memo:
            users_memo.update(key=key, users=store.read("users.json"))
        return users_memo["users"]

    def sign(payload: str) -> str:
        return b64(hmac.new(secret, payload.encode(), hashlib.sha256).digest())

    def token_for(name: str) -> str:
        payload = f"{name}:{users()[name]['gen']}:{int(time.time()) + SESSION_S}"
        return f"{b64(payload.encode())}.{sign(payload)}"

    def session_user(request: Request) -> str | None:
        token = request.cookies.get(COOKIE, "")
        try:
            raw, sig = token.split(".")
            payload = unb64(raw).decode()
            name, gen, exp = payload.split(":")
        except (ValueError, UnicodeDecodeError):
            return None
        if not hmac.compare_digest(sig, sign(payload)) or int(exp) < time.time():
            return None
        user = users().get(name)
        return name if user and str(user["gen"]) == gen else None

    def client_ip(request: Request) -> str:
        # Only Caddy reaches the API (a Unix socket), so its X-Forwarded-For is trusted.
        forwarded = request.headers.get("x-forwarded-for", "")
        return forwarded.split(",")[0].strip() or (request.client.host if request.client else "?")

    def too_many(keys: list[str]) -> bool:
        cutoff = time.time() - FAIL_WINDOW_S
        with fails_lock:
            for k in keys:
                while fails[k] and fails[k][0] < cutoff:
                    fails[k].popleft()
            return any(len(fails[k]) >= (FAIL_PER_USER if k.startswith("u:") else FAIL_PER_IP) for k in keys)

    def failed(keys: list[str]) -> None:
        with fails_lock:
            for k in keys:
                fails[k].append(time.time())

    def logged_in(name: str, status: int = 200) -> Response:
        response = JSONResponse({"user": name}, status_code=status)
        response.set_cookie(COOKIE, token_for(name), max_age=SESSION_S, httponly=True, samesite="strict",
                            secure=cookie_secure, path="/")
        return response

    async def body_of(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Send a JSON object.")
        return body

    router = APIRouter(prefix="/api/auth")

    @router.post("/login")
    async def login(request: Request) -> Response:
        body = await body_of(request)
        name, password = str(body.get("username", "")).strip().lower(), body.get("password")
        keys = [f"u:{name}", f"ip:{client_ip(request)}"]
        if too_many(keys):
            raise HTTPException(status_code=429, detail="Too many failed attempts. Wait 15 minutes and try again.")
        user = users().get(name)
        ok = check_password(password if isinstance(password, str) else "", user["hash"] if user else DUMMY_HASH)
        if not (ok and user):
            failed(keys)
            raise HTTPException(status_code=401, detail="Wrong user name or password.")
        return logged_in(name)

    @router.post("/signup")
    async def signup(request: Request) -> Response:
        body = await body_of(request)
        name, password, code = (str(body.get("username", "")).strip().lower(), body.get("password"),
                                str(body.get("code", "")))
        keys = [f"ip:{client_ip(request)}"]
        if too_many(keys):
            raise HTTPException(status_code=429, detail="Too many failed attempts. Wait 15 minutes and try again.")
        reasons = password_reasons(name, password)
        if reasons:
            return JSONResponse({"reasons": reasons}, status_code=400)
        try:
            store.use_code(code, name, password)
        except ValueError as err:
            failed(keys)
            return JSONResponse({"reasons": [str(err)]}, status_code=400)
        users_memo.clear()
        return logged_in(name, 201)

    @router.post("/logout")
    def logout(request: Request) -> Response:
        name = session_user(request)
        if name:
            with store.locked():   # ends this user's sessions everywhere
                all_users = store.read("users.json")
                if name in all_users:
                    all_users[name]["gen"] += 1
                    store.write("users.json", all_users)
            users_memo.clear()
        response = JSONResponse({"user": None})
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict", secure=cookie_secure)
        return response

    @router.get("/me")
    def me(request: Request) -> dict:
        return {"user": request.state.user}

    @router.get("/check")
    def check(request: Request) -> Response:
        """Caddy's forward_auth: 200 with the session, else a login redirect for pages and 401 for data."""
        name = session_user(request)
        if name:
            return Response(status_code=200, headers={"X-Stewards-User": name})
        uri = request.headers.get("x-forwarded-uri", "/")
        if uri.startswith(("/api/", "/tiles/")):
            return JSONResponse({"detail": "Log in first."}, status_code=401)
        from urllib.parse import quote
        return RedirectResponse(f"/login.html?next={quote(uri, safe='')}", status_code=302)

    async def middleware(request: Request, call_next):
        path = request.url.path
        if path.startswith(("/api/", "/tiles/")) and path not in OPEN_PATHS:
            request.state.user = session_user(request)
            if not request.state.user:
                return JSONResponse({"detail": "Log in first."}, status_code=401)
        return await call_next(request)

    return router, middleware


# ── Command line ─────────────────────────────────────────────────────────────

def main(argv=None) -> None:
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / ".env")
    ap = argparse.ArgumentParser(description="Stewards accounts: " + __doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("invite", help="one-time codes that each create one account")
    inv.add_argument("--count", type=int, default=1)
    inv.add_argument("--days", type=float, default=14)
    sub.add_parser("users", help="list the accounts")
    reset = sub.add_parser("reset", help="a one-time code with which NAME sets a new password")
    reset.add_argument("name")
    reset.add_argument("--days", type=float, default=3)
    remove = sub.add_parser("remove", help="delete an account and end its sessions")
    remove.add_argument("name")
    args = ap.parse_args(argv)

    store = Store(auth_dir())
    if args.command == "invite":
        for _ in range(args.count):
            print(store.make_code("invite", None, args.days))
        print(f"Each code creates one account and expires in {args.days:g} days.")
    elif args.command == "users":
        for name, u in sorted(store.read("users.json").items()):
            print(f"{name}\tcreated {u['created']}")
    elif args.command == "reset":
        if args.name not in store.read("users.json"):
            raise SystemExit(f"No account named {args.name!r}.")
        print(store.make_code("reset", args.name, args.days))
        print(f"{args.name} enters this code, their user name and a new password under 'Create account or "
              f"reset password'. It expires in {args.days:g} days.")
    elif args.command == "remove":
        with store.locked():
            users = store.read("users.json")
            if users.pop(args.name, None) is None:
                raise SystemExit(f"No account named {args.name!r}.")
            store.write("users.json", users)
        print(f"Removed {args.name}; their sessions have ended.")


if __name__ == "__main__":
    main()
