"""Bearer tokens for the proxy.

The proxy is open until the first token is generated; from then on every
request (bar /health and the web UI's page) must carry one, as
``Authorization: Bearer <token>`` or ``x-api-key: <token>``. Tokens are
made on the Settings page and kept in ``proxy_tokens.json`` in the data
directory (mode 0600): the SHA-256 the proxy checks against, and, so the
page can show a token again, the secret itself. Revoking is deleting the
row; regenerating gives a row a new secret and keeps its name and history.

An app that signs in to the dashboard with a deck account (Lumen on the
phone) can ask for a token in the same call: the account gets one of its
own, made on first sign-in and handed back on every one after, so the app
never needs a token pasted into it. Such a row carries the account's name
in ``user``; deleting the account, resetting its password or taking away
its Lumen access revokes it.

The dashboard talks to the proxy on the user's behalf (the Chat tab, the
Prompt Lab) and needs no token of its own: both processes run as the same
user, so they share ``proxy_internal.key`` (mode 0600), which the proxy
accepts whenever tokens are required. It is created on first use by
whichever process gets there first.

The proxy re-reads the token file when its mtime changes, so a token
works, or stops working, the moment it is saved — no restart.
"""

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time

from . import config

FILE = config.DATA_DIR / "proxy_tokens.json"
INTERNAL_FILE = config.DATA_DIR / "proxy_internal.key"
PREFIX = "nd_"
_lock = threading.Lock()
_cache = {"stamp": None, "tokens": []}
_touched: dict = {}   # token id -> when last_used was last written


def _stamp():
    try:
        st = FILE.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _read() -> list:
    """The stored rows, re-read only when the file changed."""
    stamp = _stamp()
    if stamp == _cache["stamp"]:
        return _cache["tokens"]
    tokens = []
    if stamp is not None:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("tokens", [])
            tokens = [t for t in data if isinstance(t, dict) and t.get("hash")]
        except (OSError, ValueError):
            tokens = []
    _cache["stamp"], _cache["tokens"] = stamp, tokens
    return tokens


def _write(tokens: list) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(FILE.parent), prefix=".tokens-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"tokens": tokens}, f, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _cache["stamp"], _cache["tokens"] = _stamp(), tokens


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _public(t: dict) -> dict:
    return {"id": t["id"], "name": t.get("name") or "", "prefix": t.get("prefix", ""),
            "created": t.get("created"), "rotated": t.get("rotated"), "last_used": t.get("last_used"),
            "showable": bool(t.get("secret")), "user": t.get("user")}


def list_tokens() -> list:
    with _lock:
        return [_public(t) for t in _read()]


def required() -> bool:
    """Whether the proxy demands a token: it does once any exist."""
    return bool(_read())


def _fresh() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def _row(name: str, user=None) -> tuple:
    secret = _fresh()
    row = {"id": secrets.token_hex(6), "name": (name or "").strip()[:64],
           "prefix": secret[:len(PREFIX) + 6], "hash": _hash(secret), "secret": secret,
           "created": int(time.time()), "last_used": None}
    if user is not None:
        row["user"] = user
    return row, secret


def create(name: str) -> tuple:
    """A new token: (its public row, the secret)."""
    row, secret = _row(name)
    with _lock:
        tokens = list(_read())
        tokens.append(row)
        _write(tokens)
    return _public(row), secret


def for_user(user: str, rotate: bool = False) -> tuple:
    """The token issued to a deck account at sign-in: (public row, secret),
    made on first use. An existing one is handed back as it is, or given a
    new secret when ``rotate`` (or when its secret is not on file)."""
    with _lock:
        tokens = list(_read())
        for t in tokens:
            if t.get("user") == user:
                if rotate or not t.get("secret"):
                    new = _fresh()
                    t.update({"prefix": new[:len(PREFIX) + 6], "hash": _hash(new), "secret": new,
                              "rotated": int(time.time())})
                    _write(tokens)
                return _public(t), t["secret"]
        row, secret = _row(f"Lumen ({user})" if user else "Lumen", user)
        tokens.append(row)
        _write(tokens)
    return _public(row), secret


def revoke_user(user: str) -> int:
    """Revoke the token a deck account was issued; how many went."""
    with _lock:
        tokens = list(_read())
        keep = [t for t in tokens if t.get("user") != user]
        if len(keep) != len(tokens):
            _write(keep)
        return len(tokens) - len(keep)


def secret(token_id: str):
    """A token's secret, or None when there is no such token or it was made
    before secrets were kept (regenerate it to get one that can be shown)."""
    with _lock:
        for t in _read():
            if t.get("id") == token_id:
                return t.get("secret") or None
    return None


def regenerate(token_id: str):
    """Give a token a new secret; the old one stops working at once. The
    (public row, secret), or None when there is no such token."""
    new = _fresh()
    with _lock:
        tokens = list(_read())
        for t in tokens:
            if t.get("id") == token_id:
                t.update({"prefix": new[:len(PREFIX) + 6], "hash": _hash(new), "secret": new,
                          "rotated": int(time.time())})
                _write(tokens)
                return _public(t), new
    return None


def revoke(token_id: str) -> bool:
    with _lock:
        tokens = list(_read())
        keep = [t for t in tokens if t.get("id") != token_id]
        if len(keep) == len(tokens):
            return False
        _write(keep)
        return True


def verify(secret: str):
    """The row the secret belongs to, or None. The dashboard's internal
    key verifies as a row of its own, never listed and never revocable."""
    if not secret:
        return None
    h = _hash(secret)
    for t in _read():
        if hmac.compare_digest(t.get("hash", ""), h):
            return t
    internal = _read_internal()
    if internal and hmac.compare_digest(internal, secret):
        return {"id": "internal", "name": "NeuralDeck dashboard", "internal": True}
    return None


def touch(token_id: str, every: float = 60.0) -> None:
    """Record a use, at most once a minute per token (it rewrites the file)."""
    if token_id == "internal":
        return
    now = time.time()
    if now - _touched.get(token_id, 0) < every:
        return
    _touched[token_id] = now
    with _lock:
        tokens = list(_read())
        for t in tokens:
            if t.get("id") == token_id:
                t["last_used"] = int(now)
                break
        else:
            return
        try:
            _write(tokens)
        except OSError:
            pass


def _read_internal():
    try:
        return INTERNAL_FILE.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def internal_key() -> str:
    """The dashboard's own key, created on first use."""
    key = _read_internal()
    if key:
        return key
    INTERNAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    fresh = "ndi_" + secrets.token_urlsafe(32)
    try:
        fd = os.open(str(INTERNAL_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return _read_internal() or fresh   # the other process won the race
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(fresh)
    return fresh
