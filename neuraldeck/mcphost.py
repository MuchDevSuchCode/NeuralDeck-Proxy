"""MCP servers the deck runs for the chat: Playwright, GitHub and Context7.

The deck is the MCP client. It connects to each server itself (Streamable
HTTP, or a process it starts and talks to over stdio), and offers a
chosen set of that server's tools beside the built-in ones, so they work
from the dashboard, the phone app and anywhere else the deck's tools do.
Nothing is configured in a browser, and each account gets its own
connection where the server holds something personal:

  browser    Microsoft's Playwright MCP in a Docker container: one browser
             per account, with a profile of its own that keeps its sign-ins
  github     GitHub's hosted MCP server, with the account's own token
  context7   Context7's hosted server: current library documentation

Only the tools named in each server's ``tools`` list are offered or run,
whatever else the server has. Tool lists are read from the server once
and remembered (``mcp_tools.json``), so offering them costs nothing.
"""

import base64
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time

import httpx

from . import config, connections
from .tools import ToolError, _account, _check_public, _generated

PROTOCOL = "2025-06-18"
CLIENT = {"name": "NeuralDeck", "version": "1.0"}
CACHE = config.DATA_DIR / "mcp_tools-2.json"
CACHE_TTL = 7 * 86400
IDLE_STDIO = 600                 # a browser nobody has used for ten minutes is closed
MAX_TEXT = 24000                 # of one tool result; a page snapshot can be far longer
PLAYWRIGHT_IMAGE = "mcr.microsoft.com/playwright/mcp:v0.0.87"
_lock = threading.Lock()
_sessions: dict = {}             # (server, account) -> session
_gates: dict = {}
_cache: dict = {}
_cache_loaded = False
_probe: dict = {}


class McpError(Exception):
    pass


# ── transports ──────────────────────────────────────────────────────────────

class _Http:
    """One Streamable HTTP connection. A server may answer a POST with JSON
    or with an event stream that carries the answer; both are read."""

    def __init__(self, url: str, headers: dict):
        self.url, self.headers = url, dict(headers)
        self.sid, self.ready, self.used = None, False, time.time()
        self.lock = threading.Lock()
        self.n = 0

    def alive(self) -> bool:
        return True

    def close(self) -> None:
        pass

    def _post(self, payload: dict, timeout: float):
        h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json",
             "User-Agent": "NeuralDeck/1.0", **self.headers}
        if self.ready:
            h["MCP-Protocol-Version"] = PROTOCOL
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0), follow_redirects=False) as c:
            r = c.post(self.url, json=payload, headers=h)
        if r.status_code in (401, 403):
            raise McpError("the server refused the key (HTTP %d)" % r.status_code)
        if r.status_code == 429:
            raise McpError("the server is rate-limiting; try again in a minute")
        if r.status_code == 404 and self.sid:
            self.sid, self.ready = None, False
            raise McpError("the session expired")
        if r.status_code not in (200, 202):
            raise McpError(f"the server answered HTTP {r.status_code}: {r.text[:200]}")
        if r.headers.get("mcp-session-id"):
            self.sid = r.headers["mcp-session-id"]
        if "id" not in payload:
            return None
        if "text/event-stream" in r.headers.get("content-type", ""):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    try:
                        msg = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == payload["id"]:
                        return msg
            raise McpError("the server's stream ended without an answer")
        try:
            return r.json()
        except ValueError:
            raise McpError("the server's answer was not JSON")

    def request(self, method: str, params: dict, timeout: float = 60.0) -> dict:
        with self.lock:
            self.used = time.time()
            if not self.ready:
                self.n += 1
                _result(self._post({"jsonrpc": "2.0", "id": self.n, "method": "initialize", "params": {
                    "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": CLIENT}}, 30.0))
                self.ready = True
                self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 15.0)
            self.n += 1
            return _result(self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, timeout))


class _Stdio:
    """A server the deck started, spoken to over its stdin and stdout: one
    JSON message a line."""

    def __init__(self, argv: list, on_close=None):
        self.argv, self.on_close = argv, on_close
        self.used = time.time()
        self.lock = threading.Lock()
        self.waiting: dict = {}
        self.n = 0
        self.errs: list = []
        try:
            self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError as e:
            raise McpError(f"could not start the server: {e}")
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._err, daemon=True).start()
        try:
            self._call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {"roots": {}},
                                      "clientInfo": CLIENT}, 90.0)
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except McpError:
            self.close()
            raise

    def alive(self) -> bool:
        return self.p.poll() is None

    def close(self) -> None:
        try:
            if self.p.poll() is None:
                self.p.terminate()
                try:
                    self.p.wait(5)
                except subprocess.TimeoutExpired:
                    self.p.kill()
        except OSError:
            pass
        if self.on_close:
            try:
                self.on_close()
            except Exception:
                pass

    def _err(self) -> None:
        for line in self.p.stderr:
            self.errs = (self.errs + [line.rstrip()])[-20:]

    def _read(self) -> None:
        for line in self.p.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if "method" in msg and "id" in msg:
                # the server asking the client: there are no roots, and nothing else is supported
                if msg["method"] == "roots/list":
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {"roots": []}})
                elif msg["method"] == "ping":
                    self._send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
                else:
                    self._send({"jsonrpc": "2.0", "id": msg["id"],
                                "error": {"code": -32601, "message": "not supported"}})
            elif "id" in msg:
                q = self.waiting.get(msg["id"])
                if q is not None:
                    q.put(msg)
        for q in list(self.waiting.values()):
            q.put(None)

    def _send(self, msg: dict) -> None:
        try:
            with self.lock:
                self.p.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
                self.p.stdin.flush()
        except (OSError, ValueError):
            raise McpError("the server stopped" + self._why())

    def _why(self) -> str:
        tail = " ".join(self.errs[-3:]).strip()
        return f": {tail[-300:]}" if tail else ""

    def _call(self, method: str, params: dict, timeout: float) -> dict:
        with self.lock:
            self.n += 1
            mid = self.n
        q: "queue.Queue" = queue.Queue()
        self.waiting[mid] = q
        try:
            self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
            try:
                msg = q.get(timeout=timeout)
            except queue.Empty:
                raise McpError(f"no answer in {int(timeout)} s")
            if msg is None:
                raise McpError("the server stopped" + self._why())
            return _result(msg)
        finally:
            self.waiting.pop(mid, None)

    def request(self, method: str, params: dict, timeout: float = 60.0) -> dict:
        self.used = time.time()
        out = self._call(method, params, timeout)
        self.used = time.time()
        return out


def _result(msg) -> dict:
    if not isinstance(msg, dict):
        raise McpError("the server gave no answer")
    if msg.get("error"):
        e = msg["error"]
        raise McpError(str(e.get("message") if isinstance(e, dict) else e)[:400])
    return msg.get("result") or {}


# ── the servers ─────────────────────────────────────────────────────────────

def _docker():
    return shutil.which("docker")


def _image_ready() -> bool:
    """Whether the Playwright image is on this machine; a missing one is
    fetched in the background (about a gigabyte), once."""
    hit = _probe.get("image")
    if hit and time.time() - hit[0] < (3600 if hit[1] else 20):
        return hit[1]
    docker = _docker()
    ok = bool(docker) and subprocess.run([docker, "image", "inspect", PLAYWRIGHT_IMAGE],
                                         capture_output=True).returncode == 0
    _probe["image"] = (time.time(), ok)
    if docker and not ok and not _probe.get("pulling"):
        _probe["pulling"] = True

        def pull():
            subprocess.run([docker, "pull", "-q", PLAYWRIGHT_IMAGE], capture_output=True)
            _probe.pop("image", None)
            _probe["pulling"] = False
        threading.Thread(target=pull, daemon=True).start()
    return ok


def browser_profile(account: str):
    return config.DATA_DIR / "browser" / account


def _browser_argv(account: str, name: str) -> list:
    prof = browser_profile(account)
    prof.mkdir(parents=True, exist_ok=True, mode=0o700)
    uid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
    return [_docker(), "run", "-i", "--rm", "--init", "--name", name, "--network", "bridge",
            "--cpus", "2", "--memory", "2g", "--memory-swap", "2g", "--pids-limit", "768", "--shm-size=1g",
            "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "-u", uid,
            "-e", "HOME=/tmp", "-v", f"{prof}:/profile:rw", PLAYWRIGHT_IMAGE,
            "--user-data-dir", "/profile", "--output-dir", "/tmp/out", "--viewport-size", "1280x800",
            "--block-service-workers"]


SERVERS = {
    "browser": {
        "title": "Playwright MCP (Microsoft)", "per_account": True, "prefix": "",
        # the working set: enough to read a page, move through a site, fill a form and sign in.
        # Every tool costs prompt on each turn, so the rarely needed ones are left out.
        "tools": ["browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_find", "browser_click",
                  "browser_type", "browser_fill_form", "browser_select_option", "browser_press_key",
                  "browser_wait_for", "browser_take_screenshot"],
        "props": {"browser_take_screenshot": ["fullPage"], "browser_snapshot": [],
                  "browser_click": ["target", "element", "doubleClick"], "browser_find": ["text", "maxResults"]},
        "needs": "Docker on the deck, the Interactive Browser switch under Settings → Chat Tools, and the Playwright "
                 "image (about 1 GB; the deck fetches it by itself the first time)",
        "hint": " This is the user's own persistent browser on the deck: it stays open between calls and keeps its "
                "sign-ins. Each action answers with a snapshot of the page, whose [ref=…] values are the targets the other "
                "browser tools take.",
    },
    "github": {
        "title": "GitHub MCP (official)", "per_account": True, "prefix": "github_",
        "url": "https://api.githubcopilot.com/mcp/",
        "toolsets": "context,repos,issues,pull_requests,actions",
        "tools": ["get_me", "search_repositories", "search_code", "get_file_contents", "list_issues", "search_issues",
                  "issue_read", "issue_write", "add_issue_comment", "list_pull_requests", "search_pull_requests",
                  "pull_request_read", "actions_list", "actions_get", "get_job_logs"],
        "needs": "a GitHub token of your own under Lumen Settings → Connections",
        "hint": "",
    },
    "context7": {
        "title": "Context7", "per_account": False, "prefix": "",
        "url": "https://mcp.context7.com/mcp",
        "tools": ["resolve-library-id", "query-docs"],
        "needs": "the Library Docs switch under Settings → Chat Tools",
        "hint": "",
    },
}
# tools that change something outside the deck, or act with the account's sign-ins: a chat
# asks before each call, and a scheduled task (nobody there to ask) never gets them
CONFIRM = {"github_issue_write", "github_add_issue_comment"} | {
    t for t in SERVERS["browser"]["tools"] if t not in ("browser_snapshot", "browser_find", "browser_take_screenshot")}


def _public_name(server: str, tool: str) -> str:
    return SERVERS[server]["prefix"] + tool.replace("-", "_")


def _available(server: str, user) -> bool:
    """Whether this account can use the server right now."""
    name = (user or {}).get("name") or ""
    if server == "browser":
        return bool(getattr(config, "BROWSER_SESSIONS", True)) and bool(_docker()) and _image_ready()
    if server == "github":
        return bool(connections.token(name, "github"))
    if server == "context7":
        return bool(getattr(config, "CONTEXT7_ENABLED", True))
    return False


def _connect(server: str, user):
    name = (user or {}).get("name") or ""
    if server == "browser":
        acct = _account(user)
        cname = f"nd-browser-{re.sub(r'[^a-z0-9]+', '-', acct)}-{secrets.token_hex(3)}"
        docker = _docker()
        return _Stdio(_browser_argv(acct, cname),
                      on_close=lambda: subprocess.run([docker, "kill", cname], capture_output=True))
    if server == "github":
        tok = connections.token(name, "github")
        if not tok:
            raise ToolError("no GitHub token for this account: add one under Lumen Settings → Connections")
        return _Http(SERVERS[server]["url"], {"Authorization": "Bearer " + tok,
                                              "X-MCP-Toolsets": SERVERS[server]["toolsets"]})
    key = (getattr(config, "CONTEXT7_API_KEY", "") or "").strip()
    return _Http(SERVERS[server]["url"], {"Authorization": "Bearer " + key} if key else {})


def _session(server: str, user):
    key = (server, _account(user) if SERVERS[server]["per_account"] else "")
    with _lock:
        gate = _gates.setdefault(key, threading.Lock())
    with gate:                      # one account starting its browser does not hold up anyone else
        with _lock:
            s = _sessions.get(key)
        if s is not None and s.alive():
            # a token changed since: connect again with the new one
            if server != "github" or s.headers.get("Authorization") == "Bearer " + connections.token(
                    (user or {}).get("name") or "", "github"):
                return s
            s.close()
        s = _connect(server, user)
        with _lock:
            _sessions[key] = s
        _reaper()
        return s


def _drop(server: str, user) -> None:
    key = (server, _account(user) if SERVERS[server]["per_account"] else "")
    with _lock:
        s = _sessions.pop(key, None)
    if s is not None:
        s.close()


_reaping = False


def _reaper() -> None:
    """Close servers the deck started once nobody has used them for a while."""
    global _reaping
    if _reaping:
        return
    _reaping = True

    def loop():
        while True:
            time.sleep(30)
            with _lock:
                old = [(k, s) for k, s in _sessions.items()
                       if isinstance(s, _Stdio) and (not s.alive() or time.time() - s.used > IDLE_STDIO)]
                for k, _ in old:
                    _sessions.pop(k, None)
            for _, s in old:
                s.close()
    threading.Thread(target=loop, daemon=True).start()


def shutdown() -> None:
    with _lock:
        all_ = list(_sessions.values())
        _sessions.clear()
    for s in all_:
        s.close()


def forget_account(name: str) -> None:
    """Close a deleted account's connections (its browser profile is moved by profiles.retire)."""
    for server in SERVERS:
        if SERVERS[server]["per_account"]:
            _drop(server, {"name": name})


# ── what each server offers ─────────────────────────────────────────────────

def _load_cache() -> None:
    global _cache_loaded
    if _cache_loaded:
        return
    _cache_loaded = True
    try:
        d = json.loads(CACHE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            _cache.update(d)
    except (OSError, ValueError):
        pass


def _tools(server: str, user, wait: bool = False) -> list:
    """The server's tools as the deck offers them. Read from the server the
    first time (in the background unless wait), then from the cache."""
    with _lock:
        _load_cache()
        hit = _cache.get(server)
    fresh = hit and time.time() - hit.get("at", 0) < CACHE_TTL and hit.get("image", "") == _stamp(server)
    if fresh or (hit and not wait and _probe.get("listing:" + server)):
        return hit["tools"]

    def fetch():
        try:
            listed = _session(server, user).request("tools/list", {}, 60.0).get("tools") or []
            keep = []
            for t in listed:
                if t.get("name") in SERVERS[server]["tools"]:
                    keep.append({"name": t["name"], "description": _brief(str(t.get("description") or "")),
                                 "schema": _schema(t.get("inputSchema"),
                                                   (SERVERS[server].get("props") or {}).get(t["name"]))})
            if keep:
                with _lock:
                    _cache[server] = {"at": time.time(), "image": _stamp(server), "tools": keep}
                    tmp = CACHE.with_suffix(".tmp")
                    tmp.write_text(json.dumps(_cache), encoding="utf-8")
                    os.replace(tmp, CACHE)
            return keep
        except (McpError, ToolError, httpx.HTTPError, OSError):
            return None
        finally:
            _probe.pop("listing:" + server, None)

    if wait:
        got = fetch()
        return got if got is not None else (hit["tools"] if hit else [])
    if not _probe.get("listing:" + server):
        _probe["listing:" + server] = True
        threading.Thread(target=fetch, daemon=True).start()
    return hit["tools"] if hit else []


def _stamp(server: str) -> str:
    return PLAYWRIGHT_IMAGE if server == "browser" else ""


def _brief(text: str, cap: int = 480) -> str:
    """A description cut at a sentence: each one is sent to the model on every turn."""
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= cap:
        return text
    cut = text[:cap]
    return cut[:cut.rfind(". ") + 1] if ". " in cut[80:] else cut + "…"


def _schema(s, only=None) -> dict:
    """A tool's parameters, trimmed to what a chat model needs."""
    if not isinstance(s, dict) or s.get("type") != "object":
        return {"type": "object", "properties": {}}
    out = {"type": "object", "properties": {}}
    for k, v in (s.get("properties") or {}).items():
        if only is not None and k not in only and k not in (s.get("required") or []):
            continue
        if isinstance(v, dict):
            v = {a: b for a, b in v.items() if a not in ("$schema", "additionalProperties", "default", "title")}
            if isinstance(v.get("description"), str):
                v["description"] = _brief(v["description"], 200)
            out["properties"][k] = v
    if s.get("required"):
        out["required"] = list(s["required"])
    return out


def definitions(user=None) -> list:
    out = []
    for server, spec in SERVERS.items():
        if not _available(server, user):
            continue
        for t in _tools(server, user):
            out.append({"type": "function", "function": {
                "name": _public_name(server, t["name"]),
                "description": (t["description"] + (spec["hint"] if t["name"] == "browser_navigate" else "")).strip(),
                "parameters": t["schema"]}})
    return out


def catalog(user=None) -> list:
    """Every tool of every server, offered or not, with why not."""
    out = []
    for server, spec in SERVERS.items():
        ok = _available(server, user)
        known = {t["name"]: t for t in _tools(server, user)} if ok else {}
        with _lock:
            _load_cache()
            cached = {t["name"]: t for t in (_cache.get(server) or {}).get("tools", [])}
        for name in spec["tools"]:
            t = known.get(name) or cached.get(name)
            out.append({"name": _public_name(server, name),
                        "description": (t or {}).get("description") or f"{spec['title']}: {name}",
                        "offered": name in known, "needs": spec["needs"], "no_access": False})
    return out


def owner(name: str):
    """(server, the server's own tool name) for a public tool name, or None."""
    for server, spec in SERVERS.items():
        for t in spec["tools"]:
            if _public_name(server, t) == name:
                return server, t
    return None


# ── running a tool ──────────────────────────────────────────────────────────

_PAGE_URL = re.compile(r"^- Page URL: (\S+)", re.M)
_SNAP_LINK = re.compile(r"^(### Snapshot[^\n]*\n)?- \[Snapshot\]\([^)]*\)\s*$", re.M)


def _guard_browser(tool: str, args: dict) -> None:
    """The browser is for the public web: not the deck, the proxy or the LAN."""
    url = args.get("url")
    if tool in ("browser_navigate", "browser_tabs") and isinstance(url, str) and url.strip():
        if url.strip().lower() != "about:blank":
            args["url"] = _check_public(url.strip())


def _text(result: dict, user) -> str:
    parts = []
    for c in result.get("content") or []:
        if not isinstance(c, dict):
            continue
        if c.get("type") == "text":
            parts.append(str(c.get("text") or ""))
        elif c.get("type") == "image" and c.get("data"):
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(c.get("mimeType"), ".png")
            try:
                path, url = _generated(user, ext, "page")
                path.write_bytes(base64.b64decode(c["data"]))
                parts.append(f"[image saved: {url}]")
            except (OSError, ValueError):
                pass
        elif c.get("type") == "resource" and isinstance(c.get("resource"), dict):
            parts.append(str(c["resource"].get("text") or c["resource"].get("uri") or ""))
    text = "\n".join(p for p in parts if p).strip()
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + f"\n…[cut: {len(text) - MAX_TEXT} more characters]"
    return text


def run(name: str, args, user=None) -> str:
    own = owner(name)
    if own is None:
        raise ToolError(f"no tool called {name}")
    server, tool = own
    if not _available(server, user):
        raise ToolError(f"{name} is not available: it needs {SERVERS[server]['needs']}")
    args = dict(args) if isinstance(args, dict) else {}
    if server == "browser":
        _guard_browser(tool, args)
    timeout = 150.0 if server == "browser" else 60.0
    for attempt in (0, 1):
        try:
            res = _session(server, user).request("tools/call", {"name": tool, "arguments": args}, timeout)
            break
        except McpError as e:
            _drop(server, user)
            if attempt or "refused" in str(e) or "rate-limiting" in str(e):
                raise ToolError(f"{name} failed: {e}")
        except httpx.HTTPError as e:
            _drop(server, user)
            if attempt:
                raise ToolError(f"{name} failed: {e.__class__.__name__}")
    text = _text(res, user)
    if server == "browser" and not res.get("isError") and _SNAP_LINK.search(text):
        # an action's answer only links the page snapshot (a file in the container):
        # fetch it, so the model sees the page without spending a turn asking
        try:
            snap = _text(_session(server, user).request("tools/call", {"name": "browser_snapshot",
                                                                       "arguments": {}}, 60.0), user)
            at = snap.find("### Snapshot")
            text = _SNAP_LINK.sub("", text).rstrip() + "\n" + (snap[at:] if at >= 0 else snap)
            if len(text) > MAX_TEXT:
                text = text[:MAX_TEXT] + "\n…[cut: the page is longer; browser_find looks for text in it]"
        except McpError:
            pass
    if server == "browser":
        m = _PAGE_URL.search(text)
        if m and not m.group(1).startswith(("about:", "chrome-error:", "data:")):
            try:
                _check_public(m.group(1))
            except ToolError:
                # a link or a redirect led somewhere private: leave, and do not show it
                try:
                    _session(server, user).request("tools/call", {"name": "browser_navigate",
                                                                  "arguments": {"url": "about:blank"}}, 30.0)
                except McpError:
                    _drop(server, user)
                raise ToolError("the page led to a private or local address, which the browser may not open; "
                                "it was closed")
    if res.get("isError"):
        raise ToolError(text[:2000] or f"{name} failed")
    return text or "(done; the tool returned nothing)"


def browser_reset(user) -> None:
    """Close the account's browser and wipe its profile: every sign-in is gone."""
    _drop("browser", user)
    prof = browser_profile(_account(user))
    if prof.is_dir():
        shutil.rmtree(prof, ignore_errors=True)


def status(user) -> dict:
    """For the Connections page."""
    acct = _account(user)
    with _lock:
        s = _sessions.get(("browser", acct))
        open_ = bool(s is not None and s.alive())
    prof = browser_profile(acct)
    return {"browser": {"available": _available("browser", user), "open": open_,
                        "enabled": bool(getattr(config, "BROWSER_SESSIONS", True)), "docker": bool(_docker()),
                        "fetching": bool(_probe.get("pulling")),
                        "profile": prof.is_dir() and any(prof.iterdir())},
            "context7": {"available": _available("context7", user)}}
