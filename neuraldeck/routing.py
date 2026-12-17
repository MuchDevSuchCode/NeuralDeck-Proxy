"""Names the proxy answers to that are not models themselves.

An **alias** is a stable name for whatever model should currently answer
it: clients keep sending ``coder`` and the list behind it is changed here.
The targets are tried in order and the first one being served answers, so a
second target is a standby for the first.

The list is routing.json in the data directory. The proxy re-reads it when
it changes; nothing restarts.
"""
from __future__ import annotations

import json
import re
import threading

from . import config

FILE = config.DATA_DIR / "routing.json"
MAX_ALIASES = 64
MAX_TARGETS = 8
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,79}$")

_lock = threading.Lock()
_cache = {"mtime": None, "data": None}


class RoutingError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def norm(s) -> str:
    """How model names are compared, the same way the proxy does it."""
    s = (s or "").split("/")[-1]
    return re.sub(r"[._]", "-", re.sub(r"(\.gguf|-gguf)$", "", s.lower()))


def _blank() -> dict:
    return {"aliases": []}


def load() -> dict:
    """The saved setup. Re-read when the file changes on disk."""
    try:
        mtime = FILE.stat().st_mtime_ns
    except OSError:
        mtime = None
    with _lock:
        if _cache["data"] is not None and _cache["mtime"] == mtime:
            return _cache["data"]
        data = _blank()
        if mtime is not None:
            try:
                raw = json.loads(FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data.update({k: raw[k] for k in data if isinstance(raw.get(k), type(data[k]))})
            except (OSError, ValueError):
                pass
        _cache.update(mtime=mtime, data=data)
        return data


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(FILE)
    with _lock:
        _cache.update(mtime=None, data=None)


def _name(value, what: str) -> str:
    name = (value or "").strip() if isinstance(value, str) else ""
    if not _NAME.match(name):
        raise RoutingError(f"{what} needs a name of letters, digits, dots, dashes, underscores or colons (up to 80)")
    return name


def _model(value, what: str) -> str:
    m = (value or "").strip() if isinstance(value, str) else ""
    if not m or len(m) > 200:
        raise RoutingError(f"{what} needs a model name")
    return m


def _taken(data: dict, name: str, skip: tuple = ()) -> None:
    """A virtual name must be the only one of its kind."""
    for kind in ("aliases", "routers"):
        for row in data.get(kind, []):
            if (kind, row["name"]) != skip and norm(row["name"]) == norm(name):
                raise RoutingError(f"'{row['name']}' is already in use", 409)


# ── aliases ──────────────────────────────────────────────────────────────

def set_alias(name, targets, old: str = None) -> dict:
    name = _name(name, "an alias")
    if isinstance(targets, str):
        targets = [t for t in re.split(r"[,\n]", targets)]
    if not isinstance(targets, list):
        raise RoutingError("an alias needs at least one model to point at")
    targets = [_model(t, "each target") for t in targets if isinstance(t, str) and t.strip()]
    if not targets:
        raise RoutingError("an alias needs at least one model to point at")
    if len(targets) > MAX_TARGETS:
        raise RoutingError(f"an alias takes at most {MAX_TARGETS} models")
    if any(norm(t) == norm(name) for t in targets):
        raise RoutingError("an alias cannot point at itself")
    data = json.loads(json.dumps(load()))
    rows = data["aliases"]
    at = next((i for i, r in enumerate(rows) if r["name"] == old), None) if old else None
    if old and at is None:
        raise RoutingError("no such alias", 404)
    _taken(data, name, skip=("aliases", rows[at]["name"]) if at is not None else ())
    row = {"name": name, "targets": targets}
    if at is None:
        if len(rows) >= MAX_ALIASES:
            raise RoutingError(f"at most {MAX_ALIASES} aliases")
        rows.append(row)
    else:
        rows[at] = row
    _save(data)
    return row


def remove_alias(name: str) -> None:
    data = json.loads(json.dumps(load()))
    keep = [r for r in data["aliases"] if r["name"] != name]
    if len(keep) == len(data["aliases"]):
        raise RoutingError("no such alias", 404)
    data["aliases"] = keep
    _save(data)


def alias_targets(model) -> list | None:
    """The models an alias points at, in order; None when it is not one."""
    if not isinstance(model, str) or not model:
        return None
    want = norm(model)
    for row in load()["aliases"]:
        if norm(row["name"]) == want and "/" not in model:
            return list(row["targets"])
    return None


def virtual_names() -> list:
    """What /v1/models lists beside the real models: (name, kind, detail)."""
    return [(r["name"], "alias", ", ".join(r["targets"])) for r in load()["aliases"]]
