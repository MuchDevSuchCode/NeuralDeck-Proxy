"""Each account's own keys for outside services (GitHub, Paperless-ngx).

One row per account and service in ``connections.json`` (mode 0600). A
token is used only for the account that saved it and is never sent back
to a browser: the account sees that one is set, a short hint, and who
the service says it belongs to.
"""

import re
import threading
import time

from . import config, users

FILE = config.DATA_DIR / "connections.json"
KINDS = {
    # what a token of each kind looks like, loosely: enough to catch a paste of the wrong thing
    "github": re.compile(r"^(gh[pousr]_[A-Za-z0-9]{20,255}|github_pat_[A-Za-z0-9_]{20,255})$"),
    "paperless": re.compile(r"^[A-Za-z0-9]{20,128}$"),
}
_lock = threading.Lock()


class ConnectionError_(ValueError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _kind(kind) -> str:
    if kind not in KINDS:
        raise ConnectionError_(404, "no such connection")
    return kind


def get(name: str, kind: str):
    """The account's saved row for a service, or None."""
    with _lock:
        return next((dict(r) for r in users._read(FILE)
                     if r.get("name") == name and r.get("kind") == kind), None)


def token(name: str, kind: str) -> str:
    row = get(name or "", kind)
    return (row or {}).get("token") or ""


def save(name: str, kind: str, tok, who=None) -> None:
    """Save (or with tok None, forget) the account's token for a service."""
    kind = _kind(kind)
    if tok is not None:
        tok = str(tok).strip()
        if not KINDS[kind].match(tok):
            raise ConnectionError_(400, "that does not look like a " + kind + " token")
    with _lock:
        rows = users._read(FILE)
        keep = [r for r in rows if not (r.get("name") == name and r.get("kind") == kind)]
        if tok:
            keep.append({"name": name, "kind": kind, "token": tok, "who": who, "saved": int(time.time())})
        elif len(keep) == len(rows):
            return
        users._write(FILE, keep)


def forget_account(name: str) -> None:
    with _lock:
        rows = users._read(FILE)
        keep = [r for r in rows if r.get("name") != name]
        if len(keep) != len(rows):
            users._write(FILE, keep)


def public(name: str) -> dict:
    """What the account sees of its connections: never the tokens."""
    out = {}
    for kind in KINDS:
        r = get(name, kind)
        t = (r or {}).get("token") or ""
        out[kind] = ({"set": True, "hint": f"{t[:6]}…{t[-4:]}", "who": r.get("who"), "saved": r.get("saved")}
                     if t else {"set": False})
    return out
