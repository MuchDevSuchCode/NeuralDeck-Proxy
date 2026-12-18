"""Names the proxy answers to that are not models themselves.

An **alias** is a stable name for whatever model should currently answer
it: clients keep sending ``coder`` and the list behind it is changed here.
The targets are tried in order and the first one being served answers, so a
second target is a standby for the first.

A **router** is a name that picks the model per request, from what the
request contains: an image, tools, how long the prompt is, how many turns
the conversation has, or words it mentions. Its rules are read top to
bottom and the first one that holds decides; when none does, the router's
default model answers. A rule may send to an alias.

**Load on request** starts a model nobody launched when a request names
it, stopping the least recently used one first if it would not fit. The
dashboard does the launching (deck.py); this file holds the switch.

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
MAX_ROUTERS = 16
MAX_RULES = 32
MAX_KEYWORDS = 40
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
    return {"aliases": [], "routers": [],
            "autoload": {"enabled": False, "evict": True, "timeout": 600, "pinned": [],
                         # may an MCP client (mcp_server.py) load and stop models?
                         "mcp_manage": False,
                         # with load on request on: do /v1/models and
                         # /api/tags also name the models that are stopped?
                         "list_unloaded": True}}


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
                    auto = {**data["autoload"], **(raw.get("autoload") if isinstance(raw.get("autoload"), dict) else {})}
                    data.update({k: raw[k] for k in data if isinstance(raw.get(k), type(data[k]))})
                    data["autoload"] = auto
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
    data = load()
    return [(r["name"], "alias", ", ".join(r["targets"])) for r in data["aliases"]] \
        + [(r["name"], "router", r["default"]) for r in data["routers"]]


# ── routers ──────────────────────────────────────────────────────────────

# condition -> kind of value. Sizes are characters, of the last user message
# (chars) or of everything sent (total_chars); turns are user messages.
CONDITIONS = {"has_images": bool, "has_tools": bool,
              "min_chars": int, "max_chars": int,
              "min_total_chars": int, "max_total_chars": int,
              "min_turns": int, "max_turns": int, "keywords": list}


def _when(raw) -> dict:
    if not isinstance(raw, dict) or not raw:
        raise RoutingError("each rule needs a condition")
    out = {}
    for key, val in raw.items():
        kind = CONDITIONS.get(key)
        if kind is None:
            raise RoutingError(f"unknown condition '{key}'")
        if kind is bool:
            if not isinstance(val, bool):
                raise RoutingError(f"{key} must be true or false")
        elif kind is int:
            if isinstance(val, bool) or not isinstance(val, int) or not 0 <= val <= 100_000_000:
                raise RoutingError(f"{key} must be a whole number")
        else:
            if isinstance(val, str):
                val = re.split(r"[,\n]", val)
            if not isinstance(val, list):
                raise RoutingError("keywords must be a list of words")
            val = [w.strip().lower()[:80] for w in val if isinstance(w, str) and w.strip()]
            if not val or len(val) > MAX_KEYWORDS:
                raise RoutingError(f"keywords needs between 1 and {MAX_KEYWORDS} words")
        out[key] = val
    return out


def set_router(name, default, rules, old: str = None) -> dict:
    name = _name(name, "a router")
    default = _model(default, "the default model")
    if not isinstance(rules, list):
        raise RoutingError("rules must be a list")
    if len(rules) > MAX_RULES:
        raise RoutingError(f"a router takes at most {MAX_RULES} rules")
    clean = []
    for r in rules:
        if not isinstance(r, dict):
            raise RoutingError("each rule needs a condition and a model")
        clean.append({"when": _when(r.get("when")), "model": _model(r.get("model"), "each rule")})
    if any(norm(m) == norm(name) for m in [default] + [r["model"] for r in clean]):
        raise RoutingError("a router cannot send to itself")
    data = json.loads(json.dumps(load()))
    rows = data["routers"]
    if any(norm(m) == norm(r["name"]) for r in rows if r["name"] != old
           for m in [default] + [c["model"] for c in clean]):
        raise RoutingError("a router cannot send to another router")
    at = next((i for i, r in enumerate(rows) if r["name"] == old), None) if old else None
    if old and at is None:
        raise RoutingError("no such router", 404)
    _taken(data, name, skip=("routers", rows[at]["name"]) if at is not None else ())
    row = {"name": name, "default": default, "rules": clean}
    if at is None:
        if len(rows) >= MAX_ROUTERS:
            raise RoutingError(f"at most {MAX_ROUTERS} routers")
        rows.append(row)
    else:
        rows[at] = row
    _save(data)
    return row


def remove_router(name: str) -> None:
    data = json.loads(json.dumps(load()))
    keep = [r for r in data["routers"] if r["name"] != name]
    if len(keep) == len(data["routers"]):
        raise RoutingError("no such router", 404)
    data["routers"] = keep
    _save(data)


def _text_of(content, facts: dict) -> str:
    """The text of one message's content, noting any image on the way."""
    if isinstance(content, str):
        return content
    out = []
    for part in content if isinstance(content, list) else []:
        if isinstance(part, str):
            out.append(part)
        elif isinstance(part, dict):
            kind = part.get("type") or ""
            if "image" in kind or kind in ("video_url", "input_video"):
                facts["has_images"] = True
            elif isinstance(part.get("text"), str):
                out.append(part["text"])
            elif isinstance(part.get("content"), (str, list)):     # a tool result
                out.append(_text_of(part["content"], facts))
    return "\n".join(out)


def facts(payload) -> dict:
    """What the rules look at, read from a chat, Messages, Responses or
    completion body."""
    f = {"has_images": False, "has_tools": False, "chars": 0, "total_chars": 0, "turns": 0, "text": ""}
    if not isinstance(payload, dict):
        return f
    f["has_tools"] = bool(payload.get("tools"))
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        msgs = payload.get("input") if isinstance(payload.get("input"), list) else None
    if msgs is None:
        prompt = payload.get("prompt") if isinstance(payload.get("prompt"), str) else payload.get("input")
        msgs = [{"role": "user", "content": prompt if isinstance(prompt, str) else ""}]
    instr = payload.get("instructions")
    total = len(_text_of(payload.get("system"), f)) + (len(instr) if isinstance(instr, str) else 0)
    last = ""
    for m in msgs:
        if not isinstance(m, dict):
            continue
        text = _text_of(m.get("content"), f)
        total += len(text)
        # a turn is something the person said, not a tool result sent back
        said = m.get("role") == "user" and not (
            isinstance(m.get("content"), list) and m["content"]
            and all(isinstance(p, dict) and p.get("type") == "tool_result" for p in m["content"]))
        if said:
            f["turns"] += 1
            last = text
    f.update(chars=len(last), total_chars=total, text=last.lower())
    return f


def _holds(when: dict, f: dict) -> bool:
    for key, val in when.items():
        if key in ("has_images", "has_tools"):
            ok = f[key] == val
        elif key == "keywords":
            ok = any(w in f["text"] for w in val)
        else:
            side, _, what = key.partition("_")
            ok = f[what] >= val if side == "min" else f[what] <= val
        if not ok:
            return False
    return True


def find_router(model):
    if not isinstance(model, str) or not model or "/" in model:
        return None
    want = norm(model)
    return next((r for r in load()["routers"] if norm(r["name"]) == want), None)


def route(model, payload):
    """(model to use, number of the rule that chose it or None for the
    default) when `model` is a router; None when it is not."""
    router = find_router(model)
    if router is None:
        return None
    f = facts(payload)
    for n, rule in enumerate(router["rules"], 1):
        if _holds(rule["when"], f):
            return rule["model"], n
    return router["default"], None


# ── load on request ──────────────────────────────────────────────────────

def set_autoload(enabled=None, evict=None, timeout=None, pinned=None, mcp_manage=None,
                 list_unloaded=None) -> dict:
    data = json.loads(json.dumps(load()))
    auto = data["autoload"]
    for key, val in (("enabled", enabled), ("evict", evict), ("mcp_manage", mcp_manage),
                     ("list_unloaded", list_unloaded)):
        if val is not None:
            if not isinstance(val, bool):
                raise RoutingError(f"{key} must be true or false")
            auto[key] = val
    if timeout is not None:
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 30 <= timeout <= 3600:
            raise RoutingError("the wait must be between 30 and 3600 seconds")
        auto["timeout"] = timeout
    if pinned is not None:
        if isinstance(pinned, str):
            pinned = re.split(r"[,\n]", pinned)
        if not isinstance(pinned, list) or len(pinned) > 64:
            raise RoutingError("pinned must be a list of model names")
        auto["pinned"] = [_model(m, "each pinned model") for m in pinned if isinstance(m, str) and m.strip()]
    _save(data)
    return auto


def autoload() -> dict:
    return load()["autoload"]


def is_pinned(alias) -> bool:
    want = norm(alias)
    return any(norm(p) == want or want.startswith(norm(p) + "-") for p in autoload()["pinned"])
