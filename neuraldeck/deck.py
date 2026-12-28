#!/usr/bin/env python3
"""NeuralDeck — the dashboard server.

Serves the single-page deck (Dashboard, Prompt Lab, Benchmarks) and the JSON
API behind it:

  GET  /                        the deck
  GET  /api/config              ports, backends and defaults for the UI
  GET  /api/state               latest snapshot + metric history
  GET  /api/stream              SSE: one snapshot per second
  GET  /api/models              discovered models
  POST /api/models/delete       remove a model's files
  DELETE /api/models/prefs      forget a model's saved launch settings
  GET  /api/logs/{service}      tail of a log
  POST /api/service/{name}/start|stop
  POST /api/llama/launch        start a model
  POST /api/llama/{port}/stop   stop one instance
  GET  /api/launch/status       progress of an in-flight launch
  POST /api/chat                same-origin relay to the proxy (Prompt Lab)
  GET  /api/tools               the deck's built-in chat tools (and the master switch)
  POST /api/tools/run           run one: {"name", "args"}
  GET  /api/generated/{file}    an image or clip a tool made for this account
  GET  /api/me/settings         the account's own Lumen settings and About-me details; PUT saves
  GET  /api/chats               the signed-in account's saved chats
  PUT  /api/chats/{id}          save one; DELETE removes one, DELETE /api/chats all
  GET  /api/bench               benchmark history
  GET  /api/hf/*                Hugging Face browse + download

There is no authentication: run it on a network you trust, the same as
every other service in this stack.
"""

import asyncio
import hmac
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import quote, unquote, urlsplit

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import (FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response,
                               StreamingResponse)
from starlette.background import BackgroundTask

from . import __version__
from . import (abliterate, bench, claudecode, cloud, chats, config, connections, fans, gguf, hfupdates, integrations, mcphost, launcher, llama_log, modelprefs, models, musicref, procs, profiles, remotes, routing, scheduler,
               tools, services, settings, sysinfo, tokens, usage, users)

STATIC_DIR = Path(__file__).resolve().parent / "static"

HISTORY_KEYS = ("ts", "cpu", "gpu", "vram", "ram", "gpu_temp", "gpu_power",
                "prefill", "decode", "kv1", "kv2", "kv3", "kv4")
history: dict = {k: deque(maxlen=config.HISTORY_LEN) for k in HISTORY_KEYS}
latest_snapshot: dict = {}
_prev = {"io": None, "net": None, "t": None}
_launcher = launcher.Launcher()
CPU_NAME = sysinfo.cpu_name()        # static: read once, not every sample
# The port this process listens on — config.DECK_PORT can change under it
# when the settings page saves, and a restart must say where it was.
_serving = {"port": config.DECK_PORT}


# ---------------------------------------------------------------------------
# Log-derived stats for the multimodal stack
# ---------------------------------------------------------------------------

def whisper_stats() -> dict:
    """Per-request lines from whisper-server's log, current run only."""
    stats = {"model": None, "reqs": 0, "audio_sec": 0.0,
             "last_file": None, "last_sec": None}
    text = procs.tail_text(config.WHISPER_LOG)
    if not text:
        return stats
    found = re.findall(r"loading model from '([^']+)'", text)
    if found:
        stats["model"] = os.path.basename(found[-1]).replace("ggml-", "").replace(".bin", "")
    # The log appends across restarts; count only after the last startup.
    idx = text.rfind("whisper server listening")
    seg = text[idx:] if idx >= 0 else text
    for m in re.finditer(r"processing '([^']+)' \((\d+) samples, ([\d.]+) sec\)", seg):
        stats["reqs"] += 1
        stats["audio_sec"] += float(m.group(3))
        stats["last_file"], stats["last_sec"] = m.group(1), float(m.group(3))
    return stats


def proxy_stats() -> dict:
    """Access lines from the proxy's log, current run only."""
    stats = {"reqs": 0, "errors": 0, "health": 0, "last": None, "port": None}
    text = procs.tail_text(config.PROXY_LOG)
    if not text:
        return stats
    idx = text.rfind("Multimodal Orchestrator")
    seg = text[idx:] if idx >= 0 else text
    m_port = re.search(r"Uvicorn running on https?://[^:]+:(\d+)", seg)
    if m_port:
        stats["port"] = m_port.group(1)
    for m in re.finditer(r'"(GET|POST|PUT|DELETE|PATCH) (/[^ ]*) HTTP/[\d.]+" (\d+)', seg):
        method, path, code = m.groups()
        if path.startswith("/health"):
            stats["health"] += 1
            continue
        stats["reqs"] += 1
        if not code.startswith("2"):
            stats["errors"] += 1
        stats["last"] = f"{method} {path.split('?')[0][:18]} {code}"
    return stats


# ---------------------------------------------------------------------------
# Snapshot
# ---------------------------------------------------------------------------

def collect_snapshot() -> dict:
    """One full metrics sample. Runs in a thread — everything here is sync."""
    now = time.time()
    g = sysinfo.gpu()
    gtt_used, gtt_total = sysinfo.gtt()
    mem, swap = psutil.virtual_memory(), psutil.swap_memory()
    cores = psutil.cpu_percent(interval=None, percpu=True)
    cpu_util = sum(cores) / len(cores) if cores else 0.0
    try:
        freq = psutil.cpu_freq()          # unimplemented on some platforms
    except Exception:
        freq = None
    cpu_temp, cpu_volts = sysinfo.cpu_metrics()
    npu_util, npu_pwr = sysinfo.npu_metrics()

    try:
        io, net = psutil.disk_io_counters(), psutil.net_io_counters()
    except Exception:                      # no counters in some containers
        io = net = None
    dt = max(0.1, now - _prev["t"]) if _prev["t"] else 1.0
    rd = wr = up = dn = 0.0
    if _prev["io"] and io:
        rd = (io.read_bytes - _prev["io"].read_bytes) / dt / 1024**2
        wr = (io.write_bytes - _prev["io"].write_bytes) / dt / 1024**2
    if _prev["net"] and net:
        up = (net.bytes_sent - _prev["net"].bytes_sent) / dt / 1024**2
        dn = (net.bytes_recv - _prev["net"].bytes_recv) / dt / 1024**2
    _prev.update(io=io, net=net, t=now)

    ncpu = len(cores) or 1
    procs_seen, total_threads = [], 0
    for p in psutil.process_iter(["name", "cpu_percent", "memory_percent",
                                  "num_threads"]):
        try:
            total_threads += p.info["num_threads"] or 0
            procs_seen.append(p.info)
        except Exception:
            pass
    top = sorted(procs_seen, key=lambda p: p["cpu_percent"] or 0, reverse=True)[:6]
    top = [{"name": (p["name"] or "?")[:20],
            "cpu": round((p["cpu_percent"] or 0) / ncpu, 1),
            "mem": round(p["memory_percent"] or 0, 1)} for p in top]

    llama = None
    # the headline numbers are parsed from llama.cpp timing lines; a vLLM
    # log has none (its instances report rates from /metrics instead)
    log = procs.newest_llama_log(skip_vllm=True)
    if log:
        try:
            llama = llama_log.quick_stats(log)
        except Exception:
            llama = None

    procs.reap_children()                 # exited servers we started
    instances = procs.llama_instances()
    svcs = services.snapshot()
    primary = instances[0] if instances else {}
    svcs["llama"] = {**primary, "up": bool(instances),
                     "port": primary.get("port") or config.LLAMA_PORTS[0],
                     "label": "llama-server", "can_start": False}

    vram_used = g.get("vram_used_bytes")
    vram_total = g.get("vram_total_bytes")
    total_gb = (round(vram_total / 1024**3, 1) if vram_total
                else (config.VRAM_TOTAL_GB_FALLBACK or None))

    return {
        "ts": round(now, 1),
        "cpu": {"util": round(cpu_util, 1),
                "cores": [round(c, 1) for c in cores],
                "freq": round(freq.current, 0) if freq else None,
                "temp": cpu_temp, "volts": cpu_volts, "name": CPU_NAME},
        "gpu": {"util": g.get("utilization"), "temp": g.get("temperature"),
                "power": g.get("power"), "fan": g.get("fan_rpm"),
                "fan_pct": g.get("fan_pct"),
                "vram_used_gb": round(vram_used / 1024**3, 2) if vram_used else None,
                "vram_total_gb": total_gb,
                "name": g.get("name"), "sclk": g.get("sclk"),
                "mclk": g.get("mclk"), "fclk": g.get("fclk"),
                "gtt_used_gb": gtt_used, "gtt_total_gb": gtt_total,
                "unified_memory": bool(g.get("unified_memory")),
                "peak_bw_gbs": config.PEAK_BW_GBS,
                "sources": g.get("sources") or []},
        "npu": {"util": npu_util, "power": npu_pwr},
        "mem": {"used_gb": round(mem.used / 1024**3, 1),
                "total_gb": round(mem.total / 1024**3, 1),
                "pct": mem.percent, "swap_pct": swap.percent},
        "disk": {"mounts": sysinfo.disk_mounts(),
                 "read_mbs": round(rd, 2), "write_mbs": round(wr, 2)},
        "net": {"up_mbs": round(up, 2), "down_mbs": round(dn, 2)},
        "system": {"uptime_s": int(now - psutil.boot_time()),
                   "threads": total_threads, "top": top},
        "llama": llama,
        "llama_instances": instances,
        # models on other machines the proxy routes to (Settings → Remote Servers)
        "remote_instances": remotes.cached(),
        "remote_servers": remotes.servers(),
        "whisper_stats": whisper_stats(),
        "proxy_stats": proxy_stats(),
        "services": svcs,
        "launch": {"running": _launcher.running},
    }


async def sampler():
    global latest_snapshot
    psutil.cpu_percent(interval=None, percpu=True)  # prime the deltas
    while True:
        try:
            snap = await asyncio.to_thread(collect_snapshot)
            latest_snapshot = snap
            history["ts"].append(snap["ts"])
            history["cpu"].append(snap["cpu"]["util"])
            history["gpu"].append(snap["gpu"]["util"] or 0)
            history["vram"].append(snap["gpu"]["vram_used_gb"] or 0)
            history["ram"].append(snap["mem"]["pct"])
            history["gpu_temp"].append(snap["gpu"]["temp"] or 0)
            history["gpu_power"].append(snap["gpu"]["power"] or 0)
            ll = snap.get("llama") or {}
            history["prefill"].append(round(ll.get("prefill_tps_weighted") or 0, 1))
            history["decode"].append(round(ll.get("decode_tps_weighted") or 0, 1))
            by_port = {i["port"]: i for i in snap.get("llama_instances", [])}
            for n, kp in enumerate(config.KV_CHART_PORTS, start=1):
                # None, not 0: an idle port or an unreadable log is "unknown",
                # and the chart breaks the line rather than drawing a fake 0%
                history[f"kv{n}"].append((by_port.get(kp) or {}).get("kv_pct"))
            await asyncio.to_thread(bench.collect_traffic,
                                    snap.get("llama_instances", []))
        except Exception as e:
            print(f"sampler error: {e}", flush=True)
        await asyncio.sleep(config.SAMPLE_INTERVAL)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(sampler())
    # what the chat's deck-side tools and the task runner reach into
    tools.CONTEXT.update({
        "loop": asyncio.get_running_loop(), "snapshot": lambda: latest_snapshot,
        "instances": procs.llama_instances, "stop_pid": procs.stop_pid, "models": models.discover,
        "launch": _launcher.start, "bench_add": bench.add_client_run,
        "proxy_headers": _proxy_headers, "scheduler": scheduler,
        "current_model": lambda: next((i.get("alias") for i in procs.llama_instances() + remotes.cached()
                                       if i.get("alias") and not i.get("embeddings")), None),
    })
    runner = asyncio.create_task(scheduler.loop())
    updates = asyncio.create_task(_updates_loop())
    print(f"NeuralDeck on http://{config.DECK_HOST}:{config.DECK_PORT}", flush=True)
    _bootstrap_admin()
    note = await asyncio.to_thread(fans.restore)     # the fan driver forgets its setup on reboot
    await asyncio.to_thread(abliterate.recover)      # a job that was running is not any more
    if note:
        print(note, flush=True)
    yield
    task.cancel()
    runner.cancel()
    updates.cancel()
    await asyncio.to_thread(mcphost.shutdown)       # close the browsers the deck started


app = FastAPI(title="NeuralDeck", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Sign-in. Every request but the sign-in page and its API needs a session
# cookie; an admin can do everything, a user can read and chat.
# ---------------------------------------------------------------------------

SESSION_COOKIE = "nd_session"
_PUBLIC_PATHS = {"/login", "/api/login", "/api/login/hint", "/api/logout", "/favicon.ico", "/sw.js",
                 # Google's return may land on another host name than the one signed in on;
                 # the one-time state names the account instead
                 "/api/google/callback"}
# what a signed-in account whose password must still be changed may reach
_MUST_CHANGE_OK = {"/api/me", "/api/me/password", "/api/logout", "/login", "/api/login/hint"}
# Which view each API call belongs to; a user needs that view. Calls not
# listed (telemetry, config, who-am-i) are open to anyone signed in, and
# accounts and proxy tokens are admin-only whatever the access list.
_VIEW_OF_PATH = [
    (re.compile(r"^/api/(models|llama/|launch/status|service/|logs/|hf/)"), "dash"),
    (re.compile(r"^/api/(px/|mcp|chats|tools|generated|images/)"), "chat"),
    (re.compile(r"^/api/chat$"), ("chat", "prompt")),
    (re.compile(r"^/api/bench"), ("bench", "prompt")),
    (re.compile(r"^/api/(settings|browse|restart)"), "settings"),
    (re.compile(r"^/api/music/"), "music"),
    (re.compile(r"^/api/abliterate"), "abl"),
]
_ADMIN_RE = re.compile(r"^/api/(users|tokens|remotes|fans|routing|usage)")
_VIEW_NAMES = {"dash": "Dashboard", "chat": "Lumen", "prompt": "Prompt Lab",
               "bench": "Benchmarks", "settings": "Settings", "music": "Music"}


def _bootstrap_admin():
    try:
        pw = users.ensure_admin()
    except OSError as e:
        print(f"WARNING: could not create the admin account: {e}", file=sys.stderr, flush=True)
        return
    if pw:
        print(f"""
=========================================================
  First run: dashboard account created
    user:      admin
    password:  {pw}
  (also in {users.INITIAL}; you will choose a new one
   at first sign-in)
=========================================================""", flush=True)


def _user(request: Request):
    """The signed-in account, or the implicit admin when sign-in is off."""
    return getattr(request.state, "user", None) or {
        "name": "", "role": "admin", "access": list(users.VIEWS), "must_change": False}


def _api_error(status: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail})


@app.middleware("http")
async def require_login(request: Request, call_next):
    request.state.user = None
    path = request.url.path
    if path.startswith("/api/internal/"):
        # the proxy's own calls: its key, never a browser session, and held
        # to it even when sign-in is off
        a = request.headers.get("authorization", "")
        if a[:7].lower() != "bearer " or not hmac.compare_digest(
                a[7:].strip(), await asyncio.to_thread(tokens.internal_key)):
            return _api_error(401, "the proxy's internal key is required")
        return await call_next(request)
    if not config.DECK_AUTH or path in _PUBLIC_PATHS or path.startswith("/static/"):
        return await call_next(request)
    if not _deck_path(path):
        # relayed to the proxy, which checks its own tokens
        return await call_next(request)
    if users.count() == 0:
        _bootstrap_admin()
    me = await asyncio.to_thread(users.session_user, request.cookies.get(SESSION_COOKIE))
    if me is None:
        if path.startswith("/api/"):
            return _api_error(401, "sign in required")
        if request.method in ("GET", "HEAD"):
            nxt = request.url.path + (("?" + request.url.query) if request.url.query else "")
            return RedirectResponse(f"/login?next={nxt}" if nxt != "/" else "/login", status_code=303)
        return _api_error(401, "sign in required")
    request.state.user = me
    users.touch(me["name"])
    if me.get("must_change") and path not in _MUST_CHANGE_OK:
        if path.startswith("/api/"):
            return _api_error(403, "change your password first")
        return RedirectResponse("/login", status_code=303)
    if me.get("role") != "admin":
        if _ADMIN_RE.match(path):
            return _api_error(403, "admin only")
        for rx, views in _VIEW_OF_PATH:
            if rx.match(path):
                views = (views,) if isinstance(views, str) else views
                if not any(v in me.get("access", []) for v in views):
                    return _api_error(403, f"no access to {_VIEW_NAMES[views[0]]}")
                break
    return await call_next(request)


@app.get("/login")
async def login_page():
    if not config.DECK_AUTH:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html", media_type="text/html")


@app.get("/api/login/hint")
async def login_hint(request: Request):
    if not config.DECK_AUTH:
        return {"auth": False}
    me = await asyncio.to_thread(users.session_user, request.cookies.get(SESSION_COOKIE))
    return {"auth": True, "signed_in": bool(me and not me.get("must_change")),
            "initial_password_file": users.initial_password_file()}


def _set_cookie(resp: Response, sid: str) -> None:
    resp.set_cookie(SESSION_COOKIE, sid, max_age=users.SESSION_TTL, httponly=True,
                    samesite="lax", path="/")


def _app_token(me: dict, rotate: bool = False) -> dict:
    """What an app signing in gets for the proxy: ``proxy_token``, the
    account's own token (made on first sign-in), or None when the proxy is
    open (no tokens yet: making one would lock out every other client) or
    the account has no Lumen access."""
    if not tokens.required():
        return {"proxy_token": None, "proxy_open": True}
    if "chat" not in me.get("access", []) or me.get("must_change"):
        return {"proxy_token": None, "proxy_open": False}
    try:
        row, secret = tokens.for_user(me.get("name") or "", rotate)
    except OSError as e:
        raise HTTPException(500, f"could not write {tokens.FILE}: {e}")
    return {"proxy_token": secret, "proxy_token_id": row["id"], "proxy_open": False}


def _app_extras(me: dict) -> dict:
    """Everything an app signing in is handed: the proxy token and the
    account's Hugging Face token (``hf_token``, or None)."""
    hf = users.hf_token(me.get("name") or "")
    return {**_app_token(me), "hf_token": hf["token"] if hf else None}


@app.post("/api/login")
async def login(request: Request, body: dict):
    """Sign in. An app adds ``"token": true`` to be handed the account's
    proxy token and Hugging Face token as well (see ``_app_extras``)."""
    if not config.DECK_AUTH:
        me = {"name": "", "role": "admin", "access": list(users.VIEWS), "must_change": False}
        extra = await asyncio.to_thread(_app_extras, me) if body.get("token") else {}
        return {**me, "auth": False, **extra}
    try:
        me = await asyncio.to_thread(users.authenticate, body.get("name"), body.get("password"),
                                     request.client.host if request.client else "")
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    if me is None:
        await asyncio.sleep(0.5)   # a small brake on guessing
        raise HTTPException(401, "wrong user name or password")
    sid = await asyncio.to_thread(users.new_session, me["name"])
    extra = await asyncio.to_thread(_app_extras, me) if body.get("token") else {}
    resp = JSONResponse({**me, "auth": True, **extra})
    _set_cookie(resp, sid)
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    await asyncio.to_thread(users.drop_session, request.cookies.get(SESSION_COOKIE))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp


@app.get("/api/me")
async def me(request: Request):
    return {**_user(request), "auth": bool(config.DECK_AUTH)}


@app.get("/api/me/settings")
async def me_settings(request: Request):
    """The account's own Lumen settings and About-me details. An account
    that has saved none gets the defaults for a new user, never another
    account's."""
    acct = _user(request).get("name") or ""
    try:
        saved = await asyncio.to_thread(profiles.get, acct)
        return JSONResponse({"saved": saved is not None,
                             "settings": saved if saved is not None else profiles.defaults(acct)},
                            headers={"Cache-Control": "no-store"})
    except profiles.ProfileError as e:
        raise HTTPException(e.status, str(e))


@app.put("/api/me/settings")
async def me_settings_put(request: Request):
    try:
        if int(request.headers.get("content-length") or 0) > profiles.MAX_BYTES:
            raise HTTPException(413, f"settings are over {profiles.MAX_BYTES // 1024} KB")
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "the body is not JSON")
    try:
        await asyncio.to_thread(profiles.put, _user(request).get("name") or "", body)
    except profiles.ProfileError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not save the settings: {e}")
    return {"ok": True}


@app.get("/api/me/memory")
async def me_memory(request: Request):
    """What Lumen has saved about this account (the remember tool), newest
    first, and the same as a block a client adds to the system message."""
    acct = _user(request).get("name") or ""
    items = await asyncio.to_thread(integrations.memory_items, acct)
    items.sort(key=lambda m: m.get("updated") or 0, reverse=True)
    return JSONResponse({"items": items, "prompt": integrations.memory_prompt(acct)},
                        headers={"Cache-Control": "no-store"})


@app.delete("/api/me/memory")
async def me_memory_clear(request: Request):
    n = await asyncio.to_thread(integrations.memory_delete, _user(request).get("name") or "")
    return {"ok": True, "deleted": n}


@app.delete("/api/me/memory/{mid}")
async def me_memory_delete(mid: str, request: Request):
    n = await asyncio.to_thread(integrations.memory_delete, _user(request).get("name") or "", mid)
    if not n:
        raise HTTPException(404, "no such memory")
    return {"ok": True, "deleted": n}


async def _connection_owner(kind: str, tok: str):
    """Who a token belongs to, asked of the service itself; raises when it is refused."""
    try:
        if kind == "github":
            r = await _px_client.get("https://api.github.com/user", timeout=10.0, headers={
                "Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "User-Agent": tools.UA})
            if r.status_code == 401:
                raise HTTPException(400, "GitHub refused that token")
            return r.json().get("login") if r.status_code == 200 else None
        base = integrations.paperless_base()
        if not base:
            raise HTTPException(400, "Paperless-ngx is not set up on this deck yet (Settings → Tool Integrations)")
        r = await _px_client.get(base + "/api/documents/", params={"page_size": 1}, timeout=10.0,
                                 headers={"Authorization": "Token " + tok, "Accept": "application/json"})
        if r.status_code in (401, 403):
            raise HTTPException(400, "Paperless refused that token")
        if r.status_code != 200:
            raise HTTPException(502, f"Paperless answered {r.status_code}")
        return f"{r.json().get('count', 0)} documents"
    except httpx.HTTPError as e:
        raise HTTPException(502, f"could not reach {kind}: {e.__class__.__name__}")


def _connections_view(request: Request) -> dict:
    out = connections.public(_user(request).get("name") or "")
    out.update(mcphost.status(_user(request)))
    # where the notes vault is: a path on the deck, which only its owner needs to know
    me = _user(request)
    out["notes"] = {"path": str(integrations.vault(me, create=False)) if me.get("role") == "admin" else None}
    out["paperless"]["available"] = bool(integrations.paperless_base())
    out["paperless"]["shared"] = bool((config.PAPERLESS_TOKEN or "").strip())
    return out


@app.get("/api/me/connections")
async def me_connections(request: Request):
    """This account's own keys for outside services: whether each is set, never the key."""
    return await asyncio.to_thread(_connections_view, request)


@app.put("/api/me/connections/{kind}")
async def me_connection_put(kind: str, body: dict, request: Request):
    tok = str(body.get("token") or "").strip()
    try:
        if kind not in connections.KINDS or not connections.KINDS[kind].match(tok):
            connections.save("", kind, tok or "x")      # raises with the right message
        who = await _connection_owner(kind, tok)
        await asyncio.to_thread(connections.save, _user(request).get("name") or "", kind, tok, who)
    except connections.ConnectionError_ as e:
        raise HTTPException(e.status, str(e))
    return await asyncio.to_thread(_connections_view, request)


@app.post("/api/me/browser/reset")
async def me_browser_reset(request: Request):
    """Close this account's Playwright browser and wipe its profile (every sign-in in it)."""
    await asyncio.to_thread(mcphost.browser_reset, _user(request))
    return await asyncio.to_thread(_connections_view, request)


@app.delete("/api/me/connections/{kind}")
async def me_connection_delete(kind: str, request: Request):
    try:
        await asyncio.to_thread(connections.save, _user(request).get("name") or "", kind, None)
    except connections.ConnectionError_ as e:
        raise HTTPException(e.status, str(e))
    return await asyncio.to_thread(_connections_view, request)


@app.post("/api/me/token")
async def me_token(request: Request, body: dict = None):
    """The signed-in account's proxy token, for an app that is already
    signed in; ``{"rotate": true}`` gives it a new secret."""
    return await asyncio.to_thread(_app_token, _user(request), bool((body or {}).get("rotate")))


@app.delete("/api/me/token")
async def me_token_revoke(request: Request):
    """Signing an app out: revoke the account's proxy token."""
    name = _user(request).get("name") or ""
    try:
        n = await asyncio.to_thread(tokens.revoke_user, name)
    except OSError as e:
        raise HTTPException(500, f"could not write {tokens.FILE}: {e}")
    return {"revoked": n}


def _hf_public(row) -> dict:
    """What the account sees of its Hugging Face token. The whole token is
    included: it is the account's own, and its apps need it to download."""
    if not row:
        return {"hf_token": None, "set": False}
    t = row["token"]
    return {"hf_token": t, "set": True, "hint": f"{t[:5]}…{t[-4:]}",
            "hf_user": row.get("hf_user"), "saved": row.get("saved")}


def _hf_whoami(token: str):
    """Ask Hugging Face whose token it is: the user name, False when it is
    refused, or None when Hugging Face cannot be reached."""
    try:
        r = httpx.get("https://huggingface.co/api/whoami-v2", timeout=10,
                      headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        return None
    if r.status_code in (401, 403):
        return False
    try:
        return r.json().get("name") if r.status_code == 200 else None
    except ValueError:
        return None


@app.get("/api/me/providers")
async def me_providers(request: Request):
    """The account's cloud provider keys (which are saved and whether each
    works; never a key) and its Claude Code sign-in."""
    name = _user(request).get("name") or ""
    await asyncio.to_thread(cloud.instances, name)      # so each key's state is known (kept a while)
    return {"providers": await asyncio.to_thread(cloud.public, name),
            "claude_code": await asyncio.to_thread(claudecode.status, name,
                                                   request.query_params.get("fresh") == "1")}


@app.put("/api/me/providers/{provider}")
async def me_provider_set(provider: str, request: Request, body: dict):
    """Save the account's API key for a provider ({"key": "..."}), checked
    with the provider first."""
    name = _user(request).get("name") or ""
    try:
        if provider not in cloud.PROVIDERS:
            raise cloud.CloudError(404, "the providers are " + ", ".join(cloud.PROVIDERS))
        key = cloud.clean_key(body.get("key"))
        st = await asyncio.to_thread(cloud.check, provider, key)
        if not st["ok"]:
            raise cloud.CloudError(400, st["error"])
        await asyncio.to_thread(cloud.set_key, name, provider, key)
    except cloud.CloudError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {cloud.FILE}: {e}")
    return {"providers": await asyncio.to_thread(cloud.public, name)}


@app.delete("/api/me/providers/{provider}")
async def me_provider_drop(provider: str, request: Request):
    name = _user(request).get("name") or ""
    try:
        await asyncio.to_thread(cloud.set_key, name, provider, None)
    except cloud.CloudError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {cloud.FILE}: {e}")
    return {"providers": await asyncio.to_thread(cloud.public, name)}


@app.get("/api/me/hf-token")
async def me_hf_token(request: Request):
    """The signed-in account's Hugging Face token, for its apps."""
    return _hf_public(await asyncio.to_thread(users.hf_token, _user(request).get("name") or ""))


@app.put("/api/me/hf-token")
async def me_hf_token_set(request: Request, body: dict):
    """Save the account's Hugging Face token ({"hf_token": "hf_..."}),
    checked with Hugging Face first when it can be reached."""
    token = (body.get("hf_token") or "").strip()
    if not users.HF_RE.match(token):
        raise HTTPException(400, "a Hugging Face token starts with hf_ "
                                 "(make one at huggingface.co/settings/tokens)")
    who = await asyncio.to_thread(_hf_whoami, token)
    if who is False:
        raise HTTPException(400, "Hugging Face refused that token")
    name = _user(request).get("name") or ""
    try:
        await asyncio.to_thread(users.set_hf_token, name, token, who)
    except OSError as e:
        raise HTTPException(500, f"could not write {users.HF_FILE}: {e}")
    return {**_hf_public(await asyncio.to_thread(users.hf_token, name)), "checked": who is not None}


@app.delete("/api/me/hf-token")
async def me_hf_token_drop(request: Request):
    try:
        await asyncio.to_thread(users.set_hf_token, _user(request).get("name") or "", None)
    except OSError as e:
        raise HTTPException(500, f"could not write {users.HF_FILE}: {e}")
    return _hf_public(None)


@app.get("/api/me/mail")
async def me_mail(request: Request):
    """The account's connected mailbox, without its password."""
    from . import mail
    return mail.public(await asyncio.to_thread(mail.get, _user(request).get("name") or ""))


@app.put("/api/me/mail")
async def me_mail_set(request: Request, body: dict):
    """Connect the account's mailbox: {"address", "password", and optionally
    "imap_host", "imap_port", "smtp_host", "smtp_port"}. It is signed in to
    before it is saved; a blank password keeps the saved one."""
    from . import mail
    name = _user(request).get("name") or ""
    old = await asyncio.to_thread(mail.get, name)
    try:
        row = mail.normalize(body, old if old and old.get("address") == (body.get("address") or "").strip() else None)
        n = await asyncio.to_thread(mail.check, row)
        await asyncio.to_thread(mail.save, name, row)
    except mail.MailError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {mail.FILE}: {e}")
    return {**mail.public(await asyncio.to_thread(mail.get, name)), "inbox": n}


@app.delete("/api/me/mail")
async def me_mail_drop(request: Request):
    from . import mail
    await asyncio.to_thread(mail.save, _user(request).get("name") or "", None)
    return mail.public(None)


@app.get("/api/me/google")
async def me_google(request: Request):
    """The account's connected Google, without its tokens."""
    from . import google
    return google.public(await asyncio.to_thread(google.get, _user(request).get("name") or ""))


@app.get("/api/google/connect")
async def google_connect(request: Request, back: str = "/"):
    """Send the browser to Google to connect the signed-in account; it comes
    back to ``back`` (a page on this deck) afterwards."""
    from . import google
    parts = urlsplit(back)
    if parts.scheme not in ("", "http", "https") or (parts.netloc and parts.netloc != request.url.netloc):
        back = "/"
    try:
        url = google.auth_url(_user(request).get("name") or "", back)
    except google.GoogleError as e:
        raise HTTPException(400, str(e))
    return RedirectResponse(url, status_code=303)


@app.get("/api/google/callback")
async def google_callback(state: str = "", code: str = "", error: str = ""):
    from . import google
    def page(msg, back="/"):
        import html as _h
        return HTMLResponse(f"<!doctype html><meta name=viewport content='width=device-width'><title>Google</title>"
                            f"<body style='font:16px system-ui;margin:3em auto;max-width:34em;padding:0 1em'>"
                            f"<p>{_h.escape(msg)}</p><p><a href='{_h.escape(back)}'>Back to the deck</a></p>",
                            status_code=400)
    if error:
        return page(f"Google did not connect: {error}.")
    try:
        _, back = await asyncio.to_thread(google.finish, state, code)
    except (google.GoogleError, httpx.HTTPError) as e:
        return page(str(e))
    sep = "&" if "?" in back.split("#")[0] else "?"
    base, _, frag = back.partition("#")
    return RedirectResponse(base + sep + "google=connected" + ("#" + frag if frag else ""), status_code=303)


@app.delete("/api/me/google")
async def me_google_drop(request: Request):
    from . import google
    await asyncio.to_thread(google.disconnect, _user(request).get("name") or "")
    return google.public(None)


@app.get("/api/mail/preset")
async def mail_preset(address: str = ""):
    """The servers the deck knows for an address's provider, for the form."""
    from . import mail
    p = mail.preset(address)
    return {"known": bool(p), **(dict(zip(("imap_host", "imap_port", "smtp_host", "smtp_port"), p)) if p else {})}


@app.post("/api/me/password")
async def me_password(request: Request, body: dict):
    me = _user(request)
    if not me.get("name"):
        raise HTTPException(400, "sign-in is off; there is no account to change")
    try:
        out = await asyncio.to_thread(users.set_password, me["name"], body.get("new"),
                                      False, body.get("current") or "")
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    return out


@app.get("/api/users")
async def users_list():
    return {"users": users.list_users(), "file": str(users.FILE)}


@app.post("/api/users")
async def users_create(body: dict):
    try:
        row = await asyncio.to_thread(users.create, body.get("name"), body.get("password"),
                                      body.get("role") or "user", bool(body.get("must_change", True)),
                                      body.get("access"))
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    return {"created": row, "users": users.list_users()}


@app.delete("/api/users/{name}")
async def users_delete(name: str, request: Request):
    try:
        await asyncio.to_thread(users.delete, name, _user(request).get("name"))
        await asyncio.to_thread(tokens.revoke_user, name)
        from . import google, mail
        await asyncio.to_thread(mail.save, name, None)
        await asyncio.to_thread(google.disconnect, name)
        # chats, settings, files, tasks: out of reach of a later account of
        # the same name (kept under removed/, not destroyed)
        await asyncio.to_thread(mcphost.forget_account, name)
        await asyncio.to_thread(profiles.retire, name)
        await asyncio.to_thread(connections.forget_account, name)
        _music_ws.pop(name, None)
    except (users.UserError, profiles.ProfileError) as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"the account is deleted, but its files could not be moved away: {e}")
    return {"users": users.list_users()}


@app.post("/api/users/{name}/password")
async def users_password(name: str, body: dict):
    """An admin reset: the user must pick their own at next sign-in."""
    try:
        await asyncio.to_thread(users.set_password, name, body.get("password"), True)
        await asyncio.to_thread(users.drop_user_sessions, name)
        await asyncio.to_thread(tokens.revoke_user, name)
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    return {"users": users.list_users()}


@app.post("/api/users/{name}/role")
async def users_role(name: str, body: dict, request: Request):
    try:
        u = await asyncio.to_thread(users.set_role, name, body.get("role"), _user(request).get("name"))
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    await _drop_token_without_chat(u)
    return {"users": users.list_users()}


@app.post("/api/users/{name}/access")
async def users_access(name: str, body: dict, request: Request):
    """{"role": "admin"|"user"} and/or {"access": ["dash", "chat", ...]}."""
    try:
        u = await asyncio.to_thread(users.set_access, name, _user(request).get("name"),
                                    body.get("role"), body.get("access"))
    except users.UserError as e:
        raise HTTPException(e.status, str(e))
    await _drop_token_without_chat(u)
    return {"users": users.list_users()}


async def _drop_token_without_chat(u) -> None:
    """An account that loses Lumen loses the proxy token it was issued."""
    if isinstance(u, dict) and "chat" not in u.get("access", []):
        await asyncio.to_thread(tokens.revoke_user, u.get("name"))


# ---------------------------------------------------------------------------
# Static + config
# ---------------------------------------------------------------------------

@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


# The manifest and icons let a phone install the deck as an app (a
# home-screen icon that opens full screen). Browsers fetch the manifest
# without cookies, so these are served without sign-in; nothing else in
# the static directory is.
_STATIC_PUBLIC = {"manifest.webmanifest": "application/manifest+json",
                  "icon.svg": "image/svg+xml",
                  "icon-192.png": "image/png", "icon-512.png": "image/png"}
_STATIC_HEADERS = {"Cache-Control": "public, max-age=86400"}


@app.get("/static/{name}")
async def static_file(name: str):
    mime = _STATIC_PUBLIC.get(name)
    if not mime:
        raise HTTPException(404)
    return FileResponse(STATIC_DIR / name, media_type=mime, headers=_STATIC_HEADERS)


@app.get("/favicon.ico")
async def favicon():
    return FileResponse(STATIC_DIR / "icon-192.png", media_type="image/png", headers=_STATIC_HEADERS)


@app.get("/sw.js")
async def service_worker():
    # at the root so its scope covers the whole deck; never cached, so a
    # new build replaces it on the next visit
    return FileResponse(STATIC_DIR / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/api/config")
async def ui_config():
    """What the page needs in order to stop hard-coding this machine."""
    return JSONResponse({
        "backends": list(config.BACKENDS.keys()),
        # label -> "llama.cpp" | "vllm" | "crucible": which models each backend can serve
        "backend_kinds": config.backend_kinds(),
        "default_backend": config.DEFAULT_BACKEND,
        "llama_ports": config.LLAMA_PORTS,
        "kv_chart_ports": config.KV_CHART_PORTS,
        "proxy_port": config.PROXY_PORT,
        "deck_port": config.DECK_PORT,
        "version": __version__,
        # what the charts hold: the history buffers are sized at startup,
        # so report their real length rather than the configured one
        "history_len": history["ts"].maxlen
                       or getattr(config, "HISTORY_LEN", 600),
        "sample_interval": getattr(config, "SAMPLE_INTERVAL", 1.0),
        "logs": services.log_names(),
        "links": _links(),
        "defaults": {"ctx": config.CTX_DEFAULT, "slots": config.SLOTS_DEFAULT,
                     "spec": config.SPEC_DEFAULT, "thinking": config.THINKING_DEFAULT},
        "model_dirs": config.MODEL_DIRS,
        "download_dir": config.MODELS_DOWNLOAD_DIR,
        "hf_available": _hf_available(),
        "data_dir": str(config.DATA_DIR),
        "config_file": str(config.CONFIG_FILE),
        "platform": "windows" if config.IS_WINDOWS else sys.platform,
    })


def _links() -> list:
    out = [{"label": "llama webui", "port": config.PROXY_PORT}]
    if config.COMFY_CMD or procs.port_in_use(config.COMFY_PORT):
        out.append({"label": "ComfyUI", "port": config.COMFY_PORT})
    if config.TTS_CMD or procs.port_in_use(config.TTS_PORT):
        out.append({"label": "TTS UI", "port": config.TTS_PORT})
    return out


def _hf_available() -> bool:
    try:
        import huggingface_hub  # noqa: F401
        return True
    except Exception:
        return False


@app.get("/api/state")
async def state():
    return JSONResponse({"snapshot": latest_snapshot,
                         "history": {k: list(v) for k, v in history.items()}})


# the running uvicorn server, so long-lived streams can see it stopping
_server = None


@app.get("/api/stream")
async def stream(request: Request):
    who = _user(request).get("name") or ""

    async def gen():
        last_ts = None
        # End on shutdown rather than wait to be canceled: uvicorn waits for
        # open responses, and a dashboard tab's stream never finishes on its
        # own — Ctrl+C would stall, then dump a traceback per open tab.
        while not (_server and _server.should_exit):
            if latest_snapshot and latest_snapshot.get("ts") != last_ts:
                last_ts = latest_snapshot.get("ts")
                yield f"data: {json.dumps(latest_snapshot)}\n\n"
            users.touch(who)        # an open dashboard is an online user
            await asyncio.sleep(config.SAMPLE_INTERVAL)
    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@app.get("/api/settings")
async def settings_get():
    return JSONResponse(settings.describe())


@app.post("/api/settings")
async def settings_post(body: dict):
    """Write the submitted settings and re-read the file.

    Only the keys in the body are touched, and a key sent empty is removed
    so it falls back to its default. Most settings apply at once; the
    response names the ones that were captured at startup and so need a
    restart.
    """
    try:
        result = await asyncio.to_thread(settings.save, body)
    except settings.Invalid as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {config.CONFIG_FILE}: {e}")
    # The proxy is its own process and read its settings when it started;
    # a change it depends on only lands once it is restarted. save() has
    # already reloaded the config, so the new proxy starts with it.
    result = dict(result)
    result["proxy_restarted"], result["proxy_error"] = False, None
    if result.get("proxy_restart"):
        result["proxy_restarted"], result["proxy_error"] = \
            await asyncio.to_thread(_restart_proxy)
    return JSONResponse(result)


@app.get("/api/settings/export")
async def settings_export():
    try:
        data = settings.export_config()
    except settings.Invalid as e:
        raise HTTPException(400, str(e))
    name = f"neuraldeck-config-{time.strftime('%Y%m%d-%H%M')}.json"
    return Response(json.dumps(data, indent=2) + "\n", media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/settings/import")
async def settings_import(body: dict):
    """{"config": {...}, "replace": bool}: apply an exported file. Like a
    save, the proxy is restarted when a setting it reads changed."""
    try:
        result = await asyncio.to_thread(settings.import_config, body.get("config"),
                                         bool(body.get("replace")))
    except settings.Invalid as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {config.CONFIG_FILE}: {e}")
    result = dict(result)
    result["proxy_restarted"], result["proxy_error"] = False, None
    if result.get("proxy_restart"):
        result["proxy_restarted"], result["proxy_error"] = \
            await asyncio.to_thread(_restart_proxy)
    return JSONResponse(result)


def _restart_proxy() -> tuple:
    """(restarted, error). Only a proxy that is running is restarted."""
    if services.find("proxy") is None:
        return False, None
    try:
        services.stop("proxy")
        services.start("proxy")
        return True, None
    except Exception as e:
        return False, str(e)


@app.get("/api/browse")
async def browse(path: str = None, mode: str = "dir", ext: str = None):
    """Directory listing for the settings page's folder and file pickers — a
    browser cannot open a native one, and typing paths by hand is worse.
    mode=file adds the files there, filtered by a comma-separated ext list."""
    try:
        return JSONResponse(await asyncio.to_thread(settings.browse, path,
                                                    mode, ext))
    except settings.Invalid as e:
        raise HTTPException(400, str(e))


@app.post("/api/restart")
async def restart():
    """Re-exec this process, for settings that were read at startup.

    The response goes out first and the exec happens a moment later, so the
    page knows the restart was accepted (and where to reconnect) instead of
    just seeing the connection drop.
    """
    argv = _restart_argv()

    async def go():
        await asyncio.sleep(0.4)
        print("restarting on request from the settings page", flush=True)
        # The listening socket is not inherited across exec, so the new
        # process can bind it.
        os.execv(sys.executable, argv)

    asyncio.create_task(go())
    return JSONResponse({"restarting": True, "old_port": _serving["port"], "port": config.DECK_PORT})


def _restart_argv() -> list:
    """The command that started this process, as a module invocation.

    `-m neuraldeck` covers the console script and `python -m neuraldeck`,
    and keeps the subcommand (`deck` or `up`) from argv. Run directly as
    `python -m neuraldeck.deck` there is no subcommand, and re-execing the
    package would turn a dashboard-only start into `up`. --open is dropped:
    the tab that asked for the restart is already open.
    """
    args = [a for a in sys.argv[1:] if a != "--open"]
    spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    if (spec is not None and spec.name == "neuraldeck.deck") \
            or os.path.basename(sys.argv[0] or "") == "deck.py":
        return [sys.executable, "-m", "neuraldeck.deck", *args]
    return [sys.executable, "-m", "neuraldeck", *args]


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------

@app.get("/api/models")
async def list_models():
    found = await asyncio.to_thread(models.discover)
    last = None
    try:
        last = config.LAST_MODEL_FILE.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    prefs = await asyncio.to_thread(modelprefs.all_prefs)
    recs = await asyncio.to_thread(lambda: {m["name"]: modelprefs.recommend(m) for m in found})
    return JSONResponse({"models": [{**_public(m), "prefs": prefs.get(m["name"]),
                                     "recommended": recs.get(m["name"])} for m in found],
                         "last": last})


@app.delete("/api/models/prefs")
async def forget_model_prefs(name: str):
    """Forget a model's saved launch settings; the next launch uses what
    the launch controls say, and saves that once it is up."""
    return {"forgot": await asyncio.to_thread(modelprefs.forget, name)}


def _public(m: dict) -> dict:
    """What the page sees of a model. An HF folder keeps its path and file
    list (the page shows what a delete of the whole folder removes); a GGUF
    entry keeps to its long-standing shape."""
    hide = (("mmproj_path", "draft_path", "root", "tool_xml")
            if m.get("format") == "hf"
            else ("path", "mmproj_path", "draft_path", "files", "root"))
    return {k: v for k, v in m.items() if k not in hide}


@app.post("/api/models/delete")
async def delete_model(body: dict):
    """Delete a model's files.

    The path comes from discovery, never from the client; a serving instance
    blocks the delete; and only the files discovery attributed to this model
    go — never a sibling quant, never anything outside a model root.
    """
    name = body.get("name")
    model = await asyncio.to_thread(models.by_name, name)
    if model is None:
        raise HTTPException(404, f"unknown model '{name}'")
    for inst in await asyncio.to_thread(procs.llama_instances):
        if models.fuzzy_eq(inst.get("alias") or "", name):
            raise HTTPException(409, f"'{name}' is serving on :{inst['port']} "
                                     "— stop it first")
    try:
        removed, folder_removed = await asyncio.to_thread(_delete_model_files,
                                                          model)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not delete '{name}': {e}")
    await asyncio.to_thread(modelprefs.forget, name)
    return JSONResponse({"deleted": name, "removed": removed,
                         "folder_removed": folder_removed})


def _inside(path: str, root_real: str) -> bool:
    try:
        return os.path.commonpath([root_real, path]) == root_real
    except ValueError:                     # different drives on Windows
        return False


def _delete_model_files(model: dict) -> tuple:
    """(removed paths, folder removed?) for one discovered model.

    Paths are used as discovery found them, never resolved: a model folder
    that is a symlink loses the link, not its target, and a .gguf that is a
    symlink loses the link. The folder itself goes only once it is empty.
    """
    root = os.path.normpath(model["root"])
    root_real = os.path.realpath(root)
    if root not in {os.path.normpath(r) for r in config.MODEL_DIRS} \
            or not os.path.isdir(root_real):
        raise PermissionError(f"{root} is not a configured model folder")
    if model.get("format") == "hf":
        return _delete_hf_folder(model, root, root_real)
    folder = os.path.normpath(os.path.dirname(model["path"]))
    loose = folder == root
    if not loose and os.path.dirname(folder) != root:
        raise PermissionError(f"refusing: {folder} is not directly inside {root}")
    files = [os.path.normpath(f) for f in model["files"]]
    if any(os.path.dirname(f) != folder for f in files):
        raise PermissionError("refusing: model files span more than one folder")

    if not loose and os.path.islink(folder):
        os.unlink(folder)
        return [folder], True
    # The folder, resolved, must still be inside the (resolved) root: a
    # junction or bind mount inside a root is not the root's to empty.
    if not _inside(os.path.realpath(folder), root_real):
        raise PermissionError(f"refusing: {folder} resolves outside {root}")

    removed = []
    for f in files:
        if os.path.lexists(f):
            os.remove(f)
            removed.append(f)
        gguf.forget(f)
    folder_removed = False
    if not loose:
        # huggingface_hub leaves download metadata in .cache/huggingface;
        # with the model gone it describes nothing.
        cache = os.path.join(folder, ".cache")
        try:
            if os.listdir(folder) == [".cache"] and not os.path.islink(cache) \
                    and os.listdir(cache) == ["huggingface"]:
                shutil.rmtree(cache)
        except OSError:
            pass
        try:
            os.rmdir(folder)                # only succeeds when empty
            folder_removed = True
        except OSError:
            pass
    return removed, folder_removed


def _delete_hf_folder(model: dict, root: str, root_real: str) -> tuple:
    """An HF model is its whole folder. Same guards as a GGUF delete: the
    folder sits directly in a configured root, a symlinked folder loses the
    link and never its target, and the folder must resolve inside the root.
    rmtree removes links inside it without following them."""
    folder = os.path.normpath(model["path"])
    if os.path.dirname(folder) != root or folder == root:
        raise PermissionError(f"refusing: {folder} is not directly inside {root}")
    if os.path.islink(folder):
        os.unlink(folder)
        return [folder], True
    if not _inside(os.path.realpath(folder), root_real) \
            or os.path.realpath(folder) == root_real:
        raise PermissionError(f"refusing: {folder} resolves outside {root}")
    removed = [f for f in model.get("files") or [] if os.path.lexists(f)]
    shutil.rmtree(folder)
    return removed, True


# ---------------------------------------------------------------------------
# Logs and services
# ---------------------------------------------------------------------------

@app.get("/api/logs/{service}")
async def logs(service: str, lines: int = 120):
    lines = min(2000, max(1, lines))      # [-0:] would be the whole tail
    if service == "launch":
        return JSONResponse({"lines": _launcher.status()["lines"][-lines:]})
    if service not in services.log_names():
        raise HTTPException(404, f"unknown log '{service}'")
    path = await asyncio.to_thread(services.log_path, service)
    if not path or not os.path.exists(path):
        # normal before the first launch; the dashboard polls this
        return JSONResponse({"path": None, "lines": []})
    text = await asyncio.to_thread(procs.tail_text, path, 256 * 1024)
    return JSONResponse({"path": str(path), "lines": text.splitlines()[-lines:]})


@app.post("/api/service/{name}/start")
async def service_start(name: str):
    try:
        return JSONResponse(await asyncio.to_thread(services.start, name))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        raise HTTPException(500, f"could not start {name}: {e}")


@app.post("/api/service/{name}/stop")
async def service_stop(name: str):
    try:
        return JSONResponse(await asyncio.to_thread(services.stop, name))
    except LookupError as e:
        raise HTTPException(404, str(e))


# ---------------------------------------------------------------------------
# Music: ACE Music's acemusic service, relayed
#
# The service has no accounts and listens on loopback, so the deck is its
# front door. Each deck account gets its own library workspace; listing
# and making songs are pinned to it, and a song of another workspace is a
# 404 (admins see every song).
# ---------------------------------------------------------------------------

_music_client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=3.0))
_MUSIC_ID = re.compile(r"^[0-9a-f]{8,64}$")
_MUSIC_GET = {"", "events", "mp3", "flac", "wav", "cover", "pcm"}
_MUSIC_POST = {"pause", "resume", "stop", "retake", "song"}
_MUSIC_FIELDS = {"caption": str, "lyrics": str, "duration": (int, float), "seed": int,
                 "bpm": (int, float), "keyscale": str, "timesignature": int, "abc": bool,
                 "streaming": bool}
_music_ws: dict = {}              # account -> ACE workspace id
_music_owner: dict = {}           # song id -> workspace id


def _music_url(path: str) -> str:
    return config.MUSIC_URL.rstrip("/") + path


async def _music_call(method: str, path: str, **kw) -> httpx.Response:
    try:
        return await _music_client.request(method, _music_url(path), **kw)
    except httpx.ConnectError:
        raise HTTPException(503, "the music service is not running: start it on the Music tab")
    except httpx.TimeoutException:
        raise HTTPException(504, "the music service timed out")


def _music_json(r: httpx.Response):
    try:
        j = r.json()
    except ValueError:
        j = None
    if r.status_code >= 400:
        msg = (j or {}).get("error") if isinstance(j, dict) else None
        raise HTTPException(r.status_code, msg or r.text[:300] or f"music service: HTTP {r.status_code}")
    return j


async def _music_workspace(me: dict) -> str:
    """The account's workspace in the music library, made on first use."""
    who = me.get("name") or ""
    if not who:
        return "default"          # sign-in off: one shared library
    if who in _music_ws:
        return _music_ws[who]
    # an account made after one of the same name was deleted gets a library
    # of its own, not the old account's songs
    gen = await asyncio.to_thread(profiles.generation, who)
    name = f"deck:{who}" + (f"~{gen}" if gen or f"deck:{who}" == services.MUSIC_TRASH else "")
    lib = _music_json(await _music_call("GET", "/api/library"))
    found = [w["id"] for w in lib.get("workspaces", []) if w.get("name") == name]
    if not found:
        lib = _music_json(await _music_call("POST", "/api/library",
                                            json={"action": "create_workspace", "name": name}))
        found = [w["id"] for w in lib.get("workspaces", []) if w.get("name") == name]
    if not found:
        raise HTTPException(502, "the music service did not make a workspace")
    _music_ws[who] = found[0]
    return found[0]


async def _music_check(request: Request, sid: str):
    """404 unless the song is in the caller's workspace (admins: any)."""
    if not _MUSIC_ID.match(sid):
        raise HTTPException(404, "no such song")
    me = _user(request)
    if me.get("role") == "admin" and me.get("name"):
        return
    ws = await _music_workspace(me)
    owner = _music_owner.get(sid)
    if owner is None:
        j = _music_json(await _music_call("GET", f"/api/sessions/{sid}"))
        owner = ((j or {}).get("song") or {}).get("workspace") or "default"
        _music_owner[sid] = owner
    if owner != ws:
        raise HTTPException(404, "no such song")


@app.get("/api/music/status")
async def music_status(request: Request):
    svc = services.registry().get("music")
    out = {"configured": svc is not None, "up": False, "info": None,
           "models": config.MUSIC_MODELS, "port": config.MUSIC_PORT}
    if svc is None:
        return JSONResponse(out)
    out["up"] = await asyncio.to_thread(services.find, "music") is not None
    out["writers"] = await asyncio.to_thread(_music_writers)
    out["writer_default"] = config.MUSIC_LYRICS_MODEL or (out["writers"][0] if out["writers"] else "")
    # installed chat models the account may start to write lyrics with: the
    # same right as launching on the Dashboard
    me = _user(request)
    out["can_launch"] = me.get("role") == "admin" or "dash" in (me.get("access") or [])
    out["installed"] = (await asyncio.to_thread(_music_installed, out["writers"])
                        if out["can_launch"] else [])
    try:
        r = await _music_client.get(_music_url("/api/info"), timeout=3.0)
        if r.status_code == 200:
            out["info"] = r.json()
            out["up"] = True
    except (httpx.HTTPError, ValueError):
        pass
    return JSONResponse(out)


@app.post("/api/music/start")
async def music_start():
    if services.registry().get("music") is None:
        raise HTTPException(404, "set the acemusic program and models folder under Settings → Music")
    try:
        return JSONResponse(await asyncio.to_thread(services.start, "music"))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.get("/api/music/songs")
async def music_list(request: Request, q: str = "", offset: int = 0, sort: str = "newest"):
    me = _user(request)
    params = {"q": q[:200], "offset": max(0, offset),
              "sort": sort if sort in ("newest", "oldest", "liked") else "newest",
              "workspace": await _music_workspace(me)}
    j = _music_json(await _music_call("GET", "/api/sessions", params=params))
    for s_ in (j or {}).get("sessions", []):
        _music_owner[s_.get("id")] = s_.get("workspace") or "default"
    return JSONResponse(j)


@app.post("/api/music/songs")
async def music_make(request: Request, body: dict):
    caption = str(body.get("caption") or "").strip()
    if not caption:
        raise HTTPException(400, "describe the song first")
    req = {}
    for k, t in _MUSIC_FIELDS.items():
        v = body.get(k)
        if v is None or v == "":
            continue
        if not isinstance(v, t) or (t is not bool and isinstance(v, bool)):
            raise HTTPException(400, f"{k} has the wrong type")
        req[k] = v
    req["caption"] = caption[:1500]
    if "lyrics" in req:
        # the model reads description and lyrics together, 4,096 characters at most
        req["lyrics"] = req["lyrics"][:_MUSIC_TEXT_MAX - len(req["caption"])]
    if "duration" in req:
        req["duration"] = max(5, min(600, float(req["duration"])))
    takes = body.get("takes", 1)
    takes = takes if isinstance(takes, int) and not isinstance(takes, bool) else 1
    if takes > 1:
        req["batch"] = min(takes, 2)
        req["concurrency"] = req["batch"]   # both takes at once: vLLM batches them
    req["workspace"] = await _music_workspace(_user(request))
    rid = str(body.get("ref") or "")
    if rid and body.get("cover"):
        # a cover: the music model follows the reference's score, whose own
        # tempo and key stand in for the estimates
        req["score"] = await _ref_score(request, rid)
        req.pop("bpm", None)
        req.pop("keyscale", None)
    j = _music_json(await _music_call("POST", "/api/sessions", json=req))
    ids = (j or {}).get("batch") or [j.get("id")]
    for sid in ids:
        _music_owner[sid] = req["workspace"]
    if rid:                                   # made to match a reference: remember which
        try:
            if musicref.ref_view(_music_acct(request), rid):
                for sid in ids:
                    await asyncio.to_thread(musicref.link, sid, _music_acct(request), rid)
        except KeyError:
            pass
    title = str(body.get("title") or "").strip()[:120]
    if title:
        for sid in ids:
            try:
                await _music_call("POST", f"/api/sessions/{sid}/song", json={"title": title})
            except HTTPException:
                pass
        j.setdefault("song", {})["title"] = title
    return JSONResponse(j)


# ── the lyricist: a local chat model writes what ACE Music sings ─────────────

_MUSIC_TEXT_MAX = 4000
_LYRICIST = """You write songs for a music model. Reply with ONE JSON object and nothing else:
{"title": "...", "style": "...", "lyrics": "..."}

title: a short song title, 1-6 words, no quotes.
style: one or two sentences (120-350 characters) on how it sounds, for the music model: genre and era, the main instruments, the voice (e.g. "warm male baritone", "bright female pop vocal", "duet"), mood, and tempo in BPM. Concrete sound words only, no story.
lyrics: the full lyrics. Each section starts with a tag in square brackets on its own line, with a short arrangement note after a dash for the main sections, e.g. [Intro - Piano], [Verse 1 - Soft Vocal, Light Drums], [Pre-Chorus], [Chorus - Full Band, Stacked Harmonies], [Bridge], [Outro]. One sung phrase per line, singable, with rhyme and a memorable hook repeated in the chorus. About 2 verses, a pre-chorus, 2-3 choruses and a bridge (a 2-3 minute song) unless asked otherwise. Write in the language the request is in, unless it asks for another.
Keep style plus lyrics under 3,000 characters. Keep it suitable for a general audience unless the request clearly asks otherwise."""
_LYRICIST_INSTRUMENTAL = """You describe instrumental tracks for a music model. Reply with ONE JSON object and nothing else:
{"title": "...", "style": "...", "lyrics": ""}

title: a short evocative title, 1-6 words.
style: two or three sentences (150-400 characters) on how it sounds: genre and era, the instruments and which leads, texture, mood, how it builds, and tempo in BPM. Say "instrumental". Concrete sound words only.
lyrics: always empty."""
_THINK = re.compile(r"<think>.*?</think>", re.S)


def _music_writers() -> list:
    """Chat models that are serving now, to write lyrics with."""
    out = []
    for i in procs.llama_instances() + remotes.cached():
        if i.get("embeddings") or not i.get("alias"):
            continue
        name = i["alias"]
        if "embed" in name.lower() or "rerank" in name.lower():
            continue
        if name not in out:
            out.append(name)
    return out


# not for writing: embedders, and image generators' text encoders
_NOT_CHAT = re.compile(r"embed|rerank|whisper|ACE-Music|Z-Image|FLUX|diffusion|stable-diff", re.I)


def _music_installed(running: list) -> list:
    """Installed models that could write lyrics and are not serving now."""
    out = []
    for m in models.discover():
        name = m.get("name") or ""
        if not name or name in running or name in out or m.get("embed") or _NOT_CHAT.search(name):
            continue
        out.append(name)
    return sorted(out, key=str.lower)


def _json_obj(text: str) -> dict:
    text = _THINK.sub("", text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object")
    return json.loads(text[start:end + 1])


@app.post("/api/music/write")
async def music_write(body: dict):
    """Title, style and lyrics from a one-line idea (Simple mode), or lyrics
    for the style and title already chosen (Custom mode's Write Lyrics)."""
    idea = str(body.get("idea") or "").strip()[:1000]
    style = str(body.get("style") or "").strip()[:1000]
    title = str(body.get("title") or "").strip()[:120]
    instrumental = bool(body.get("instrumental"))
    if not (idea or style or title):
        raise HTTPException(400, "say what the song is about first")
    writers = await asyncio.to_thread(_music_writers)
    model = str(body.get("model") or "").strip() or config.MUSIC_LYRICS_MODEL \
        or (writers[0] if writers else "")
    if not model:
        raise HTTPException(409, "no chat model is running to write the lyrics: launch one on the Dashboard")
    ask = []
    if idea:
        ask.append(f"The song: {idea}")
    if style:
        ask.append(f"Keep this style (you may tidy it): {style}")
    if title:
        ask.append(f"Keep this title: {title}")
    payload = {"model": model, "stream": False, "temperature": 0.9, "top_p": 0.95,
               "max_tokens": 6000,     # room for a model that thinks first
               "messages": [{"role": "system",
                             "content": _LYRICIST_INSTRUMENTAL if instrumental else _LYRICIST},
                            {"role": "user", "content": "\n".join(ask)}],
               "chat_template_kwargs": {"enable_thinking": False}}
    last = "no reply"
    for _ in range(2):
        try:
            r = await _px_client.post(config.PROXY_CHAT, json=payload, headers=_proxy_headers(),
                                      timeout=240.0)
        except httpx.HTTPError:
            raise HTTPException(502, f"proxy unreachable on :{config.PROXY_PORT}")
        if r.status_code != 200:
            raise HTTPException(502, f"{model} answered {r.status_code}: {r.text[:200]}")
        msg = ((r.json().get("choices") or [{}])[0].get("message")) or {}
        try:
            j = _json_obj(msg.get("content") or "")
        except ValueError as e:
            last = str(e)
            continue
        lyrics = "" if instrumental else str(j.get("lyrics") or "").strip()
        lyrics = re.sub(r"\[\s*([^\]\n]*?)\s*\]", r"[\1]", lyrics)   # "[ Verse 1 ]" -> "[Verse 1]"
        lyrics = re.sub(r"\n{3,}", "\n\n", lyrics)
        out = {"title": (title or str(j.get("title") or "")).strip().strip('"')[:120],
               "style": str(j.get("style") or style).strip()[:600],
               "lyrics": lyrics[:_MUSIC_TEXT_MAX - 600], "model": model}
        if out["style"] and (lyrics or instrumental):
            return JSONResponse(out)
        last = "an empty song"
    raise HTTPException(502, f"{model} did not write a usable song ({last}); try again or pick another model")


# ── song analysis: references, fingerprints, likeness (musicref.py) ──────────
#
# These sit before the relayed /api/music/songs/{sid}/{what} routes, which
# would otherwise answer "not relayed" for them.

_MATCHER = """You describe an existing recording so a music model can make a NEW song that sounds like it. You get measurements of the recording (tempo, key, tone, dynamics, the level of each separated part, the singer's pitch range), its file tags when it has them, and what a speech recogniser heard of the words (often imperfect). Reply with ONE JSON object and nothing else:
{"title": "...", "style": "...", "theme": "...", "instrumental": false}

style: 2-3 sentences (200-450 characters) of concrete sound words for the music model: genre and era, the instruments that are actually present (loudest first) and which one leads, the voice (register and delivery), mood, production (bright or dark, wide or narrow, punchy or compressed), how the energy moves, and the tempo in BPM. The measurements are facts: do not contradict them, and do not list a part the measurements call absent. When the parts were not separated, name instruments only if the tags make them certain; otherwise describe the sound in general terms. Use the tags and the heard words only to infer genre and mood. Never name an artist, band or song.
theme: 1-2 sentences on what the words are about and their tone, so a lyricist can write new lyrics; empty for an instrumental, and empty when no words were heard. Do not quote the heard words.
title: a new 1-5 word title in the same spirit, not the original's.
instrumental: true when nothing is sung."""
_REFINER = """You tune a music model's style description so its next take sounds closer to a reference recording. You get the current style and the measured differences between the last take and the reference. Reply with ONE JSON object and nothing else:
{"style": "..."}

style: the description rewritten (200-450 characters). Keep what already matches. For each listed difference change the wording so the music model moves the right way, in concrete sound words (darker, warmer low end, wider stereo, sparser drums, a lower male voice, no piano). Give a tempo in BPM only when a reference tempo is given, and never the length in seconds: those are set apart from the style. Never name an artist, band or song."""


def _music_acct(request: Request) -> str:
    return _user(request).get("name") or ""


def _ref_or_404(request: Request, rid: str) -> dict:
    try:
        v = musicref.ref_view(_music_acct(request), rid)
    except KeyError:
        v = None
    if not v:
        raise HTTPException(404, "no such reference")
    return v


def _music_ready() -> None:
    caps = musicref.capabilities()
    if not caps["ready"]:
        raise HTTPException(409, "song analysis is not set up: " + caps["why"])


async def _music_llm(model: str, system: str, user: str, temperature: float = 0.6) -> dict:
    """One JSON object from a chat model, through the proxy."""
    payload = {"model": model, "stream": False, "temperature": temperature, "top_p": 0.95,
               "max_tokens": 4000,
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               "chat_template_kwargs": {"enable_thinking": False}}
    last = "no reply"
    for _ in range(2):
        try:
            r = await _px_client.post(config.PROXY_CHAT, json=payload, headers=_proxy_headers(), timeout=240.0)
        except httpx.HTTPError:
            raise HTTPException(502, f"proxy unreachable on :{config.PROXY_PORT}")
        if r.status_code != 200:
            raise HTTPException(502, f"{model} answered {r.status_code}: {r.text[:200]}")
        msg = ((r.json().get("choices") or [{}])[0].get("message")) or {}
        try:
            j = _json_obj(msg.get("content") or "")
            if isinstance(j, dict):
                return j
        except ValueError as e:
            last = str(e)
    raise HTTPException(502, f"{model} did not answer in the expected form ({last}); try again or pick another model")


async def _music_writer(body: dict) -> str:
    writers = await asyncio.to_thread(_music_writers)
    return str(body.get("model") or "").strip() or config.MUSIC_LYRICS_MODEL or (writers[0] if writers else "")


@app.get("/api/music/analysis")
async def music_analysis_caps(fresh: bool = False):
    out = dict(await asyncio.to_thread(musicref.capabilities, fresh))
    # covers: ACE Music follows a reference's melody and chords when its
    # SheetSage2 transcriber is set up (acemusic sheetsage2 FOLDER)
    out["cover"] = False
    try:
        r = await _music_client.get(_music_url("/api/cover"), timeout=20.0)
        out["cover"] = r.status_code == 200 and bool(r.json().get("ready"))
    except (httpx.HTTPError, ValueError):
        pass
    return JSONResponse(out)


async def _ref_score(request: Request, rid: str) -> str:
    """The reference's melody and chords as ABC, transcribed once by ACE
    Music's SheetSage2 and kept with the reference."""
    _ref_or_404(request, rid)
    acct = _music_acct(request)
    path = musicref.ref_dir(acct, rid) / "score.abc"
    if path.is_file():
        return path.read_text("utf-8")
    audio = musicref.ref_audio(acct, rid)
    if not audio:
        raise HTTPException(404, "the file is gone")
    # the song goes into the hidden trash workspace: only its score is wanted
    data = await asyncio.to_thread(audio.read_bytes)
    up = _music_json(await _music_call(
        "POST", "/api/library/upload", content=data, timeout=300.0,
        headers={"Content-Type": "application/octet-stream", "X-Filename": quote(audio.name, safe=""),
                 "X-Workspace": quote(await _music_trash_ws(), safe="")}))
    sid = (up or {}).get("id") or ((up or {}).get("song") or {}).get("id")
    if not sid:
        raise HTTPException(502, "the music service did not take the song")
    j = _music_json(await _music_call("POST", f"/api/sessions/{sid}/score", json={}, timeout=1200.0))
    abc = str((j or {}).get("abc") or "").strip()
    if not abc:
        raise HTTPException(502, "the transcriber returned no score")
    await asyncio.to_thread(path.write_text, abc, "utf-8")
    return abc


@app.post("/api/music/refs/{rid}/score")
async def music_ref_score(rid: str, request: Request):
    abc = await _ref_score(request, rid)
    return JSONResponse({"abc": abc, "bars": abc.count("|")})


@app.get("/api/music/refs")
async def music_refs(request: Request):
    acct = _music_acct(request)
    return JSONResponse({"refs": await asyncio.to_thread(musicref.list_refs, acct),
                         "links": await asyncio.to_thread(musicref.links_of, acct)})


@app.post("/api/music/refs")
async def music_ref_add(request: Request):
    """A reference to match: an uploaded file (the raw body, its name in
    X-Name), or {"song": id} for a song from the library."""
    _music_ready()
    acct = _music_acct(request)
    tmpdir = musicref.root() / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    tmp = tmpdir / f"up-{os.getpid()}-{time.time_ns()}"
    source = ""
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            sid = str((await request.json()).get("song") or "")
        except ValueError:
            sid = ""
        await _music_check(request, sid)
        j = _music_json(await _music_call("GET", f"/api/sessions/{sid}"))
        if j.get("status") not in ("complete", "stopped"):
            raise HTTPException(409, "that song is not finished")
        tmp.write_bytes(await _music_file(sid, "flac"))
        name = (((j.get("song") or {}).get("title") or j.get("title") or "song") + ".flac").replace("/", "-")
        source = sid
    else:
        name = unquote(request.headers.get("x-name") or "")
        size = 0
        try:
            with open(tmp, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > musicref.MAX_UPLOAD:
                        raise HTTPException(413, f"the file is over {musicref.MAX_UPLOAD >> 20} MB")
                    f.write(chunk)
        except HTTPException:
            tmp.unlink(missing_ok=True)
            raise
        if size < 1024:
            tmp.unlink(missing_ok=True)
            raise HTTPException(400, "the file is empty")
    try:
        meta = await asyncio.to_thread(musicref.add_ref, acct, name, tmp, source)
    except ValueError as e:
        raise HTTPException(400, str(e))
    item = musicref.ref_dir(acct, meta["id"])
    if not musicref.analysis(item).get("profile"):
        # a reference gets the deep pass at once: matching leans on its stems
        steps = ["profile", "stems", "transcript"] if musicref.capabilities()["stems"] else ["profile", "transcript"]
        musicref.enqueue(item, musicref.ref_audio(acct, meta["id"]), steps)
    return JSONResponse(musicref.ref_view(acct, meta["id"]))


@app.get("/api/music/refs/{rid}")
async def music_ref(rid: str, request: Request):
    return JSONResponse(_ref_or_404(request, rid))


@app.delete("/api/music/refs/{rid}")
async def music_ref_delete(rid: str, request: Request):
    _ref_or_404(request, rid)
    await asyncio.to_thread(musicref.delete_ref, _music_acct(request), rid)
    return JSONResponse({"deleted": rid})


@app.get("/api/music/refs/{rid}/audio")
async def music_ref_audio(rid: str, request: Request):
    _ref_or_404(request, rid)
    path = musicref.ref_audio(_music_acct(request), rid)
    if not path:
        raise HTTPException(404, "the file is gone")
    return FileResponse(path)


@app.get("/api/music/refs/{rid}/stems/{name}")
async def music_ref_stem(rid: str, name: str, request: Request):
    _ref_or_404(request, rid)
    path = musicref.stem_file(musicref.ref_dir(_music_acct(request), rid), name)
    if not path:
        raise HTTPException(404, "no such stem")
    return FileResponse(path)


@app.post("/api/music/refs/{rid}/analyze")
async def music_ref_analyze(rid: str, request: Request, body: dict):
    """Run the analysis again, or the deep pass (stems) with {"deep": true}."""
    _music_ready()
    _ref_or_404(request, rid)
    acct = _music_acct(request)
    deep = bool(body.get("deep"))
    if deep and not musicref.capabilities()["stems"]:
        raise HTTPException(409, "stem inspection needs DeSuno and Demucs in the analysis environment")
    musicref.enqueue(musicref.ref_dir(acct, rid), musicref.ref_audio(acct, rid),
                     ["stems", "transcript"] if deep else ["profile", "transcript"])
    return JSONResponse(musicref.ref_view(acct, rid))


@app.post("/api/music/refs/{rid}/style")
async def music_ref_style(rid: str, request: Request, body: dict):
    """The reference in words: a style for the music model, a theme for the
    lyricist, and the tempo, key and length to pin."""
    v = _ref_or_404(request, rid)
    an = v["analysis"]
    if not an.get("profile"):
        raise HTTPException(409, "the reference is still being analysed")
    d = musicref.describe(an)
    out = {"bpm": d["bpm"], "key": d["key"], "duration": d["duration"], "facts": d["facts"],
           "instrumental": bool(d["instrumental"]), "style": musicref.plain_style(d), "theme": "",
           "title": "", "model": ""}
    model = await _music_writer(body)
    if not model:
        return JSONResponse(out)           # the measurements alone, in words
    note = str(body.get("note") or "").strip()[:400]
    ask = ["Measurements:"] + ["- " + f for f in d["facts"]]
    if d["tags"]:
        ask.append("File tags: " + "; ".join(f"{k}: {t}" for k, t in d["tags"].items()))
    words = (an.get("transcript") or "").strip()
    ask.append("Heard words: " + (words[:1500] if len(words) >= 40 else "(none)"))
    if note:
        ask.append("The listener adds: " + note)
    j = await _music_llm(model, _MATCHER, "\n".join(ask))
    style = str(j.get("style") or "").strip()
    if style:
        out["style"] = style[:600]
    out["title"] = str(j.get("title") or "").strip().strip('"')[:120]
    out["theme"] = str(j.get("theme") or "").strip()[:500]
    if d["instrumental"] is None and isinstance(j.get("instrumental"), bool):
        out["instrumental"] = j["instrumental"]
    if out["instrumental"]:
        out["theme"] = ""
    out["model"] = model
    return JSONResponse(out)


def _song_likeness(request: Request, sid: str, an: dict, rid: str = "") -> dict:
    acct = _music_acct(request)
    rid = rid or musicref.linked(sid, acct) or ""
    if not rid:
        return {}
    try:
        ref = musicref.ref_view(acct, rid)
    except KeyError:
        ref = None
    if not ref:
        return {}
    out = {"ref": {"id": rid, "name": ref["name"]}}
    rp = ref["analysis"].get("profile")
    if an.get("profile") and rp:
        out["likeness"] = musicref.likeness(an["profile"], rp, an.get("stems"), ref["analysis"].get("stems"))
        out["likeness"]["with_stems"] = bool(an.get("stems") and ref["analysis"].get("stems"))
    return out


@app.get("/api/music/songs/{sid}/analysis")
async def music_song_analysis(sid: str, request: Request, ref: str = ""):
    await _music_check(request, sid)
    an = await asyncio.to_thread(musicref.analysis, musicref.song_dir(sid))
    an.update(_song_likeness(request, sid, an, ref))
    return JSONResponse(an)


@app.post("/api/music/songs/{sid}/analyze")
async def music_song_analyze(sid: str, request: Request, body: dict):
    """Analyse a finished song; {"deep": true} separates its stems,
    {"ref": id} sets the reference it is compared with."""
    _music_ready()
    await _music_check(request, sid)
    deep = bool(body.get("deep"))
    if deep and not musicref.capabilities()["stems"]:
        raise HTTPException(409, "stem inspection needs DeSuno and Demucs in the analysis environment")
    rid = str(body.get("ref") or "")
    if rid:
        _ref_or_404(request, rid)
        await asyncio.to_thread(musicref.link, sid, _music_acct(request), rid)
    item = musicref.song_dir(sid)
    an = musicref.analysis(item)
    if deep or not an.get("profile") or body.get("again"):
        if an["job"]["state"] not in ("queued", "running"):
            j = _music_json(await _music_call("GET", f"/api/sessions/{sid}"))
            if j.get("status") not in ("complete", "stopped"):
                raise HTTPException(409, "the song is not finished")
            item.mkdir(parents=True, exist_ok=True)
            audio = item / "audio.flac"
            audio.write_bytes(await _music_file(sid, "flac"))
            steps = (["profile"] if not an.get("profile") else []) + (["stems"] if deep else [])
            musicref.enqueue(item, audio, steps or ["profile"], cleanup=True)
        an = musicref.analysis(item)
    an.update(_song_likeness(request, sid, an, rid))
    return JSONResponse(an)


@app.get("/api/music/songs/{sid}/stems/{name}")
async def music_song_stem(sid: str, name: str, request: Request):
    await _music_check(request, sid)
    path = musicref.stem_file(musicref.song_dir(sid), name)
    if not path:
        raise HTTPException(404, "no such stem")
    return FileResponse(path)


@app.post("/api/music/songs/{sid}/refine")
async def music_song_refine(sid: str, request: Request, body: dict):
    """A style for the next take, pushed toward the reference by what the
    last take measured differently."""
    await _music_check(request, sid)
    an = await asyncio.to_thread(musicref.analysis, musicref.song_dir(sid))
    like = _song_likeness(request, sid, an, str(body.get("ref") or ""))
    if "likeness" not in like:
        raise HTTPException(409, "analyse the song against a reference first")
    ref = _ref_or_404(request, like["ref"]["id"])
    d = musicref.describe(ref["analysis"])
    style = str(body.get("style") or "").strip()[:1000]
    hints = like["likeness"]["hints"]
    out = {"style": style, "hints": hints, "bpm": d["bpm"], "key": d["key"], "duration": d["duration"],
           "ref": like["ref"], "model": ""}
    if not hints:
        return JSONResponse(out)
    model = await _music_writer(body)
    if model and style:
        j = await _music_llm(model, _REFINER, "Current style: " + style + "\n\nDifferences from the reference "
                             "(what the next take needs):\n" + "\n".join("- " + h for h in hints if not h.startswith("length"))
                             + (f"\n\nReference tempo: {d['bpm']} BPM" if d["bpm"]
                                else "\n\nThe reference has no steady tempo: give none."), 0.4)
        new = str(j.get("style") or "").strip()
        if new:
            out.update(style=new[:600], model=model)
            return JSONResponse(out)
    words = [h.split(": ", 1)[1] for h in hints if not h.startswith(("tempo", "key", "length"))]
    out["style"] = (style.rstrip(". ") + ". " if style else "") + ", ".join(words)
    out["style"] = out["style"][:600]
    return JSONResponse(out)


@app.get("/api/music/songs/{sid}")
@app.get("/api/music/songs/{sid}/{what}")
async def music_get(sid: str, request: Request, what: str = ""):
    if what not in _MUSIC_GET:
        raise HTTPException(404, "not relayed")
    await _music_check(request, sid)
    path = f"/api/sessions/{sid}" + (f"/{what}" if what else "")
    if what in ("", "events"):
        params = {"since": int(request.query_params.get("since") or 0)} if what else None
        return JSONResponse(_music_json(await _music_call("GET", path, params=params)))
    if what in ("mp3", "flac", "wav"):
        return await _music_audio(sid, what, request)
    # covers and raw samples stream through
    hdrs = {k: v for k, v in request.headers.items() if k.lower() == "if-none-match"}
    up = _music_client.build_request("GET", _music_url(path), headers=hdrs,
                                     params=dict(request.query_params))
    try:
        resp = await _music_client.send(up, stream=True)
    except httpx.HTTPError:
        raise HTTPException(503, "the music service is not running")
    keep = ("content-type", "content-length", "content-range", "accept-ranges", "etag",
            "cache-control", "last-modified")
    out = {k: v for k, v in resp.headers.items() if k.lower() in keep}
    return StreamingResponse(resp.aiter_raw(), status_code=resp.status_code, headers=out,
                             background=BackgroundTask(resp.aclose))


_AUDIO_TYPES = {"mp3": "audio/mpeg", "flac": "audio/flac", "wav": "audio/wav"}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


_music_files: "OrderedDict[tuple, bytes]" = OrderedDict()   # (song, format) -> file
_MUSIC_CACHE_MAX = 400 * 1024 * 1024


async def _music_file(sid: str, fmt: str) -> bytes:
    """The song as a file. The service encodes it again on every request
    (3 s for an MP3), and a player asks several times with ranges, so a
    finished song's file is kept here."""
    key = (sid, fmt)
    if key in _music_files:
        _music_files.move_to_end(key)
        return _music_files[key]
    r = await _music_call("GET", f"/api/sessions/{sid}/{fmt}")
    if r.status_code != 200:
        _music_json(r)
    data = r.content
    try:
        st = _music_json(await _music_call("GET", f"/api/sessions/{sid}")).get("status")
    except HTTPException:
        st = None
    if st in ("complete", "stopped", "failed"):    # a paused song still grows
        _music_files[key] = data
        while sum(len(v) for v in _music_files.values()) > _MUSIC_CACHE_MAX and len(_music_files) > 1:
            _music_files.popitem(last=False)
    return data


async def _music_audio(sid: str, fmt: str, request: Request):
    """A song's file, with byte ranges: the service sends the whole file
    every time, and a browser's player needs ranges to seek."""
    data = await _music_file(sid, fmt)
    total = len(data)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=60"}
    if request.query_params.get("download"):
        headers["Content-Disposition"] = f'attachment; filename="song-{sid[:8]}.{fmt}"'
    m = _RANGE.match(request.headers.get("range", "").strip())
    if m and total and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = min(int(m.group(2)), total - 1) if m.group(2) else total - 1
        else:                                 # bytes=-N: the last N bytes
            start, end = max(0, total - int(m.group(2))), total - 1
        if start >= total or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{total}"
        return Response(data[start:end + 1], status_code=206, media_type=_AUDIO_TYPES[fmt],
                        headers=headers)
    return Response(data, media_type=_AUDIO_TYPES[fmt], headers=headers)


_music_trash: dict = {}


async def _music_trash_ws() -> str:
    """The hidden workspace deleted songs go to. The service cannot delete a
    song while it runs; their files go when the deck next starts it."""
    if "id" in _music_trash:
        return _music_trash["id"]
    name = services.MUSIC_TRASH
    lib = _music_json(await _music_call("GET", "/api/library"))
    found = [w["id"] for w in lib.get("workspaces", []) if w.get("name") == name]
    if not found:
        lib = _music_json(await _music_call("POST", "/api/library",
                                            json={"action": "create_workspace", "name": name}))
        found = [w["id"] for w in lib.get("workspaces", []) if w.get("name") == name]
    if not found:
        raise HTTPException(502, "the music service did not make a trash workspace")
    _music_trash["id"] = found[0]
    return found[0]


@app.delete("/api/music/songs/{sid}")
async def music_delete(sid: str, request: Request):
    await _music_check(request, sid)
    j = _music_json(await _music_call("GET", f"/api/sessions/{sid}"))
    if (j or {}).get("status") not in ("complete", "stopped", "failed"):
        try:                                    # end it first; what was made is dropped anyway
            await _music_call("POST", f"/api/sessions/{sid}/stop", json={})
        except HTTPException:
            pass
    trash = await _music_trash_ws()
    _music_json(await _music_call("POST", f"/api/sessions/{sid}/song", json={"workspace": trash}))
    _music_owner[sid] = trash
    for k in [k for k in _music_files if k[0] == sid]:
        del _music_files[k]
    return JSONResponse({"deleted": sid})


@app.post("/api/music/songs/{sid}/{what}")
async def music_control(sid: str, what: str, request: Request):
    if what not in _MUSIC_POST:
        raise HTTPException(404, "not relayed")
    await _music_check(request, sid)
    try:
        body = await request.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    if what == "song":
        body = {k: body[k] for k in ("title", "rating") if k in body}
    elif what == "retake":
        body = {k: body[k] for k in ("seconds", "seed") if k in body}
    else:
        body = {}
    j = _music_json(await _music_call("POST", f"/api/sessions/{sid}/{what}", json=body))
    if what == "retake" and isinstance(j, dict) and j.get("id"):
        _music_owner[j["id"]] = _music_owner.get(sid, "default")
    return JSONResponse(j)


# ---------------------------------------------------------------------------
# llama-server control
# ---------------------------------------------------------------------------

@app.post("/api/llama/launch")
async def llama_launch(body: dict):
    model = body.get("model")
    # anything left out comes from the model's saved settings, then defaults
    eff = await asyncio.to_thread(modelprefs.resolve, model or "", body)
    backend, thinking, spec = eff["backend"], eff["thinking"], eff["spec"]
    try:
        slots = max(1, int(eff["slots"] or 1))
        ctx = int(eff["ctx"] or config.CTX_DEFAULT)
    except (TypeError, ValueError):
        raise HTTPException(400, "slots and ctx must be numbers")
    if thinking not in ("off", "low", "medium", "high"):
        raise HTTPException(400, "thinking must be off|low|medium|high")
    if spec == "mtp":                      # the model's own MTP head = auto
        spec = "auto"
    if spec not in ("auto", "off", "ngram"):
        raise HTTPException(400, "spec must be auto, ngram or off")
    if not 1024 <= ctx <= 1048576:
        raise HTTPException(400, "ctx must be between 1024 and 1048576 tokens")
    try:
        result = await _launcher.start(
            model_name=model, backend=backend, ctx=ctx, slots=slots,
            thinking=thinking, spec=spec, replace=bool(body.get("replace")),
            force=bool(body.get("force")),
            relaunch=bool(body.get("relaunch")))
        if model:
            await asyncio.to_thread(_remember_model, model)
        return JSONResponse(result)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except FileNotFoundError as e:
        raise HTTPException(500, str(e))
    except MemoryError as e:
        raise HTTPException(409, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:                 # model format vs backend kind
        raise HTTPException(400, str(e))


def _remember_model(model: str) -> None:
    try:
        config.LAST_MODEL_FILE.write_text(model, encoding="utf-8")
    except OSError:
        pass


@app.get("/api/launch/status")
async def launch_status():
    return JSONResponse(_launcher.status())


@app.post("/api/llama/{port}/stop")
async def llama_stop(port: int):
    for inst in await asyncio.to_thread(procs.llama_instances):
        if inst["port"] == port:
            if not await asyncio.to_thread(procs.stop_pid, inst["pid"]):
                raise HTTPException(409, f"pid {inst['pid']} on :{port} did "
                                         "not stop (not permitted?)")
            return JSONResponse({"stopped": inst["pid"], "port": port})
    raise HTTPException(404, f"no llama instance on port {port}")


# ---------------------------------------------------------------------------
# Prompt Lab: same-origin streaming relay to the proxy
# (the proxy sends no CORS headers, so the browser cannot call it directly)
# ---------------------------------------------------------------------------

def _auth_header(request: Request) -> dict:
    """What the relay sends the proxy: the browser's own Authorization if
    it set one (a stack started with --api-key), else, once the proxy
    demands tokens, the dashboard's internal key — so the Chat tab and
    Prompt Lab keep working without the user pasting a token into them."""
    a = request.headers.get("authorization")
    if a:
        return {"Authorization": a}
    # the account is named so the usage tally can count it and so its own
    # cloud models (cloud.py) are offered; the proxy believes this header
    # only beside the dashboard's own key
    who = _user(request).get("name") or ""
    if tokens.required() or who:
        return {"Authorization": f"Bearer {tokens.internal_key()}",
                **({"X-NeuralDeck-User": who} if who else {})}
    return {}


# ---------------------------------------------------------------------------
# Proxy auth tokens (Settings → Proxy Auth Tokens)
# ---------------------------------------------------------------------------

def _tokens_payload() -> dict:
    return {"required": tokens.required(), "tokens": tokens.list_tokens(),
            "file": str(tokens.FILE), "proxy_port": config.PROXY_PORT}


# Remote servers: other OpenAI-compatible machines the proxy routes to.
# The proxy re-reads the list when it changes; nothing restarts.

def _remotes_payload() -> dict:
    return {"servers": remotes.public(), "file": str(remotes.FILE),
            "proxy_port": config.PROXY_PORT, "max": remotes.MAX_SERVERS}


async def _remotes_do(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except remotes.RemoteError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {remotes.FILE}: {e}")


@app.get("/api/remotes")
async def remotes_list():
    return _remotes_payload()


@app.post("/api/remotes/test")
async def remotes_test(body: dict):
    """Ask an address what it serves, before (or without) saving it. With
    an id and no key, the saved server's key is used."""
    key = body.get("api_key")
    if not key and body.get("id"):
        row = next((r for r in remotes.load() if r["id"] == body["id"]), None)
        key = (row or {}).get("api_key") or ""
    return await _remotes_do(remotes.test, body.get("url"), key or "")


@app.post("/api/remotes")
async def remotes_add(body: dict):
    row = await _remotes_do(remotes.add, body.get("name"), body.get("url"),
                            body.get("api_key") or "", body.get("enabled", True))
    await _remotes_do(remotes.check, row["id"])
    return {**_remotes_payload(), "saved": row["id"]}


@app.put("/api/remotes/{sid}")
async def remotes_update(sid: str, body: dict):
    fields = {k: body[k] for k in ("name", "url", "api_key", "enabled") if k in body}
    await _remotes_do(remotes.update, sid, fields)
    await _remotes_do(remotes.check, sid)
    return {**_remotes_payload(), "saved": sid}


@app.post("/api/remotes/{sid}/check")
async def remotes_check(sid: str):
    await _remotes_do(remotes.check, sid)
    return _remotes_payload()


@app.delete("/api/remotes/{sid}")
async def remotes_delete(sid: str):
    await _remotes_do(remotes.remove, sid)
    return _remotes_payload()


# Routing: names the proxy answers to that stand for a model (routing.py).
# The proxy re-reads the file when it changes.

def _routing_models() -> list:
    """Model names worth offering as a target: serving, remote, on disk."""
    names = [i.get("alias") for i in procs.llama_instances() + remotes.cached()]
    names += [m["name"] for m in models.discover()]
    seen, out = set(), []
    for n in names:
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _routing_payload() -> dict:
    serving = [routing.norm(i.get("alias")) for i in procs.llama_instances() + remotes.cached()]
    live = lambda t: routing.norm(t) in serving or any(x.startswith(routing.norm(t) + "-") for x in serving)
    data = routing.load()
    data = {**data, "autoload": {**data["autoload"], "log": list(_autoload_log)}}
    return {**data,
            "aliases": [{**a, "answering": next((t for t in a["targets"] if live(t)), None)}
                        for a in data["aliases"]],
            "models": _routing_models(), "file": str(routing.FILE)}


async def _routing_do(fn, *args, **kw):
    try:
        await asyncio.to_thread(fn, *args, **kw)
    except routing.RoutingError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not write {routing.FILE}: {e}")
    return await asyncio.to_thread(_routing_payload)


@app.get("/api/routing")
async def routing_get():
    return await asyncio.to_thread(_routing_payload)


@app.post("/api/routing/aliases")
async def routing_alias_set(body: dict):
    return await _routing_do(routing.set_alias, body.get("name"), body.get("targets"), body.get("old"))


@app.delete("/api/routing/aliases/{name}")
async def routing_alias_remove(name: str):
    return await _routing_do(routing.remove_alias, name)


@app.post("/api/routing/routers")
async def routing_router_set(body: dict):
    return await _routing_do(routing.set_router, body.get("name"), body.get("default"),
                             body.get("rules"), body.get("old"))


@app.delete("/api/routing/routers/{name}")
async def routing_router_remove(name: str):
    return await _routing_do(routing.remove_router, name)


@app.post("/api/routing/autoload")
async def routing_autoload_set(body: dict):
    return await _routing_do(routing.set_autoload, body.get("enabled"), body.get("evict"),
                             body.get("timeout"), body.get("pinned"), body.get("mcp_manage"),
                             body.get("list_unloaded"))


# Load on request. The proxy calls this when a request names a model that
# is not being served; one at a time, since the launcher takes one launch
# and making room for two at once would stop more than either needs.
_autoload_lock = asyncio.Lock()
_autoload_log = deque(maxlen=20)          # shown in Settings → Routing


def _autoload_note(text: str) -> None:
    _autoload_log.append({"ts": int(time.time()), "text": text})
    print(f"[autoload] {text}", flush=True)


def _autoload_model(name: str):
    """The model on disk a requested name means: an exact match, else the
    only one whose name extends it (as the proxy matches served models)."""
    want = routing.norm(name)
    found = models.discover()
    exact = [m for m in found if routing.norm(m["name"]) == want]
    if exact:
        return exact[0]
    longer = [m for m in found if routing.norm(m["name"]).startswith(want + "-")]
    return longer[0] if len(longer) == 1 else None


async def _instance_busy(inst: dict) -> bool:
    """Is it answering someone right now? Asked of llama-server's /slots;
    a server that cannot say is taken to be idle."""
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            r = await c.get(f"http://{procs.llama_probe_host()}:{inst['port']}/slots")
        return r.status_code == 200 and any(
            isinstance(x, dict) and x.get("is_processing") for x in r.json())
    except (httpx.HTTPError, ValueError, TypeError):
        return False


async def _autoload_victims(keep: str, recent: dict) -> list:
    """The models that may be stopped for room, least recently asked for
    first: not pinned, embedding, started outside the deck's ports, or
    mid-answer."""
    def started(inst):
        try:
            return psutil.Process(inst["pid"]).create_time()
        except (psutil.Error, KeyError, TypeError):
            return 0.0
    rows = []
    for inst in await asyncio.to_thread(procs.llama_instances):
        alias = inst.get("alias")
        if not alias or alias == keep or inst.get("embeddings") or not inst.get("pid") \
                or inst.get("port") not in config.LLAMA_PORTS or routing.is_pinned(alias):
            continue
        used = recent.get(alias)
        rows.append((max(used if isinstance(used, (int, float)) else 0.0,
                         await asyncio.to_thread(started, inst)), inst))
    return [inst for _, inst in sorted(rows, key=lambda r: r[0])
            if not await _instance_busy(inst)]


def _could_fit(model: dict, victims: list) -> bool:
    """Would stopping every one of them free enough? Stopping models for
    one that still cannot fit would cost them for nothing."""
    free, total, _ = sysinfo.model_room()
    if not total:
        return True
    freed = 0
    for inst in victims:
        m = models.by_name(inst.get("alias") or "")
        freed += (m or {}).get("vram_bytes") or 0
    return (model.get("vram_bytes") or 0) * 1.1 <= free + freed


async def _launcher_idle(deadline: float) -> bool:
    while _launcher.running or _launcher._claimed:
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.5)
    return True


@app.post("/api/internal/load")
async def internal_load(body: dict):
    name = body.get("model") if isinstance(body.get("model"), str) else ""
    recent = body.get("recent") if isinstance(body.get("recent"), dict) else {}
    cfg = routing.autoload()
    # manual: someone asked for this model by name (the MCP tools), where
    # otherwise a request merely mentioned it; that needs its own switch,
    # and stops other models only when told it may
    manual = bool(body.get("manual"))
    if manual:
        if not cfg["mcp_manage"]:
            raise HTTPException(403, "loading models over MCP is switched off (Settings → Routing)")
        cfg = {**cfg, "evict": bool(body.get("evict"))}
    elif not cfg["enabled"]:
        raise HTTPException(409, "load on request is off")
    model = await asyncio.to_thread(_autoload_model, name)
    if model is None:
        raise HTTPException(404, f"no model named '{name}' on this machine")
    deadline = time.monotonic() + cfg["timeout"]
    async with _autoload_lock:
        serving = lambda: any(i.get("alias") == model["name"] for i in procs.llama_instances())
        if not await _launcher_idle(deadline):
            raise HTTPException(504, "another launch did not finish in time")
        if await asyncio.to_thread(serving):         # loaded while this one waited
            return {"model": model["name"], "loaded": False, "stopped": []}
        eff = await asyncio.to_thread(modelprefs.resolve, model["name"], {}, model)
        spec = "auto" if eff["spec"] == "mtp" else eff["spec"]
        stopped = []
        while True:
            try:
                await _launcher.start(
                    model_name=model["name"], backend=eff["backend"],
                    ctx=int(eff["ctx"] or config.CTX_DEFAULT), slots=max(1, int(eff["slots"] or 1)),
                    thinking=eff["thinking"], spec=spec, replace=False, force=False)
                break
            except MemoryError as e:
                victims = await _autoload_victims(model["name"], recent) if cfg["evict"] else []
                fits = bool(victims) and await asyncio.to_thread(_could_fit, model, victims)
                victim = victims[0] if fits else None
                if victim is None:
                    why = ("make_room was not asked for" if manual and not cfg["evict"]
                           else "making room is switched off" if not cfg["evict"]
                           else "stopping every model that may be stopped would still not make enough room"
                           if victims else
                           "nothing may be stopped to make room: every other model is pinned, "
                           "an embedding server, or answering someone")
                    _autoload_note(f"{model['name']} not loaded: it does not fit, and {why}")
                    raise HTTPException(507, f"'{model['name']}' does not fit beside what is running ({e}); {why}")
                if not await asyncio.to_thread(procs.stop_pid, victim["pid"]):
                    raise HTTPException(500, f"could not stop {victim['alias']} to make room")
                stopped.append(victim["alias"])
                _autoload_note(f"stopped {victim['alias']} (least recently used) to make room for {model['name']}")
                await asyncio.sleep(2.0)             # the driver hands the memory back a moment later
            except (LookupError, FileNotFoundError, ValueError, RuntimeError) as e:
                _autoload_note(f"{model['name']} not loaded: {e}")
                raise HTTPException(409, f"could not load '{model['name']}': {e}")
        _autoload_note(f"loading {model['name']} " + ("(asked for over MCP)" if manual else "for a request")
                       + (f" (after stopping {', '.join(stopped)})" if stopped else ""))
        if not await _launcher_idle(deadline + 5):
            raise HTTPException(504, f"'{model['name']}' was not ready within {cfg['timeout']} seconds; it is still loading")
        if _launcher.returncode != 0:
            tail = " | ".join(_launcher.status()["lines"][-3:])
            _autoload_note(f"{model['name']} failed to load")
            raise HTTPException(502, f"'{model['name']}' failed to load: {tail}")
        _autoload_note(f"{model['name']} is ready")
        return {"model": model["name"], "loaded": True, "stopped": stopped}


@app.get("/api/internal/models")
async def internal_models():
    """What the MCP tools list: every model on disk, what is serving, and
    how much room is left."""
    def build():
        serving = {i.get("alias"): i for i in procs.llama_instances() if i.get("alias")}
        g = sysinfo.gpu()
        rows = [{"name": m["name"], "size_gb": round((m.get("vram_bytes") or 0) / 1024**3, 1),
                 "format": m.get("format"), "vision": bool(m.get("vision")),
                 "embedding": bool(m.get("embed")), "reasoning": bool(m.get("thinking")),
                 "tools": bool(m.get("tools")), "serving": m["name"] in serving,
                 "port": (serving.get(m["name"]) or {}).get("port"),
                 "backend": (serving.get(m["name"]) or {}).get("backend"),
                 "pinned": routing.is_pinned(m["name"])} for m in models.discover()]
        total, used = g.get("vram_total_bytes"), g.get("vram_used_bytes")
        return {"models": rows,
                "gpu_memory_gb": {"total": round(total / 1024**3, 1), "used": round((used or 0) / 1024**3, 1),
                                  "free": round((total - (used or 0)) / 1024**3, 1)} if total else None,
                "launching": _launcher.running,
                "launch_log": _launcher.status()["lines"][-3:] if _launcher.running else [],
                "manage": routing.autoload()["mcp_manage"]}
    return await asyncio.to_thread(build)


@app.post("/api/internal/unload")
async def internal_unload(body: dict):
    if not routing.autoload()["mcp_manage"]:
        raise HTTPException(403, "stopping models over MCP is switched off (Settings → Routing)")
    want = routing.norm(body.get("model") if isinstance(body.get("model"), str) else "")
    mine = [i for i in await asyncio.to_thread(procs.llama_instances)
            if i.get("alias") and i.get("pid") and i.get("port") in config.LLAMA_PORTS]
    hit = [i for i in mine if routing.norm(i["alias"]) == want] \
        or [i for i in mine if routing.norm(i["alias"]).startswith(want + "-")]
    if not want or len(hit) != 1:
        raise HTTPException(404, f"'{body.get('model')}' is not a model this dashboard is serving"
                                 + (f" (it could mean {', '.join(i['alias'] for i in hit)})" if hit else ""))
    inst = hit[0]
    if not body.get("force") and await _instance_busy(inst):
        raise HTTPException(409, f"{inst['alias']} is in the middle of an answer; pass force to stop it anyway")
    if not await asyncio.to_thread(procs.stop_pid, inst["pid"]):
        raise HTTPException(500, f"{inst['alias']} did not stop")
    _autoload_note(f"stopped {inst['alias']} (asked for over MCP)")
    return {"stopped": inst["alias"]}


@app.post("/api/routing/test")
async def routing_test(body: dict):
    """Which model a router would send a request to, without sending it."""
    payload = body.get("payload")
    if not isinstance(payload, dict):
        text = body.get("text") if isinstance(body.get("text"), str) else ""
        parts = [{"type": "text", "text": text}] + ([{"type": "image_url"}] if body.get("image") else [])
        payload = {"messages": [{"role": "user", "content": parts}],
                   **({"tools": [{"type": "function"}]} if body.get("tools") else {})}
    routed = routing.route(body.get("name"), payload)
    if routed is None:
        raise HTTPException(404, "no such router")
    f = routing.facts(payload)
    f.pop("text")
    return {"model": routed[0], "rule": routed[1], "alias_of": routing.alias_targets(routed[0]), "facts": f}


@app.get("/api/usage")
async def usage_get(days: int = 30):
    """Tokens read and written through the proxy, per caller and model."""
    return await asyncio.to_thread(usage.summary, min(400, max(1, days)))


# Fans and power mode: the board's embedded controller, through the
# ec_su_axb35 driver. Admin only; see fans.py.

async def _fans_do(fn, *args, **kw):
    try:
        await asyncio.to_thread(fn, *args, **kw)
    except fans.FanError as e:
        raise HTTPException(e.status, str(e))
    return await asyncio.to_thread(fans.status)


@app.get("/api/fans")
async def fans_status():
    return await asyncio.to_thread(fans.status)


@app.post("/api/fans/power")
async def fans_power(body: dict):
    return await _fans_do(fans.set_power, body.get("mode"))


@app.post("/api/fans/reset")
async def fans_reset():
    return await _fans_do(fans.reset)


@app.post("/api/fans/{fid}")
async def fans_set(fid: str, body: dict):
    return await _fans_do(fans.set_fan, fid, body.get("mode"), body.get("level"),
                          body.get("rampup"), body.get("rampdown"))


@app.get("/api/tokens")
async def tokens_list():
    return _tokens_payload()


@app.post("/api/tokens")
async def tokens_create(body: dict):
    name = str(body.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "give the token a name (what will use it)")
    try:
        row, secret = await asyncio.to_thread(tokens.create, name)
    except OSError as e:
        raise HTTPException(500, f"could not write {tokens.FILE}: {e}")
    return {**_tokens_payload(), "created": row, "token": secret}


@app.get("/api/tokens/{token_id}/secret")
async def tokens_secret(token_id: str):
    sec = await asyncio.to_thread(tokens.secret, token_id)
    if sec is None:
        raise HTTPException(404, "that token's secret is not on file — regenerate it to get one you can show")
    return {"token": sec}


@app.post("/api/tokens/{token_id}/regenerate")
async def tokens_regenerate(token_id: str):
    try:
        got = await asyncio.to_thread(tokens.regenerate, token_id)
    except OSError as e:
        raise HTTPException(500, f"could not write {tokens.FILE}: {e}")
    if got is None:
        raise HTTPException(404, "no such token")
    row, sec = got
    return {**_tokens_payload(), "created": row, "token": sec}


@app.delete("/api/tokens/{token_id}")
async def tokens_revoke(token_id: str):
    try:
        ok = await asyncio.to_thread(tokens.revoke, token_id)
    except OSError as e:
        raise HTTPException(500, f"could not write {tokens.FILE}: {e}")
    if not ok:
        raise HTTPException(404, "no such token")
    return _tokens_payload()


# ---------------------------------------------------------------------------
# Built-in chat tools: weather, web search, fetch a page, the clock. They
# run here so keys stay on the deck; tools_enabled is the master switch.
# ---------------------------------------------------------------------------

@app.get("/api/tools")
async def tools_list(request: Request):
    me = _user(request)
    return {"enabled": config.TOOLS_ENABLED,
            "tools": await asyncio.to_thread(tools.definitions, me) if config.TOOLS_ENABLED else [],
            "catalog": await asyncio.to_thread(tools.catalog, me),
            # tools that send, create, change or delete: a client asks the user before each call
            "confirm": tools.confirm_names()}


@app.post("/api/tools/run")
async def tools_run(body: dict, request: Request):
    if not config.TOOLS_ENABLED:
        raise HTTPException(403, "tool calls are turned off (Settings → Chat Tools)")
    name = str(body.get("name") or "")
    try:
        text = await asyncio.to_thread(tools.run, name, body.get("args"), _user(request))
    except tools.ToolError as e:
        return {"error": str(e)}
    return {"result": text}


@app.get("/api/images/progress")
async def images_progress(request: Request):
    """How far sd-server is through this account's image, with its latest
    latent preview, for the chat's generation animation."""
    jid = tools.IMAGE_JOBS.get(_chat_account(request))
    if not jid:
        return {"busy": False}
    try:
        r = await _px_client.get(f"{config.SD_URL.rstrip('/')}/sdcpp/v1/jobs/{jid}", timeout=3.0)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return {"busy": False}
    pv = d.get("preview") or {}
    step, steps = int(pv.get("step") or 0), int(pv.get("total_steps") or 0)
    return {"busy": d.get("status") in ("queued", "generating", "running"), "status": d.get("status"),
            "progress": (step / steps) if steps else 0.0, "step": step, "steps": steps,
            "image": pv.get("b64_json") or None}


_GEN_NAME = re.compile(r"^[\w.-]{1,80}$")
_GEN_INLINE = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".ogg",
               ".mp4", ".webm", ".mov"}


@app.get("/api/generated/{name}")
async def generated_file(name: str, request: Request):
    """An image or audio clip a tool made for the signed-in account."""
    if not _GEN_NAME.match(name) or name.startswith("."):
        raise HTTPException(404, "no such file")
    path = config.DATA_DIR / "generated" / _chat_account(request) / name
    if not path.is_file():
        raise HTTPException(404, "no such file")
    headers = {"Cache-Control": "private, max-age=86400", "Vary": "Cookie", "X-Content-Type-Options": "nosniff"}
    ext = path.suffix.lower()
    if ext not in _GEN_INLINE:
        # anything but a picture or a clip downloads under its own name; an
        # HTML or SVG file a tool wrote must never render on this origin
        public = re.sub(r"^\d{8}-\d{6}-[0-9a-f]{6}-?", "", name) or name
        headers["Content-Disposition"] = "attachment; filename=\"" + public.replace('"', "") + "\""
        if ext in (".html", ".htm", ".svg", ".xml", ".xhtml"):
            return FileResponse(str(path), headers=headers, media_type="application/octet-stream")
    return FileResponse(str(path), headers=headers)


# ---------------------------------------------------------------------------
# Saved chats: one store per account, so a user sees only their own history
# and finds it again from any browser.
# ---------------------------------------------------------------------------

def _chat_account(request: Request) -> str:
    return _user(request).get("name") or chats.LOCAL


def _proxy_headers() -> dict:
    """What the deck itself sends the proxy, with no browser in the loop."""
    return ({"Authorization": "Bearer " + tokens.internal_key()} if tokens.required() else {})


@app.get("/api/chats")
async def chats_list(request: Request):
    acct = _chat_account(request)
    return {"items": await asyncio.to_thread(chats.list_convs, acct)}


@app.put("/api/chats/{cid}")
async def chats_put(cid: str, request: Request):
    try:
        if int(request.headers.get("content-length") or 0) > chats.MAX_BYTES:
            raise HTTPException(413, f"this conversation is over {chats.MAX_BYTES // (1024 * 1024)} MB")
        conv = await request.json()
    except ValueError:
        raise HTTPException(400, "the body is not JSON")
    try:
        await asyncio.to_thread(chats.put, _chat_account(request), cid, conv)
    except chats.ChatError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not save the chat: {e}")
    return {"ok": True}


@app.delete("/api/chats/{cid}")
async def chats_delete(cid: str, request: Request):
    try:
        gone = await asyncio.to_thread(chats.delete, _chat_account(request), cid)
    except chats.ChatError as e:
        raise HTTPException(e.status, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not delete the chat: {e}")
    return {"ok": True, "deleted": gone}


@app.delete("/api/chats")
async def chats_clear(request: Request):
    try:
        n = await asyncio.to_thread(chats.clear, _chat_account(request))
    except chats.ChatError as e:
        raise HTTPException(e.status, str(e))
    return {"ok": True, "deleted": n}


@app.post("/api/chat")
async def chat_relay(request: Request):
    client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=5.0))
    upstream = client.build_request(
        "POST", config.PROXY_CHAT, content=await request.body(),
        headers={"Content-Type": "application/json", **_auth_header(request)})
    try:
        resp = await client.send(upstream, stream=True)
    except httpx.ConnectError:
        await client.aclose()
        raise HTTPException(502, f"proxy unreachable on :{config.PROXY_PORT} "
                                 "— start it from the Servers panel")
    except httpx.TimeoutException:
        await client.aclose()
        raise HTTPException(504, "proxy timed out")

    async def cleanup():
        await resp.aclose()
        await client.aclose()

    return StreamingResponse(
        resp.aiter_raw(), status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "text/event-stream"),
        headers={"Cache-Control": "no-cache"},
        background=BackgroundTask(cleanup))


# The chat tab reads per-model /props (capabilities, server defaults) and
# llama-server's built-in /tools through the proxy, which routes by model.
_PX_PATHS = {"props", "tools", "v1/models"}    # the list: for models that load on request
# built-in web tools can take a while; one client, like /api/chat's
_px_client = httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=5.0))


@app.get("/api/version")
async def version_get():
    """The code that is running here and in the proxy, and what is on disk
    (newer than what runs, after an update, until a restart)."""
    from . import BUILD, build_info
    proxy = None
    try:
        r = await _px_client.get(config.PROXY_CHAT.split("/v1/")[0] + "/health",
                                 timeout=httpx.Timeout(3.0, connect=1.0))
        proxy = r.json().get("version") or "older"       # a proxy from before versions
    except (httpx.HTTPError, ValueError):
        pass
    disk = await asyncio.to_thread(build_info)
    return {"version": BUILD["version"], "commit": BUILD["commit"],
            "on_disk": disk["version"], "proxy": proxy}


@app.api_route("/api/px/{path:path}", methods=["GET", "POST"])
async def proxy_passthrough(path: str, request: Request):
    if path not in _PX_PATHS:
        raise HTTPException(404, f"/api/px/{path} is not relayed")
    base = config.PROXY_CHAT.split("/v1/")[0]
    try:
        r = await _px_client.request(request.method, f"{base}/{path}",
                                     params=dict(request.query_params),
                                     content=await request.body() or None,
                                     headers={"Content-Type": "application/json",
                                              **_auth_header(request)})
    except httpx.HTTPError:
        raise HTTPException(502, f"proxy unreachable on :{config.PROXY_PORT}")
    return Response(r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type", "application/json"))


# MCP servers rarely send CORS headers, so the chat tab reaches them through
# here, as the llama.cpp web UI does through llama-server's /cors-proxy.
# Headers named x-mcp-h-<name> are sent upstream as <name>.
#
# This is not an open relay: the chat first registers its server list
# (POST /api/mcp/servers), and only those URLs are reachable. Both calls
# need the X-NeuralDeck header, so a page on another site cannot make them
# (the header forces a CORS preflight, which the deck does not answer).
_MCP_FWD = ("content-type", "accept", "authorization", "mcp-session-id",
            "mcp-protocol-version", "last-event-id")
_mcp_allowed: dict = {}          # account -> the MCP server URLs its chat registered
_own_addrs: tuple = (0.0, frozenset())


def _mcp_guard(request: Request) -> None:
    if request.headers.get("x-neuraldeck") != "chat":
        raise HTTPException(403, "missing X-NeuralDeck header")


def _mcp_key(request: Request) -> str:
    return _user(request).get("name") or chats.LOCAL


def _machine_addrs() -> frozenset:
    """This machine's own addresses, refreshed once a minute."""
    global _own_addrs
    if time.time() - _own_addrs[0] > 60:
        found = set()
        try:
            for addrs in psutil.net_if_addrs().values():
                for a in addrs:
                    if a.family in (socket.AF_INET, socket.AF_INET6):
                        found.add(a.address.split("%")[0])
        except Exception:
            pass
        _own_addrs = (time.time(), frozenset(found))
    return _own_addrs[1]


def _mcp_url_ok(u: str, admin: bool) -> bool:
    """Whether the relay may talk to this MCP server. A host elsewhere on the
    LAN is fine; the deck's own machine, loopback, link-local and the cloud
    metadata names are not, unless an admin asks, since an admin already
    holds everything the relay could reach."""
    try:
        p = urlsplit(u)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host:
        return False
    if host in ("metadata.google.internal",) or host.endswith(".internal") or host.startswith("169.254."):
        return False
    if admin:
        return True
    if host in ("localhost",) or host.endswith(".localhost"):
        return False
    try:
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    mine = _machine_addrs()
    for info in infos:
        a = ipaddress.ip_address(info[4][0])
        if (a.is_loopback or a.is_link_local or a.is_unspecified or a.is_multicast or a.is_reserved
                or str(a) in mine):
            return False
    return True


@app.post("/api/mcp/servers")
async def mcp_register(body: dict, request: Request):
    """The chat's current MCP server URLs; the relay serves only these,
    and only for the account that registered them."""
    _mcp_guard(request)
    urls = body.get("urls")
    if not isinstance(urls, list) or len(urls) > 64:
        raise HTTPException(400, "urls must be a list")
    admin = _user(request).get("role") == "admin"
    ok = [u for u in urls if isinstance(u, str) and re.match(r"https?://[^\s/]+", u)
          and await asyncio.to_thread(_mcp_url_ok, u, admin)]
    _mcp_allowed[_mcp_key(request)] = set(ok)
    return JSONResponse({"registered": len(ok), "refused": len(urls) - len(ok)})


@app.api_route("/api/mcp", methods=["GET", "POST", "DELETE"])
async def mcp_relay(url: str, request: Request):
    _mcp_guard(request)
    if url not in _mcp_allowed.get(_mcp_key(request), ()):
        raise HTTPException(403, "that URL is not a registered MCP server")
    hdrs = {k: v for k, v in request.headers.items() if k in _MCP_FWD}
    hdrs.update({k[8:]: v for k, v in request.headers.items() if k.startswith("x-mcp-h-")})
    hdrs["accept-encoding"] = "identity"   # the body is relayed raw
    client = httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=10.0))
    try:
        resp = await client.send(client.build_request(
            request.method, url, content=await request.body() or None, headers=hdrs), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise HTTPException(502, f"MCP server unreachable: {e}")

    async def cleanup():
        await resp.aclose()
        await client.aclose()

    out = {"Cache-Control": "no-cache"}
    if resp.headers.get("mcp-session-id"):
        out["mcp-session-id"] = resp.headers["mcp-session-id"]
    return StreamingResponse(resp.aiter_raw(), status_code=resp.status_code,
                             media_type=resp.headers.get("content-type", "application/json"),
                             headers=out, background=BackgroundTask(cleanup))


# ---------------------------------------------------------------------------
# Benchmarks
# ---------------------------------------------------------------------------

@app.post("/api/bench")
async def bench_add(body: dict):
    if not body.get("model"):
        raise HTTPException(400, "model required")
    rec = await asyncio.to_thread(
        lambda: bench.add_client_run(body, procs.llama_instances()))
    return JSONResponse({"saved": rec["id"]})


@app.get("/api/bench")
async def bench_list(limit: int = 1000):
    limit = min(bench.MAX_RECORDS * 2, max(1, limit))
    return JSONResponse({"runs": await asyncio.to_thread(bench.read, limit),
                         "baselines": await asyncio.to_thread(bench.baselines)})


@app.post("/api/bench/baseline")
async def bench_baseline(body: dict):
    """Mark one group of a model's runs as what the others are compared with."""
    group = None if body.get("clear") else {k: body.get(k) for k in ("backend", "spec", "power")}
    try:
        return {"baselines": await asyncio.to_thread(bench.set_baseline, body.get("model"), group)}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"could not save the baseline: {e}")


@app.post("/api/bench/delete")
async def bench_delete(body: dict):
    if not await asyncio.to_thread(bench.delete, body.get("id")):
        raise HTTPException(404, f"no benchmark record '{body.get('id')}'")
    return JSONResponse({"deleted": body.get("id")})


@app.post("/api/bench/clear")
async def bench_clear():
    await asyncio.to_thread(bench.clear)
    return JSONResponse({"cleared": True})


# ---------------------------------------------------------------------------
# Hugging Face downloader
# ---------------------------------------------------------------------------

download_queue: deque = deque()
download_recent: deque = deque(maxlen=12)
download_state = {"proc": None, "buffer": deque(maxlen=200), "repo": None,
                  "target": None, "total_bytes": 0, "started": None,
                  "id": None, "files": 0, "canceled": False,
                  "snapshot": False}
_dl_task = None


def _require_hf():
    try:
        from huggingface_hub import HfApi  # noqa: F401
    except Exception:
        raise HTTPException(
            501, "huggingface_hub is not installed — `pip install huggingface_hub` "
                 "to browse and download models from here")


def _hf_caps(tags, pipeline, repo_id, file_names=None, chat_template=None):
    """Capabilities from hub metadata: weaker than reading the GGUF, but
    good enough for browse-time icons."""
    t = {str(x).lower() for x in (tags or [])}
    p = (pipeline or "").lower()
    rid = (repo_id or "").lower()
    return {
        "vision": p in ("image-text-to-text", "visual-question-answering",
                        "video-text-to-text") or "vision" in t
                  or bool(file_names and any("mmproj" in f.lower() for f in file_names)),
        "embed": p in ("feature-extraction", "sentence-similarity")
                 or "embeddings" in t or "sentence-transformers" in t,
        "audio": p in ("audio-text-to-text", "automatic-speech-recognition",
                       "any-to-any") or "audio" in t,
        "thinking": "reasoning" in t or "thinking" in t
                    or bool(chat_template and "think" in str(chat_template).lower()),
        "mtp": "mtp" in rid,
    }


@app.get("/api/hf/search")
async def hf_search(q: str = "", limit: int = 25, sort: str = "trending",
                    format: str = "gguf"):
    """GGUF repos (for llama.cpp), or with format=hf safetensors repos that
    are not GGUF (for vLLM). Same response shape either way."""
    _require_hf()
    if format not in ("gguf", "hf"):
        raise HTTPException(400, "format must be gguf or hf")
    sort_key = {"trending": "trending_score", "downloads": "downloads",
                "likes": "likes"}.get(sort, "trending_score")

    def _search(key):
        from huggingface_hub import HfApi
        hf = format == "hf"
        # the hub cannot filter a tag out, so fetch extra and drop GGUF
        # repos (which often carry a safetensors tag too) here
        kwargs = dict(filter="safetensors" if hf else "gguf", sort=key,
                      limit=limit * 2 if hf else limit)
        if q:
            kwargs["search"] = q
        out = []
        for m in HfApi().list_models(**kwargs):
            if hf and "gguf" in {str(t).lower() for t in (m.tags or [])}:
                continue
            out.append({"id": m.id, "downloads": m.downloads, "likes": m.likes,
                        "updated": str(m.last_modified or "")[:10],
                        "caps": _hf_caps(m.tags, m.pipeline_tag, m.id)})
            if len(out) >= limit:
                break
        return out

    try:
        try:
            results = await asyncio.to_thread(_search, sort_key)
        except Exception:
            # older hub versions have no trending_score
            results = await asyncio.to_thread(_search, "downloads")
        return JSONResponse({"results": results})
    except Exception as e:
        raise HTTPException(502, f"HF search failed: {e}")


# A snapshot download skips these: other formats of the same weights (the
# original checkpoint, GGUF, ONNX, TF/Flax), and .bin checkpoints when
# safetensors are there to load instead.
SNAPSHOT_IGNORE = ("original/*", "*.pth", "*.pt", "*.gguf", "onnx/*", "*.onnx",
                   "*.h5", "*.msgpack")


def _snapshot_files(files: list) -> list:
    """The repo files a snapshot download fetches, from [{name, size}]."""
    import fnmatch
    has_st = any(f["name"].lower().endswith(".safetensors") for f in files)
    ignore = SNAPSHOT_IGNORE + (("*.bin",) if has_st else ())
    return [f for f in files
            if not any(fnmatch.fnmatch(f["name"], pat) for pat in ignore)]


def _hf_raw_json(repo: str, name: str, head: int = None) -> dict:
    """A small JSON file from a repo, straight from the hub (a Range
    request with `head`, for exl3's large quantization_config.json).
    {} on any failure — this only decorates a listing."""
    try:
        from huggingface_hub import get_token, hf_hub_url
        headers = {}
        token = get_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if head:
            headers["Range"] = f"bytes=0-{head - 1}"
        r = httpx.get(hf_hub_url(repo, name), headers=headers, timeout=6.0,
                      follow_redirects=True)
        if r.status_code not in (200, 206):
            return {}
        return models.parse_json(r.content, lenient=r.status_code == 206)
    except Exception:
        return {}


def _hf_repo_meta(repo: str, info, names: set) -> tuple:
    """(caps, quant) for a safetensors repo, from its config.json (and the
    quantization_config.json beside it when config.json does not say)."""
    cfg = getattr(info, "config", None) or {}
    if "config.json" in names:
        cfg = _hf_raw_json(repo, "config.json") or cfg
    qcfg = None
    if not isinstance(cfg.get("quantization_config"), dict) \
            and "quantization_config.json" in names:
        qcfg = _hf_raw_json(repo, "quantization_config.json", head=16384)
    caps = _hf_caps(info.tags, info.pipeline_tag, repo)
    caps["vision"] = caps["vision"] or bool(cfg.get("vision_config")) \
        or "preprocessor_config.json" in names
    caps["mtp"] = caps["mtp"] or models.hf_mtp(cfg)
    tok = cfg.get("tokenizer_config") if isinstance(cfg, dict) else None
    tpl = tok.get("chat_template") if isinstance(tok, dict) else None
    if isinstance(tpl, str) and models.template_thinking(tpl):
        caps["thinking"] = True
    return caps, models.hf_quant(cfg, qcfg)


@app.get("/api/hf/files")
async def hf_files(repo: str, format: str = "gguf"):
    _require_hf()
    if format not in ("gguf", "hf"):
        raise HTTPException(400, "format must be gguf or hf")

    def _hf_files():
        from huggingface_hub import HfApi
        info = HfApi().model_info(repo, files_metadata=True)
        files = [{"name": s.rfilename, "size": s.size or 0}
                 for s in info.siblings]
        caps, quant = _hf_repo_meta(repo, info, {f["name"] for f in files})
        return {"repo": repo, "files": files,
                "total_bytes": sum(f["size"] for f in files),
                # what a snapshot download actually fetches
                "download_bytes": sum(f["size"] for f in _snapshot_files(files)),
                "caps": caps, "quant": quant}

    if format == "hf":
        try:
            return JSONResponse(await asyncio.to_thread(_hf_files))
        except Exception as e:
            raise HTTPException(502, f"HF file listing failed: {e}")

    def _files():
        from huggingface_hub import HfApi
        info = HfApi().model_info(repo, files_metadata=True)
        files = [{"name": s.rfilename, "size": s.size or 0}
                 for s in info.siblings if s.rfilename.lower().endswith(".gguf")]
        gguf_meta = getattr(info, "gguf", None) or {}
        caps = _hf_caps(info.tags, info.pipeline_tag, repo,
                        file_names=[f["name"] for f in files],
                        chat_template=gguf_meta.get("chat_template")
                        if isinstance(gguf_meta, dict) else None)
        return files, caps

    try:
        files, caps = await asyncio.to_thread(_files)
        return JSONResponse({"repo": repo, "files": files, "caps": caps})
    except Exception as e:
        raise HTTPException(502, f"HF file listing failed: {e}")


# repo -> (fetched_at, card summary); cards change rarely and hovering a list
# would otherwise refetch the same README every time the pointer passes by
_card_cache: dict = {}
_CARD_TTL = 3600
_CARD_MAX = 256


# openers that describe the card, the repo or the quantisation rather than
# the model — a tooltip made of these tells the reader nothing
_CARD_FILLER = re.compile(
    r"^(summary description|see (our|the|here)|check out|join |using llama|"
    r"this (repo|repository) (contains|hosts|provides)|original model|"
    r"quantized by|made with|thanks to|support |\W*lm studio community|"
    r"for more (details|information)|please (refer|see|check|visit))", re.I)
_CARD_SECTIONS = re.compile(
    r"description|overview|introduction|summary|about|model details",
    re.I)


def _card_prose(para: str) -> Optional[str]:
    lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
    lines = [ln for ln in lines
             if not ln.startswith(("#", "|", ">", "---", "***", "- ", "* "))]
    prose = re.sub(r"[*_`]+", "", " ".join(lines))
    prose = re.sub(r"\s+", " ", prose).strip()
    if len(prose) < 40 or not re.search(r"[a-z]{3,} [a-z]{2,}", prose):
        return None
    # a row of links ("Try it · Guides · Blog") survives the markdown strip
    if _CARD_FILLER.match(prose) or len(re.findall(r"\s[·|•]\s", prose)) >= 2:
        return None
    return prose


def _card_summary(text: str, limit: int = 420) -> Optional[str]:
    """A paragraph of prose from a model card's markdown — no headings,
    badges, images, tables, code or HTML, which is most of a typical card.
    A Description/Overview-style section wins over whatever comes first."""
    text = re.sub(r"```.*?```", "", text or "", flags=re.S)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)          # images
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # links -> label
    sections, heading, body = [], "", []
    for ln in text.splitlines():
        if re.match(r"\s*#{1,6}\s", ln):
            sections.append((heading, "\n".join(body)))
            heading, body = ln.strip("# \t"), []
        else:
            body.append(ln)
    sections.append((heading, "\n".join(body)))
    ordered = ([sec for sec in sections if _CARD_SECTIONS.search(sec[0])]
               + sections)
    for _, sec in ordered:
        for para in re.split(r"\n\s*\n", sec):
            prose = _card_prose(para)
            if not prose:
                continue
            # "…with the following key features:" leads into a list the
            # tooltip doesn't show; end on the last full sentence instead
            if prose.endswith(":"):
                cut = prose.rfind(". ")
                if cut < 40:            # nothing but the lead-in: try the next
                    continue
                prose = prose[:cut + 1]
            if len(prose) > limit:
                prose = prose[:limit - 1].rsplit(" ", 1)[0] + "…"
            return prose
    return None


def _card_weak(summary: Optional[str]) -> bool:
    """True when a card's own summary is about packaging, not the model."""
    s = (summary or "").lower()
    return len(s) < 80 or bool(re.search(r"quanti[sz]|gguf|imatrix|llama\.cpp", s))


def _card(repo: str) -> dict:
    hit = _card_cache.get(repo)
    if hit and time.time() - hit[0] < _CARD_TTL:
        return hit[1]
    from huggingface_hub import ModelCard
    try:
        card = ModelCard.load(repo)
        data = card.data.to_dict() if card.data else {}
        out = {"repo": repo, "summary": _card_summary(card.text),
               "license": data.get("license"),
               "pipeline": data.get("pipeline_tag")}
        base = data.get("base_model")
        base = base[0] if isinstance(base, list) and base else base
        out["base_model"] = base if isinstance(base, str) and base != repo else None
    except Exception as e:                  # no README, gated, offline
        out = {"repo": repo, "summary": None, "base_model": None,
               "license": None, "pipeline": None,
               "error": type(e).__name__}
    if len(_card_cache) >= _CARD_MAX:
        _card_cache.pop(next(iter(_card_cache)))
    _card_cache[repo] = (time.time(), out)
    return out


@app.get("/api/hf/card")
async def hf_card(repo: str):
    """A short description from the repo's model card, for hover tooltips.
    GGUF repos are mostly "quantizations of X", so when a card is that
    boilerplate (or has nothing) the base model's summary comes along too."""
    _require_hf()
    out = dict(await asyncio.to_thread(_card, repo))
    out["summary_weak"] = _card_weak(out.get("summary"))
    if out.get("base_model") and out["summary_weak"]:
        base = await asyncio.to_thread(_card, out["base_model"])
        out["base_summary"] = base.get("summary")
    return JSONResponse(out)


def _download_folder_name(files: list) -> str:
    """Folder = the main gguf's name minus any shard suffix, so an mmproj
    lands beside its model and discovery pairs them."""
    # skip the projector and any MTP/draft head: "MTP/mtp-gemma-…" sorts
    # before the weights and would otherwise name the folder (and the model)
    main = next((f for f in files
                 if not models.HELPER_RE.search(os.path.basename(f))
                 and not models.DRAFT_RE.search(os.path.basename(f))), files[0])
    base = re.sub(r"-\d{5}-of-\d{5}", "", os.path.basename(main))
    return re.sub(r"\.gguf$", "", base, flags=re.I)


def _download_job(job: dict) -> int:
    """Fetch one job's files with huggingface_hub, which works the same on
    every platform (the `hf` CLI is not always on PATH on Windows).

    A snapshot job is a whole safetensors repo. It is fetched file by file,
    as snapshot_download would with the same exclusions, so cancel still
    stops after the current file, and the repo's own layout is kept (an HF
    folder is loaded as a whole, config.json at its top).
    """
    from huggingface_hub import hf_hub_download
    os.makedirs(job["target"], exist_ok=True)
    if job.get("snapshot"):
        from huggingface_hub import HfApi
        info = HfApi().model_info(job["repo"], files_metadata=True)
        wanted = _snapshot_files([{"name": s.rfilename, "size": s.size or 0}
                                  for s in info.siblings])
        job["files"] = [f["name"] for f in wanted]
        job["total_bytes"] = sum(f["size"] for f in wanted)
        download_state.update(total_bytes=job["total_bytes"],
                              files=len(job["files"]))
        download_state["buffer"].append(
            f"snapshot: {len(wanted)} file(s), "
            f"{job['total_bytes'] / 1024**3:.1f} GiB")
        for name in job["files"]:
            if download_state["canceled"]:
                download_state["buffer"].append("[canceled]")
                return 1
            download_state["buffer"].append(f"downloading {name}")
            hf_hub_download(repo_id=job["repo"], filename=name,
                            local_dir=job["target"])
            download_state["buffer"].append(f"done {name}")
        hfupdates.note_source(job["target"], job["repo"])
        return 0
    placed = set()
    for name in job["files"]:
        if download_state["canceled"]:
            download_state["buffer"].append("[canceled]")
            return 1
        download_state["buffer"].append(f"downloading {name}")
        local = hf_hub_download(repo_id=job["repo"], filename=name,
                                local_dir=job["target"])
        final = _flatten(local, job["target"], name, placed)
        download_state["buffer"].append(
            f"done {name}" + (f" -> {os.path.basename(final)}"
                              if os.path.basename(final) != os.path.basename(name)
                              else ""))
    if not job.get("shared"):
        hfupdates.note_source(job["target"], job["repo"])
    return 0


def _flatten(local: str, target: str, name: str, placed: set) -> str:
    """Move a file fetched from a repo subfolder up into the target folder.

    local_dir keeps the repo's layout, so "Q4_K_M/x.gguf" lands in
    target/Q4_K_M/, one level deeper than discovery looks. A clash with a
    file this same job already placed keeps both, prefixed by subfolder;
    a clash with a leftover from an earlier download is replaced.
    """
    sub = os.path.dirname(name.replace("\\", "/"))
    if not sub:
        placed.add(os.path.basename(name))
        return local
    base = os.path.basename(name)
    if base in placed:
        base = f"{sub.replace('/', '-')}-{base}"
    dest = os.path.join(target, base)
    os.replace(local, dest)
    placed.add(base)
    # drop the now-empty subfolders the download created
    d = os.path.dirname(local)
    for _ in sub.split("/"):
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)
    return dest


async def _dl_run_queue():
    """One job at a time: each saturates the link, and the progress figure
    walks a single target directory."""
    while download_queue:
        job = download_queue.popleft()
        download_state.update(id=job["id"], repo=job["repo"], target=job["target"],
                              total_bytes=job["total_bytes"], files=len(job["files"]),
                              started=time.time(), canceled=False, proc="running",
                              snapshot=bool(job.get("snapshot")))
        download_state["buffer"].clear()
        download_state["buffer"].append(
            f"[snapshot of {job['repo']} -> {job['target']}]" if job.get("snapshot")
            else f"[{len(job['files'])} file(s) from {job['repo']} -> {job['target']}]")
        rc = 0
        try:
            rc = await asyncio.to_thread(_download_job, job)
        except Exception as e:
            download_state["buffer"].append(f"[failed: {e}]")
            rc = 1
        download_state["proc"] = None
        download_state["returncode"] = rc
        download_state["buffer"].append(f"[finished, exit {rc}]")
        download_recent.append({"id": job["id"], "repo": job["repo"],
                                "target": job["target"], "rc": rc,
                                "snapshot": bool(job.get("snapshot")),
                                "ts": time.time()})


@app.post("/api/hf/download")
async def hf_download(body: dict):
    global _dl_task
    _require_hf()
    repo, files = body.get("repo"), body.get("files") or []
    snapshot = bool(body.get("snapshot"))
    if not repo or not (files or snapshot):
        raise HTTPException(400, "repo and files (or snapshot) are required")
    if snapshot:
        # the repo's name part, as the folder discovery will list it by
        folder = re.sub(r"[^\w.-]", "_", str(repo).rstrip("/").split("/")[-1])
        if folder in ("", ".", ".."):
            raise HTTPException(400, f"cannot name a folder after '{repo}'")
        files = []
    else:
        folder = _download_folder_name(files)
    try:
        total = int(body.get("total_bytes") or 0)
    except (TypeError, ValueError):
        total = 0
    target, shared = os.path.join(config.MODELS_DOWNLOAD_DIR, folder), False
    if body.get("into"):
        # an update: back into the folder the model is in, which must be one
        # a model on this machine really lives in
        into = os.path.realpath(str(body["into"]))
        found = await asyncio.to_thread(models.discover)
        homes = {os.path.realpath(m["path"] if os.path.isdir(m["path"]) else os.path.dirname(m["path"]))
                 for m in found}
        if into not in homes:
            raise HTTPException(400, "that is not a folder a model here is in")
        target, shared = into, into in {os.path.realpath(m["root"]) for m in found}
    job = {"id": f"{int(time.time() * 1000)}-{os.urandom(3).hex()}",
           "repo": repo, "files": files, "snapshot": snapshot,
           "total_bytes": total, "target": target, "shared": shared}
    download_queue.append(job)
    if _dl_task is None or _dl_task.done():
        _dl_task = asyncio.create_task(_dl_run_queue())
    return JSONResponse({"queued": job["id"], "repo": repo,
                         "target": job["target"], "position": len(download_queue)})


# ---------------------------------------------------------------------------
# Abliteration: Heretic run on a model (abliterate.py)
# ---------------------------------------------------------------------------

async def _abl(fn, *args, **kw):
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except abliterate.AblError as e:
        raise HTTPException(e.status, e.detail)


def _abl_sources() -> list:
    """What Heretic can work on here: models kept as safetensors."""
    return [{"name": m["name"], "path": m["path"], "size_gb": round((m.get("vram_bytes") or 0) / 1024**3, 1),
             "arch": m.get("arch")} for m in models.discover() if m.get("format") == "hf"]


@app.get("/api/abliterate")
async def abliterate_status():
    def build():
        free, total, what = sysinfo.model_room()
        return {**abliterate.status(), "sources": _abl_sources(),
                "room_gb": round(free / 1024**3, 1) if total else None, "room_of": what}
    return await asyncio.to_thread(build)


@app.post("/api/abliterate/jobs")
async def abliterate_start(body: dict):
    """{"model": folder or owner/name, "trials", "quantization", "device", "name", "force"}."""
    model = str(body.get("model") or "").strip()
    local = next((m for m in await asyncio.to_thread(_abl_sources) if model in (m["path"], m["name"])), None)
    if local:
        model = local["path"]
    elif os.path.isabs(model):
        raise HTTPException(400, "that is not one of the safetensors models in the model folders")
    if local and not body.get("force"):
        # Heretic loads the weights whole, beside whatever is serving
        free, total, what = await asyncio.to_thread(sysinfo.model_room)
        if body.get("device") == "cpu":
            free, total, what = psutil.virtual_memory().available - sysinfo.RAM_RESERVE, 1, "RAM"
        need = local["size_gb"] * (0.4 if body.get("quantization") == "bnb_4bit" else 1.15)
        if total and need > free / 1024**3:
            raise HTTPException(507, f"'{local['name']}' needs about {need:.0f} GiB to work on and only "
                                     f"{free / 1024**3:.0f} GiB of {what} is free: stop a model first")
    return await _abl(abliterate.start, model, body.get("trials", 100),
                      body.get("quantization") or "none", body.get("name"),
                      body.get("device") or "gpu")


@app.get("/api/abliterate/jobs/{job_id}")
async def abliterate_job(job_id: str):
    return await _abl(abliterate.get, job_id)


@app.post("/api/abliterate/jobs/{job_id}/{action}")
async def abliterate_act(job_id: str, action: str, body: dict = None):
    if action == "stop":
        return await _abl(abliterate.stop, job_id)
    if action == "resume":
        return await _abl(abliterate.resume, job_id)
    if action == "save":
        return await _abl(abliterate.save, job_id, (body or {}).get("trial"))
    raise HTTPException(404, "no such action")


@app.delete("/api/abliterate/jobs/{job_id}")
async def abliterate_delete(job_id: str):
    await _abl(abliterate.delete, job_id)
    return {"ok": True}


UPDATES_FILE = config.DATA_DIR / "model_updates.json"
UPDATES_EVERY = 24 * 3600
_updates_lock = asyncio.Lock()


def _updates_run(token) -> list:
    found = models.discover()
    rows = hfupdates.check(found, {m["root"] for m in found}, token)
    kinds = {(m["path"] if os.path.isdir(m["path"]) else os.path.dirname(m["path"])): m.get("format")
             for m in found}
    order = {"update": 0, "current": 1, "unknown": 2}
    return sorted(({**r, "format": kinds.get(r["folder"], "gguf")} for r in rows),
                  key=lambda r: (order[r["state"]], r["name"].lower()))


def _updates_last() -> dict:
    """The last check's result: {"checked_at", "models"}, or {} before any."""
    try:
        data = json.loads(UPDATES_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("models"), list) else {}
    except (OSError, ValueError):
        return {}


def _updates_keep(rows: list) -> dict:
    data = {"checked_at": int(time.time()), "models": rows}
    try:
        tmp = UPDATES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, UPDATES_FILE)
    except OSError as e:
        print(f"[updates] could not write {UPDATES_FILE}: {e}", flush=True)
    return data


def _updates_token():
    """For the daily check, which no one is signed in for: a Hugging Face
    token an administrator saved, so gated repositories can be read."""
    for u in users.list_users():
        if u.get("role") == "admin":
            hf = users.hf_token(u.get("name") or "")
            if hf and hf.get("token"):
                return hf["token"]
    return None


async def _updates_loop():
    """Once a day (Settings → Models), and soon after a start when the last
    check is older than that."""
    await asyncio.sleep(120)
    while True:
        try:
            due = (_updates_last().get("checked_at") or 0) + UPDATES_EVERY - time.time()
            if config.MODEL_UPDATE_CHECK and due <= 0:
                try:
                    from huggingface_hub import HfApi  # noqa: F401
                except Exception:
                    due = UPDATES_EVERY                    # nothing to ask with
                else:
                    async with _updates_lock:
                        rows = await asyncio.to_thread(
                            lambda: _updates_run(_updates_token()))
                        await asyncio.to_thread(_updates_keep, rows)
                    n = sum(r["state"] == "update" for r in rows)
                    print(f"[updates] daily check: {n} of {len(rows)} models have newer files", flush=True)
                    due = UPDATES_EVERY
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[updates] daily check failed: {type(e).__name__}: {e}", flush=True)
            due = 3600                                     # try again in an hour
        await asyncio.sleep(min(max(due, 60), 3600))       # short naps: the switch may change


@app.post("/api/hf/updates")
async def hf_updates(request: Request):
    """Compare every downloaded model with its repository on Hugging Face,
    now. It sends the names of the models here. The same check also runs
    once a day when that is switched on."""
    _require_hf()
    hf = await asyncio.to_thread(users.hf_token, _user(request).get("name") or "")
    try:
        async with _updates_lock:
            rows = await asyncio.to_thread(_updates_run, hf["token"] if hf else None)
            data = await asyncio.to_thread(_updates_keep, rows)
    except Exception as e:
        raise HTTPException(502, f"the check did not finish: {type(e).__name__}: {e}")
    return {**data, "daily": config.MODEL_UPDATE_CHECK}


@app.get("/api/hf/updates")
async def hf_updates_last():
    """What the last check found, without asking Hugging Face again."""
    data = await asyncio.to_thread(_updates_last)
    return {"checked_at": data.get("checked_at"), "models": data.get("models") or [],
            "daily": config.MODEL_UPDATE_CHECK}


def _dir_bytes(path) -> int:
    done = 0
    if path:
        for root, _, names in os.walk(path):
            for n in names:
                try:
                    done += os.path.getsize(os.path.join(root, n))
                except OSError:
                    pass
    return done


@app.get("/api/hf/status")
async def hf_status():
    done = await asyncio.to_thread(_dir_bytes, download_state["target"])
    return JSONResponse({
        "active": download_state["proc"] is not None,
        "returncode": download_state.get("returncode"),
        "repo": download_state["repo"], "target": download_state["target"],
        "done_bytes": done, "total_bytes": download_state["total_bytes"],
        "elapsed": round(time.time() - download_state["started"], 1)
        if download_state["started"] else None,
        "lines": list(download_state["buffer"])[-12:],
        "id": download_state["id"],
        "snapshot": bool(download_state.get("snapshot")),
        "queue": [{"id": j["id"], "repo": j["repo"], "files": len(j["files"]),
                   "total_bytes": j["total_bytes"],
                   "snapshot": bool(j.get("snapshot")),
                   "name": os.path.basename(j["target"])} for j in download_queue],
        "recent": [{**r, "name": os.path.basename(r["target"])}
                   for r in list(download_recent)[-6:]],
    })


@app.post("/api/hf/cancel")
async def hf_cancel(body: dict = None):
    """Cancel: a queued job is dropped outright, the running one stops after
    the file it is on (hf_hub_download has no mid-file abort)."""
    job_id = (body or {}).get("id")
    if job_id:
        for j in list(download_queue):
            if j["id"] == job_id:
                download_queue.remove(j)
                return JSONResponse({"dequeued": job_id})
    if download_state["proc"] is None:
        raise HTTPException(404, "no download in progress")
    # a stale id (a job that already finished) must not cancel whatever
    # happens to be running now
    if job_id and job_id != download_state["id"]:
        raise HTTPException(404, f"no queued or running download '{job_id}'")
    download_state["canceled"] = True
    return JSONResponse({"canceling": True})


# ---------------------------------------------------------------------------
# Everything that isn't the deck's own goes to the proxy, so one public URL
# (one ngrok endpoint) serves both: /api/... and the pages here, /v1/...
# and the rest there. The proxy checks its own tokens, so the caller's
# Authorization passes through untouched and nothing is added to it.
# Registered last, so every deck route matches first.
# ---------------------------------------------------------------------------

_DECK_EXACT = {"/", "/favicon.ico", "/sw.js"}
_DECK_PREFIXES = ("/api/", "/login", "/static/")
# hop-by-hop, or set again by httpx / the server
_RELAY_DROP_REQ = {"host", "content-length", "cookie", "connection", "keep-alive",
                   "transfer-encoding", "te", "upgrade", "proxy-authorization",
                   "proxy-connection", "trailer"}
_RELAY_DROP_RESP = {"content-length", "connection", "keep-alive", "transfer-encoding",
                    "te", "upgrade", "trailer"}
_relay_client = httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=5.0))


def _deck_path(path: str) -> bool:
    return path in _DECK_EXACT or path.startswith(_DECK_PREFIXES) or path == "/api"


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
               include_in_schema=False)
async def proxy_relay(path: str, request: Request):
    if _deck_path(request.url.path):
        raise HTTPException(404, "not found")
    base = config.PROXY_CHAT.split("/v1/")[0]
    url = base + request.url.path + (("?" + request.url.query) if request.url.query else "")
    headers = [(k, v) for k, v in request.headers.items() if k.lower() not in _RELAY_DROP_REQ]
    upstream = _relay_client.build_request(request.method, url, headers=headers,
                                           content=request.stream())
    try:
        resp = await _relay_client.send(upstream, stream=True)
    except httpx.ConnectError:
        return _api_error(502, f"proxy unreachable on :{config.PROXY_PORT}")
    except httpx.TimeoutException:
        return _api_error(504, "proxy timed out")
    out = {k: v for k, v in resp.headers.multi_items() if k.lower() not in _RELAY_DROP_RESP}
    return StreamingResponse(resp.aiter_raw(), status_code=resp.status_code, headers=out,
                             background=BackgroundTask(resp.aclose))


def main():
    import uvicorn
    _serving["port"] = config.DECK_PORT
    # Cap graceful shutdown: an open SSE stream (a dashboard tab left open)
    # must not hold the process half-dead through a restart.
    global _server
    _server = uvicorn.Server(uvicorn.Config(
        app, host=config.DECK_HOST, port=config.DECK_PORT,
        log_level="warning", timeout_graceful_shutdown=3))
    try:
        _server.run()
    except KeyboardInterrupt:
        # uvicorn re-raises the captured Ctrl+C once it has shut down
        # cleanly; the shutdown already happened, so there is nothing to say
        pass


if __name__ == "__main__":
    main()
