"""Remote servers: other OpenAI-compatible machines the proxy routes to.

A second inference box (another NeuralDeck, llama-server, vLLM, Ollama,
LM Studio, a hosted API) is listed here by its base URL and, when it wants
one, an API key. The proxy then offers that server's models beside the ones
launched on this machine and sends a request to whichever server has the
model it names.

The list is its own file, not config.json: it holds API keys (so it is
0600 and never part of a config export), and the proxy re-reads it when it
changes, so adding a server needs no restart.

Both processes use this module. The proxy calls instances() from a worker
thread on each discovery pass; the deck calls cached() from its sampler,
which never waits on the network.
"""

import json
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import httpx

from . import config

FILE = config.DATA_DIR / "remote_servers.json"
MAX_SERVERS = 16
MAX_MODELS = 200          # per server; a hosted API can list hundreds
PROPS_MODELS = 12         # models asked for their own /props on a router
OK_TTL = 15.0             # seconds a good answer is trusted
FAIL_TTL = 30.0           # a server that did not answer is left alone this long

_lock = threading.Lock()
_file = {"sig": None, "rows": []}
_state: dict = {}         # server id -> {"ts", "ok", "error", "instances", "sig"}
_probe_gate = threading.Lock()
_bg = {"running": False}


class RemoteError(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.status = status


# ── the list ────────────────────────────────────────────────────────────────

def _read() -> list:
    try:
        st = os.stat(FILE)
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        _file.update(sig=None, rows=[])
        return []
    if sig != _file["sig"]:
        try:
            data = json.loads(FILE.read_text(encoding="utf-8"))
            rows = [r for r in data if isinstance(r, dict) and r.get("id") and r.get("url")] \
                if isinstance(data, list) else []
        except (OSError, ValueError):
            rows = []
        _file.update(sig=sig, rows=rows)
    return _file["rows"]


def _write(rows: list) -> None:
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, FILE)
    _file["sig"] = None


def load() -> list:
    """Every listed server, keys included. For this process only."""
    with _lock:
        return [dict(r) for r in _read()]


def base_url(url) -> str:
    """The server's root as the proxy uses it: scheme://host[:port][/prefix],
    with a trailing /v1 (and anything after it) taken off, since every path
    the proxy forwards starts with /v1 itself."""
    url = str(url or "").strip()
    if url and "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise RemoteError("the address is a URL like http://gpu-box.lan:8080")
    if parts.username or parts.password:
        raise RemoteError("put the key in the API key box, not in the address")
    path = re.sub(r"/v1(/.*)?$", "", parts.path.rstrip("/"))
    return f"{parts.scheme}://{parts.netloc}{path}"


def _name(name, rows: list, skip=None) -> str:
    name = re.sub(r"\s+", " ", str(name or "")).strip()
    if not name:
        raise RemoteError("give the server a name")
    if len(name) > 40 or not re.match(r"^[\w][\w .\-]*$", name):
        raise RemoteError("a name is up to 40 letters, digits, spaces, dots and dashes")
    if any(r["id"] != skip and str(r.get("name", "")).lower() == name.lower() for r in rows):
        raise RemoteError(f"there is already a server called {name}", 409)
    return name


def _key(key) -> str:
    key = str(key or "").strip()
    if len(key) > 4096 or re.search(r"[\r\n\x00]", key):
        raise RemoteError("that does not look like an API key")
    return key


def _public(r: dict) -> dict:
    key = r.get("api_key") or ""
    st = _state.get(r["id"]) or {}
    fresh = st.get("sig") == _sig(r)
    return {"id": r["id"], "name": r.get("name"), "url": r.get("url"),
            "enabled": bool(r.get("enabled", True)), "has_key": bool(key),
            "key_hint": ("…" + key[-4:]) if len(key) >= 12 else ("set" if key else ""),
            "checked": st.get("ts_wall") if fresh else None,
            "ok": st.get("ok") if fresh else None,
            "error": st.get("error") if fresh else None,
            "models": [i["alias"] for i in st.get("instances") or []] if fresh else []}


def public() -> list:
    """The list as the settings page shows it: no keys."""
    with _lock:
        return [_public(r) for r in _read()]


def add(name, url, api_key="", enabled=True) -> dict:
    with _lock:
        rows = [dict(r) for r in _read()]
        if len(rows) >= MAX_SERVERS:
            raise RemoteError(f"at most {MAX_SERVERS} servers")
        row = {"id": secrets.token_hex(6), "name": _name(name, rows), "url": base_url(url),
               "api_key": _key(api_key), "enabled": bool(enabled), "added": int(time.time())}
        if any(r["url"] == row["url"] for r in rows):
            raise RemoteError("that address is already listed", 409)
        rows.append(row)
        _write(rows)
        return _public(row)


def update(sid: str, fields: dict) -> dict:
    """Change a server. A key left out stays; an empty one removes it."""
    with _lock:
        rows = [dict(r) for r in _read()]
        row = next((r for r in rows if r["id"] == sid), None)
        if row is None:
            raise RemoteError("no such server", 404)
        if "name" in fields:
            row["name"] = _name(fields["name"], rows, skip=sid)
        if "url" in fields:
            url = base_url(fields["url"])
            if any(r["id"] != sid and r["url"] == url for r in rows):
                raise RemoteError("that address is already listed", 409)
            row["url"] = url
        if "api_key" in fields and fields["api_key"] is not None:
            row["api_key"] = _key(fields["api_key"])
        if "enabled" in fields:
            row["enabled"] = bool(fields["enabled"])
        _write(rows)
        return _public(row)


def remove(sid: str) -> None:
    with _lock:
        rows = [dict(r) for r in _read()]
        if not any(r["id"] == sid for r in rows):
            raise RemoteError("no such server", 404)
        _write([r for r in rows if r["id"] != sid])
        _state.pop(sid, None)


# ── asking a server what it serves ──────────────────────────────────────────

def auth_headers(key) -> dict:
    return {"Authorization": "Bearer " + key} if key else {}


def _sig(r: dict) -> tuple:
    return (r.get("url"), r.get("api_key") or "", r.get("name"))


def _props_fields(props: dict) -> dict:
    tc = props.get("chat_template_caps") or {}
    return {"kind": "llama.cpp", "modalities": props.get("modalities") or {},
            "effort_levels": tc.get("reasoning_effort_levels") or [],
            "effort_rejected": tc.get("reasoning_effort_rejected") or [],
            "max_model_len": (props.get("default_generation_settings") or {}).get("n_ctx")}


def probe(row: dict, timeout: float = 4.0) -> list:
    """The models a server lists, as routing instances. Raises RemoteError
    with a reason a person can act on."""
    base, key = row["url"], row.get("api_key") or ""
    headers = auth_headers(key)
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 3.0)),
                          headers=headers, follow_redirects=False) as c:
            try:
                r = c.get(base + "/v1/models")
            except httpx.TimeoutException:
                raise RemoteError("did not answer in time")
            except httpx.HTTPError as e:
                raise RemoteError(f"could not connect ({type(e).__name__})")
            if r.status_code in (401, 403):
                raise RemoteError("refused the API key" if key else "wants an API key")
            if r.status_code != 200:
                raise RemoteError(f"/v1/models answered {r.status_code}: is this the address of an "
                                  "OpenAI-compatible server?")
            try:
                body = r.json()
                listed = body.get("data") if isinstance(body, dict) else body
                ids = [m for m in listed if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]
            except (ValueError, TypeError, AttributeError):
                raise RemoteError("/v1/models did not answer with a model list")
            ids = ids[:MAX_MODELS]
            # llama-server (and another NeuralDeck) also answer /props, which
            # says what each model can take and how large its window is
            props = {}
            try:
                p = c.get(base + "/props", timeout=2.0)
                root = p.json() if p.status_code == 200 else None
            except (httpx.HTTPError, ValueError):
                root = None
            if isinstance(root, dict):
                if len(ids) == 1:
                    props[ids[0]["id"]] = _props_fields(root)
                else:
                    for m in ids[:PROPS_MODELS]:
                        try:
                            p = c.get(base + "/props", params={"model": m["id"]}, timeout=2.0)
                            one = p.json() if p.status_code == 200 else None
                        except (httpx.HTTPError, ValueError):
                            one = None
                        if isinstance(one, dict):
                            props[m["id"]] = _props_fields(one)
    except RemoteError:
        raise
    except Exception as e:                      # a server answering nonsense
        raise RemoteError(f"could not be read ({type(e).__name__})")
    out = []
    for m in ids:
        mid = m["id"]
        meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
        inst = {"port": None, "base": base, "alias": mid, "kind": "openai",
                "modalities": None, "effort_levels": [], "effort_rejected": [],
                "max_model_len": m.get("max_model_len") or meta.get("n_ctx")
                                 or m.get("context_length") or m.get("context_window"),
                "remote": row.get("name") or base, "remote_id": row["id"], "_key": key,
                "embeddings": bool(re.search(r"embed|rerank", mid, re.I)), "reasoning_off": False}
        got = props.get(mid)
        if got:
            inst.update({k: v for k, v in got.items() if v is not None or k != "max_model_len"})
        out.append(inst)
    return out


def _check(row: dict) -> dict:
    try:
        st = {"ok": True, "error": None, "instances": probe(row)}
    except RemoteError as e:
        st = {"ok": False, "error": str(e), "instances": []}
    st.update(ts=time.monotonic(), ts_wall=int(time.time()), sig=_sig(row))
    _state[row["id"]] = st
    return st


def _due(row: dict, now: float) -> bool:
    st = _state.get(row["id"])
    if not st or st.get("sig") != _sig(row):
        return True
    return now - st["ts"] > (OK_TTL if st["ok"] else FAIL_TTL)


def _refresh(rows: list) -> None:
    with _probe_gate:
        now = time.monotonic()
        due = [r for r in rows if _due(r, now)]
        if due:
            with ThreadPoolExecutor(max_workers=min(8, len(due))) as ex:
                list(ex.map(_check, due))


def instances(wait: bool = True) -> list:
    """Routing instances of every enabled server (each carries its server's
    key as "_key": never hand these to a client).

    With wait, servers whose last answer has aged are asked first, which
    can take a few seconds: call it off the event loop. Without, the last
    known list comes back at once and a stale one is refreshed in the
    background for the next caller, so a server that is switched off slows
    a request for a model on this machine once at most.
    """
    rows = [r for r in load() if r.get("enabled", True)]
    if not rows:
        return []
    # a server never asked yet is asked now, so the first model list after
    # a start (or after adding one) is already complete
    if wait or any(_state.get(r["id"], {}).get("sig") != _sig(r) for r in rows):
        _refresh(rows)
    elif any(_due(r, time.monotonic()) for r in rows) and not _bg["running"]:
        _bg["running"] = True

        def work():
            try:
                _refresh(rows)
            finally:
                _bg["running"] = False
        threading.Thread(target=work, name="remote-servers", daemon=True).start()
    out = []
    for r in rows:
        st = _state.get(r["id"]) or {}
        if st.get("sig") == _sig(r):
            out += st.get("instances") or []
    return out


def cached() -> list:
    """What the dashboard shows of the remote models: no keys, no waiting."""
    return [{"alias": i["alias"], "remote": i["remote"], "remote_id": i["remote_id"],
             "kind": i["kind"], "port": None, "pid": None,
             "ctx_total": i.get("max_model_len"), "embeddings": i.get("embeddings"),
             "host": urlsplit(i["base"]).netloc}
            for i in instances(wait=False)]


def servers() -> list:
    """The enabled servers and whether each answers, for the dashboard's
    Servers panel: no keys, no waiting."""
    insts = instances(wait=False)
    out = []
    for r in load():
        if not r.get("enabled", True):
            continue
        st = _state.get(r["id"]) or {}
        known = st.get("sig") == _sig(r)
        parts = urlsplit(r["url"])
        out.append({"id": r["id"], "name": r.get("name"), "host": parts.hostname,
                    "port": parts.port or (443 if parts.scheme == "https" else 80),
                    "up": bool(known and st.get("ok")),
                    "error": st.get("error") if known else None,
                    "models": [{"alias": i["alias"], "ctx": i.get("max_model_len"),
                                "kind": i["kind"]}
                               for i in insts if i["remote_id"] == r["id"]]})
    return out


def check(sid: str) -> dict:
    """Ask one server now, whatever its last answer; the public row."""
    row = next((r for r in load() if r["id"] == sid), None)
    if row is None:
        raise RemoteError("no such server", 404)
    _check(row)
    with _lock:
        return _public(row)


def test(url, api_key="") -> dict:
    """Try an address that is not saved yet."""
    row = {"id": "test", "url": base_url(url), "api_key": _key(api_key), "name": "test"}
    try:
        found = probe(row)
    except RemoteError as e:
        return {"ok": False, "error": str(e), "url": row["url"], "models": []}
    return {"ok": True, "error": None, "url": row["url"], "models": [i["alias"] for i in found]}
