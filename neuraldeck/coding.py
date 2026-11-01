"""Coding tools for the Chat tab: a workspace per account with git, package
installs, lint, format and tests, a regex tester, package documentation,
JSON and YAML helpers, diffs and patches, a SQLite scratch database and a
headless browser.

Everything that runs code runs in Docker. The **sandbox image** (built
from ``sandbox/Dockerfile``: Python 3.12, Node 24, git, ruff, black,
prettier, shellcheck, pytest) gets the project folder mounted at
``/work`` and the account's installed packages at ``/pkgs``, with no
network, a CPU and memory cap, a read-only root and a timeout. Only
``install_packages`` and git's clone, fetch, pull and push get a network,
and installs run with scripts disabled (wheels only for pip,
``--ignore-scripts`` for npm). The **browser image** (Playwright's) runs
with a network, since pages must load, and refuses private, loopback and
link-local addresses from inside the page as well.

Storage, in the data directory::

    workspace/<account>/<project>/    files, mounted read-write into runs
    workspace/<account>/.pkgs/        pip --target, mounted read-only
    workspace/<account>/.sql/         SQLite scratch databases

Containers run as the deck's own uid, so the files they make are plain
files of the deck's user on the host.
"""

import base64
import csv
import difflib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from . import config
from .tools import (ToolError, _account, _check_public, _client, _file_result, _fn, _generated,
                    _num)

ROOT = config.DATA_DIR / "workspace"
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
DEFAULT_PROJECT = "scratch"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".ruff_cache",
             ".mypy_cache", "dist", "build", ".next"}
MAX_READ = 60000
MAX_OUT = 12000
MAX_FILE = 8 * 1024 * 1024
MAX_PROJECT_ZIP = 200 * 1024 * 1024
MAX_DB = 256 * 1024 * 1024
TEXT_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml", ".toml", ".ini",
            ".cfg", ".md", ".rst", ".txt", ".csv", ".tsv", ".html", ".htm", ".css", ".scss", ".sh", ".bash",
            ".sql", ".xml", ".svg", ".env", ".gitignore", ".dockerfile", ".c", ".h", ".cpp", ".hpp", ".go",
            ".rs", ".java", ".kt", ".rb", ".php", ".lua", ".r", ".jl", ".swift", ".cs", ".vue", ".svelte"}


# ── docker ──────────────────────────────────────────────────────────────────

SANDBOX_DIR = Path(__file__).parent / "sandbox"
BROWSER_DIR = SANDBOX_DIR / "browser"
_build_lock = threading.Lock()


def _docker() -> str:
    d = shutil.which("docker")
    if not d:
        raise ToolError("Docker is not installed on the deck; this tool needs it")
    return d


def _image_tag(ctx: Path, name: str) -> str:
    """The image name carries a hash of its build context, so a changed
    Dockerfile builds a new image instead of running the old one."""
    import hashlib
    h = hashlib.sha256()
    for p in sorted(ctx.iterdir()):
        if p.is_file():
            h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    return f"{name}:{h.hexdigest()[:10]}"


def _image_ready(ctx: Path, name: str, build: bool, timeout: int = 1800) -> str:
    docker = _docker()
    tag = _image_tag(ctx, name)
    have = lambda: subprocess.run([docker, "image", "inspect", tag], capture_output=True).returncode == 0
    if have():
        return tag
    if not build:
        return ""
    with _build_lock:
        if have():
            return tag
        r = subprocess.run([docker, "build", "-q", "-t", tag, str(ctx)], capture_output=True, text=True,
                           timeout=timeout)
        if r.returncode != 0:
            raise ToolError(f"could not build the {name} image: " + (r.stderr or r.stdout)[-400:])
    return tag


def sandbox_image(build: bool = True) -> str:
    return _image_ready(SANDBOX_DIR, "neuraldeck-sandbox", build)


def browser_image(build: bool = True) -> str:
    return _image_ready(BROWSER_DIR, "neuraldeck-browser", build)


def _run(cmd: list, *, user=None, project: Path = None, net: bool = False, timeout: int = 60,
         stdin: str = None, image: str = None, memory: str = "1g", env: dict = None, workdir: str = "/work",
         mounts: list = None, extra: list = None, raw: bool = False) -> dict:
    """Run a command in a fresh sandbox container; stdout, stderr, exit code,
    seconds, and timed_out when it was killed."""
    docker = _docker()
    image = image or sandbox_image()
    name = "nd-sbx-" + secrets.token_hex(4)
    uid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "65534"
    args = [docker, "run", "--rm", "-i", "--name", name, "--network", "bridge" if net else "none",
            "--cpus", "2", "--memory", memory, "--memory-swap", memory, "--pids-limit", "512",
            "--read-only", "--tmpfs", "/tmp:rw,exec,size=1g", "--security-opt", "no-new-privileges",
            "--cap-drop", "ALL", "-u", uid, "-e", "HOME=/tmp", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-e", "PYTHONUNBUFFERED=1", "-e", "npm_config_cache=/tmp/npm", "-e", "NO_COLOR=1",
            "-e", "TERM=dumb", "-w", workdir]
    if project is not None:
        args += ["-v", f"{project}:/work:rw"]
    pk = _pkgs_dir(user) if user is not None else None
    if pk is not None and pk.is_dir():
        args += ["-v", f"{pk}:/pkgs:ro", "-e", "PYTHONPATH=/pkgs",
                 "-e", "PATH=/pkgs/bin:/usr/local/bin:/usr/bin:/bin"]
    for m in mounts or []:
        args += ["-v", m]
    for k, v in (env or {}).items():
        args += ["-e", f"{k}={v}"]
    args += extra or []
    args += [image] + cmd
    t0 = time.time()
    try:
        r = subprocess.run(args, input=stdin if stdin is not None else "", capture_output=True, text=True,
                           errors="replace", timeout=timeout + 5)
    except subprocess.TimeoutExpired as e:
        subprocess.run([docker, "kill", name], capture_output=True)
        out = e.stdout or ""
        return {"timed_out": True, "seconds": timeout, "exit_code": None,
                "stdout": (out.decode(errors="replace") if isinstance(out, bytes) else out)[-6000:],
                "stderr": f"killed after {timeout} s"}
    cut = lambda t: ("…[cut]\n" + t[-MAX_OUT:]) if len(t) > MAX_OUT and not raw else t
    return {"exit_code": r.returncode, "seconds": round(time.time() - t0, 2),
            "stdout": cut(r.stdout), "stderr": cut(r.stderr)}


def _sh(cmd: str) -> list:
    return ["bash", "-lc", cmd]


# ── the workspace ───────────────────────────────────────────────────────────

def _account_root(user) -> Path:
    return ROOT / _account(user)


def _pkgs_dir(user) -> Path:
    return _account_root(user) / ".pkgs"


def _project_name(args: dict, default=DEFAULT_PROJECT) -> str:
    name = str(args.get("project") or default or "").strip().lower()
    if not PROJECT_RE.match(name):
        raise ToolError("a project name is 1–40 characters: lowercase letters, digits, '-' or '_'")
    return name


def _project_dir(user, args: dict, create: bool = True, default=DEFAULT_PROJECT) -> Path:
    d = _account_root(user) / _project_name(args, default)
    if create:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    elif not d.is_dir():
        raise ToolError(f"there is no project called {d.name}; workspace_list shows the projects")
    return d


def _inside(project: Path, rel: str, must_exist: bool = False) -> Path:
    """A path inside the project, with no way out of it."""
    rel = str(rel or "").strip().replace("\\", "/").lstrip("/")
    if not rel or rel == ".":
        p = project
    else:
        if any(part in ("..", "") for part in rel.split("/")):
            raise ToolError("paths are relative to the project and cannot contain '..'")
        p = project / rel
    try:
        p.resolve().relative_to(project.resolve())
    except ValueError:
        raise ToolError("that path leads outside the project")
    if must_exist and not p.exists():
        raise ToolError(f"{rel or '.'} does not exist in the project")
    return p


def _walk(project: Path, limit: int = 2000):
    """(relative path, size) for the project's files, skipping the heavy
    folders; whether the walk hit the limit."""
    out, cut = [], False
    for root, dirs, files in os.walk(project):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            p = Path(root) / f
            try:
                out.append((p.relative_to(project).as_posix(), p.stat().st_size))
            except OSError:
                continue
            if len(out) >= limit:
                return out, True
    return out, cut


def workspace_list(args: dict, user=None) -> dict:
    root = _account_root(user)
    if not args.get("project"):
        projects = []
        if root.is_dir():
            for d in sorted(root.iterdir()):
                if d.is_dir() and not d.name.startswith("."):
                    files, _ = _walk(d, 5000)
                    projects.append({"project": d.name, "files": len(files),
                                     "bytes": sum(s for _, s in files), "git": (d / ".git").is_dir()})
        return {"projects": projects, "note": "give a project to list its files; "
                "writing to a project that does not exist creates it"}
    project = _project_dir(user, args, create=False)
    base = _inside(project, args.get("path") or "", must_exist=True)
    top = base if base.is_dir() else base.parent
    files, cut = _walk(top)
    # the walk names files against the folder it started in; the listing names them against the project
    pre = top.relative_to(project).as_posix() if top != project else ""
    if pre:
        files = [(pre + "/" + p, s) for p, s in files]
    rel = base.relative_to(project).as_posix() if base != project else ""
    if not base.is_dir():
        files = [(p, s) for p, s in files if p == rel]
    skipped = sorted(d for d in SKIP_DIRS if (project / d).is_dir())
    return {"project": project.name, "path": rel or ".", "files": [{"path": p, "bytes": s} for p, s in files],
            "truncated": cut, "git": (project / ".git").is_dir(),
            "not_listed": skipped}


def _is_text(p: Path) -> bool:
    try:
        chunk = p.open("rb").read(8192)
    except OSError:
        return False
    return b"\0" not in chunk


def workspace_read(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    p = _inside(project, args.get("path"), must_exist=True)
    if p.is_dir():
        raise ToolError(f"{args.get('path')} is a folder; workspace_list shows what is in it")
    if not _is_text(p):
        return {"project": project.name, "path": args.get("path"), "bytes": p.stat().st_size,
                "binary": True, "note": "a binary file; it can be run or exported but not read as text"}
    text = p.read_text(encoding="utf-8", errors="replace")
    lines = text.split("\n")
    start = int(_num(args.get("start_line"), "start_line", 1, max(1, len(lines)), 1))
    end = int(_num(args.get("end_line"), "end_line", start, len(lines), min(len(lines), start + 1999)))
    body = "\n".join(lines[start - 1:end])
    cut = len(body) > MAX_READ
    if cut:
        body = body[:MAX_READ]
    return {"project": project.name, "path": p.relative_to(project).as_posix(), "total_lines": len(lines),
            "start_line": start, "end_line": end, "truncated": cut, "content": body}


def workspace_write(args: dict, user=None) -> dict:
    project = _project_dir(user, args)
    rel = args.get("path")
    if not rel:
        raise ToolError("path is required, e.g. src/app.py")
    content = args.get("content")
    if not isinstance(content, str):
        content = json.dumps(content, indent=2, ensure_ascii=False) if content is not None else ""
    if len(content.encode("utf-8")) > MAX_FILE:
        raise ToolError("a file is limited to 8 MB")
    p = _inside(project, rel)
    if p.is_dir():
        raise ToolError(f"{rel} is a folder")
    if ".git" in p.relative_to(project).parts:
        raise ToolError("files under .git are managed by the git tool")
    existed = p.exists()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return {"project": project.name, "path": p.relative_to(project).as_posix(), "bytes": len(content.encode("utf-8")),
            "lines": content.count("\n") + (1 if content and not content.endswith("\n") else 0),
            "created": not existed}


def workspace_edit(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    p = _inside(project, args.get("path"), must_exist=True)
    old, new = args.get("old"), args.get("new")
    if not isinstance(old, str) or not old:
        raise ToolError("old is the exact text to replace")
    if not isinstance(new, str):
        raise ToolError("new is the replacement text (may be empty)")
    text = p.read_text(encoding="utf-8", errors="replace")
    n = text.count(old)
    if n == 0:
        raise ToolError("old was not found in the file; read it again and copy the text exactly")
    if n > 1 and not args.get("all"):
        raise ToolError(f"old occurs {n} times; include more context so it is unique, or set all=true")
    text = text.replace(old, new) if args.get("all") else text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    return {"project": project.name, "path": p.relative_to(project).as_posix(), "replacements": n if args.get("all") else 1}


def workspace_delete(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    rel = (args.get("path") or "").strip()
    if not rel or rel == ".":
        if not args.get("confirm"):
            raise ToolError(f"deleting the whole project {project.name} needs confirm=true")
        shutil.rmtree(project)
        return {"deleted_project": project.name}
    p = _inside(project, rel, must_exist=True)
    if p.is_dir():
        shutil.rmtree(p)
    else:
        p.unlink()
    return {"project": project.name, "deleted": rel}


def workspace_grep(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    pat = args.get("pattern")
    if not isinstance(pat, str) or not pat:
        raise ToolError("pattern (a regular expression) is required")
    try:
        rx = re.compile(pat, re.I if args.get("ignore_case") else 0)
    except re.error as e:
        raise ToolError(f"bad pattern: {e}")
    glob = (args.get("glob") or "").strip()
    limit = int(_num(args.get("max_results"), "max_results", 1, 500, 100))
    import fnmatch
    hits, files_hit, scanned = [], 0, 0
    for rel, size in _walk(project, 5000)[0]:
        if glob and not (fnmatch.fnmatch(rel, glob) or fnmatch.fnmatch(Path(rel).name, glob)):
            continue
        p = project / rel
        if size > 2 * 1024 * 1024 or not _is_text(p):
            continue
        scanned += 1
        found = False
        try:
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").split("\n"), 1):
                if rx.search(line):
                    found = True
                    hits.append({"path": rel, "line": i, "text": line.strip()[:300]})
                    if len(hits) >= limit:
                        break
        except OSError:
            continue
        files_hit += found
        if len(hits) >= limit:
            break
    return {"project": project.name, "pattern": pat, "files_scanned": scanned, "files_with_matches": files_hit,
            "matches": hits, "truncated": len(hits) >= limit}


def workspace_run(args: dict, user=None) -> dict:
    project = _project_dir(user, args)
    cmd = args.get("command")
    if not isinstance(cmd, str) or not cmd.strip():
        raise ToolError("command is required, e.g. python main.py or npm test")
    limit = int(_num(args.get("timeout_s"), "timeout_s", 1, 600, 60))
    out = _run(_sh(cmd), user=user, project=project, timeout=limit, memory="2g",
               stdin=args.get("stdin") if isinstance(args.get("stdin"), str) else None)
    out["project"] = project.name
    return out


def workspace_export(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(project):
            dirs[:] = sorted(d for d in dirs if d not in ("node_modules", "__pycache__", ".venv", "venv"))
            for f in sorted(files):
                p = Path(root) / f
                total += p.stat().st_size
                if total > MAX_PROJECT_ZIP:
                    raise ToolError("the project is over 200 MB; delete build output first")
                z.write(p, str(Path(project.name) / p.relative_to(project)))
    path, url = _generated(user, ".zip", project.name)
    path.write_bytes(buf.getvalue())
    r = _file_result(path, url, "zip", "put the markdown link in your reply so the user can download the project")
    r["project"] = project.name
    return r


def run_python(args: dict, user=None) -> dict:
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ToolError("code is required")
    limit = int(_num(args.get("timeout_s"), "timeout_s", 1, 120, 30))
    project = _project_dir(user, args) if args.get("project") else None
    return _run(["python", "-B", "-"], user=user, project=project, timeout=limit, stdin=code,
                workdir="/work" if project else "/tmp")


# ── packages ────────────────────────────────────────────────────────────────

_PIP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._ -]+\])?\s*([<>=!~]=?\s*[A-Za-z0-9.*+!-]+(\s*,\s*[<>=!~]=?\s*[A-Za-z0-9.*+!-]+)*)?$")
_NPM_RE = re.compile(r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9~-][a-z0-9._~-]*(@[A-Za-z0-9.^~<>=|*+ -]+)?$")


def install_packages(args: dict, user=None) -> dict:
    if not getattr(config, "SANDBOX_INSTALLS", True):
        raise ToolError("package installs are turned off (Settings → Chat Tools → Sandbox Package Installs)")
    mgr = (args.get("manager") or "pip").strip().lower()
    pk = args.get("packages")
    if isinstance(pk, str):
        pk = re.split(r"[\s,]+", pk.strip())
    if not isinstance(pk, list) or not pk:
        raise ToolError("packages is a list of names, with optional version specifiers")
    pk = [str(p).strip() for p in pk if str(p).strip()][:30]
    if mgr == "pip":
        bad = [p for p in pk if not _PIP_RE.match(p)]
        if bad:
            raise ToolError(f"not a pip requirement: {', '.join(bad[:5])}")
        d = _pkgs_dir(user)
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        cmd = ["pip", "install", "--quiet", "--disable-pip-version-check", "--only-binary=:all:",
               "--upgrade", "--target", "/pkgs-rw", "--no-warn-script-location", *pk]
        out = _run(cmd, user=None, net=True, timeout=600, memory="2g", workdir="/tmp",
                   mounts=[f"{d}:/pkgs-rw:rw"], env={"PIP_CACHE_DIR": "/tmp/pip"})
        out["manager"] = "pip"
        out["note"] = ("installed into the account's package folder, which run_python and workspace runs "
                       "see on PYTHONPATH; wheels only, so a package with no wheel for Linux x86_64 fails"
                       if out.get("exit_code") == 0 else "the install failed; see stderr")
        return out
    if mgr == "npm":
        bad = [p for p in pk if not _NPM_RE.match(p)]
        if bad:
            raise ToolError(f"not an npm package: {', '.join(bad[:5])}")
        project = _project_dir(user, args)
        if not (project / "package.json").exists():
            (project / "package.json").write_text(json.dumps({"name": project.name, "version": "0.0.0",
                                                               "private": True}, indent=2) + "\n")
        dev = ["--save-dev"] if args.get("dev") else []
        cmd = ["npm", "install", "--ignore-scripts", "--no-audit", "--no-fund", "--loglevel=error", *dev, *pk]
        out = _run(cmd, user=user, project=project, net=True, timeout=600, memory="2g")
        out.update({"manager": "npm", "project": project.name,
                    "note": "installed into the project's node_modules with lifecycle scripts disabled; "
                            "a package that needs a build step to work will not"})
        return out
    raise ToolError("manager is pip or npm")


# ── git ─────────────────────────────────────────────────────────────────────

_GIT_ACTIONS = ("clone", "status", "diff", "log", "add", "commit", "branch", "checkout", "fetch", "pull",
                "push", "patch", "remote", "init")


def _git_env(user, net: bool) -> dict:
    acct = _account(user)
    env = {"GIT_AUTHOR_NAME": acct, "GIT_COMMITTER_NAME": acct,
           "GIT_AUTHOR_EMAIL": f"{acct}@neuraldeck.local", "GIT_COMMITTER_EMAIL": f"{acct}@neuraldeck.local",
           "GIT_TERMINAL_PROMPT": "0"}
    # the remote was checked to be a public address; git must not be talked into following a redirect elsewhere
    conf = [("safe.directory", "*"), ("init.defaultBranch", "main"), ("http.followRedirects", "false")]
    tok = (getattr(config, "GITHUB_TOKEN", "") or "").strip()
    if net and tok:
        conf.append(("credential.https://github.com.helper",
                     "!f() { echo username=x-access-token; echo \"password=$ND_GIT_TOKEN\"; }; f"))
        env["ND_GIT_TOKEN"] = tok
    env["GIT_CONFIG_COUNT"] = str(len(conf))
    for i, (k, v) in enumerate(conf):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
    return env


def _origin_checked(user, project: Path) -> str:
    """The project's origin URL, checked again right before a network step:
    code in the workspace can rewrite .git/config, and the check at clone or
    remote time must not be the last one."""
    r = _git(user, project, ["remote", "get-url", "origin"])
    url = (r.get("stdout") or "").strip()
    if r.get("exit_code") != 0 or not url:
        raise ToolError("the project has no origin remote; set one with action remote")
    return _remote_url(url)


def _git(user, project: Path, argv: list, net: bool = False, timeout: int = 60, stdin: str = None) -> dict:
    out = _run(["git", *argv], user=user, project=project, net=net, timeout=timeout, stdin=stdin,
               env=_git_env(user, net))
    return out


def _git_ok(r: dict, what: str) -> dict:
    if r.get("timed_out"):
        raise ToolError(f"git {what} timed out")
    if r.get("exit_code") != 0:
        raise ToolError(f"git {what} failed: " + (r.get("stderr") or r.get("stdout") or "").strip()[-600:])
    return r


def _remote_url(url: str) -> str:
    url = (url or "").strip()
    m = re.match(r"^(?:https?://github\.com/)?([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if m and "://" not in url:
        url = "https://github.com/" + m.group(1)
    if not re.match(r"^https?://", url):
        raise ToolError("the repository URL must start with https:// (ssh remotes have no key here); "
                        "owner/name is taken as a GitHub repository")
    return _check_public(url)


def git(args: dict, user=None) -> dict:
    action = (args.get("action") or "").strip().lower()
    if action not in _GIT_ACTIONS:
        raise ToolError("action must be one of " + ", ".join(_GIT_ACTIONS))
    if action == "clone":
        url = _remote_url(args.get("url"))
        name = args.get("project") or re.sub(r"\.git$", "", url.rstrip("/").rsplit("/", 1)[-1])
        name = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:40] or "repo"
        project = _project_dir(user, {"project": name})
        if any(project.iterdir()):
            raise ToolError(f"project {name} is not empty; give another project name or delete it first")
        argv = ["clone", "--quiet"]
        if args.get("depth"):
            argv += ["--depth", str(int(_num(args.get("depth"), "depth", 1, 10000, 1)))]
        if args.get("branch"):
            argv += ["--branch", str(args["branch"])]
        argv += [url, "/work"]
        _git_ok(_git(user, project, argv, net=True, timeout=600), "clone")
        head = _git(user, project, ["log", "-1", "--format=%h %s"])
        return {"project": name, "url": url, "head": (head.get("stdout") or "").strip(),
                "note": "the repository is in the workspace; read, edit and run it with the workspace tools"}
    project = _project_dir(user, args, create=action == "init")
    if action == "init":
        if (project / ".git").is_dir():
            return {"project": project.name, "note": "already a git repository"}
        _git_ok(_git(user, project, ["init", "--quiet"]), "init")
        return {"project": project.name, "initialised": True}
    if not (project / ".git").is_dir():
        raise ToolError(f"project {project.name} is not a git repository; use action=init or clone")
    files = args.get("files")
    if isinstance(files, str):
        files = [files]
    files = [str(f) for f in files or [] if str(f).strip() and ".." not in str(f)]
    n = int(_num(args.get("count"), "count", 1, 200, 20))
    if action == "status":
        r = _git_ok(_git(user, project, ["status", "--short", "--branch"]), "status")
        return {"project": project.name, "status": r["stdout"]}
    if action == "diff":
        argv = ["diff", "--stat", "-p", "--no-color"]
        if args.get("staged"):
            argv.append("--cached")
        if args.get("ref"):
            argv.append(str(args["ref"]))
        if files:
            argv += ["--", *files]
        r = _git_ok(_git(user, project, argv), "diff")
        return {"project": project.name, "diff": r["stdout"] or "(no changes)"}
    if action == "log":
        argv = ["log", f"-{n}", "--no-color", "--date=short", "--format=%h %ad %an  %s"]
        if args.get("ref"):
            argv.append(str(args["ref"]))
        if files:
            argv += ["--", *files]
        r = _git_ok(_git(user, project, argv), "log")
        return {"project": project.name, "log": r["stdout"]}
    if action == "add":
        r = _git_ok(_git(user, project, ["add", "--", *(files or ["-A"])] if files else ["add", "-A"]), "add")
        st = _git(user, project, ["status", "--short"])
        return {"project": project.name, "staged": st["stdout"]}
    if action == "commit":
        msg = (args.get("message") or "").strip()
        if not msg:
            raise ToolError("message is required for a commit")
        if files:
            _git_ok(_git(user, project, ["add", "--", *files]), "add")
        elif args.get("all", True):
            _git_ok(_git(user, project, ["add", "-A"]), "add")
        r = _git(user, project, ["commit", "--quiet", "-m", msg])
        if r.get("exit_code") != 0:
            raise ToolError("nothing to commit" if "nothing to commit" in (r.get("stdout") or "")
                            else "git commit failed: " + (r.get("stderr") or r.get("stdout") or "")[-400:])
        head = _git(user, project, ["log", "-1", "--format=%h %s"])
        return {"project": project.name, "committed": (head.get("stdout") or "").strip()}
    if action == "branch":
        name = (args.get("branch") or "").strip()
        if name:
            r = _git_ok(_git(user, project, ["checkout", "-b", name]), "branch")
            return {"project": project.name, "switched_to": name, "created": True}
        r = _git_ok(_git(user, project, ["branch", "-a", "--no-color"]), "branch")
        return {"project": project.name, "branches": r["stdout"]}
    if action == "checkout":
        ref = (args.get("ref") or args.get("branch") or "").strip()
        if not ref and not files:
            raise ToolError("checkout needs a ref (branch, tag or commit) or files to restore")
        argv = ["checkout", "--quiet"] + ([ref] if ref else []) + (["--", *files] if files else [])
        _git_ok(_git(user, project, argv), "checkout")
        st = _git(user, project, ["status", "--short", "--branch"])
        return {"project": project.name, "status": st["stdout"]}
    if action in ("fetch", "pull"):
        _origin_checked(user, project)
        argv = [action, "--quiet"] + (["--rebase"] if action == "pull" and args.get("rebase") else [])
        r = _git_ok(_git(user, project, argv, net=True, timeout=300), action)
        head = _git(user, project, ["log", "-1", "--format=%h %s"])
        return {"project": project.name, action: "done", "head": (head.get("stdout") or "").strip(),
                "output": (r["stdout"] + r["stderr"]).strip()}
    if action == "push":
        if not getattr(config, "GIT_PUSH", False):
            raise ToolError("pushing is turned off; an admin can allow it under Settings → Chat Tools → Allow Git Push")
        _origin_checked(user, project)
        argv = ["push", "--porcelain"]
        if args.get("set_upstream") or args.get("branch"):
            argv += ["-u", "origin", str(args.get("branch") or "HEAD")]
        r = _git_ok(_git(user, project, argv, net=True, timeout=300), "push")
        return {"project": project.name, "pushed": True, "output": (r["stdout"] + r["stderr"]).strip()[-2000:]}
    if action == "remote":
        url = args.get("url")
        if url:
            url = _remote_url(url)
            r = _git(user, project, ["remote", "set-url", "origin", url])
            if r.get("exit_code") != 0:
                _git_ok(_git(user, project, ["remote", "add", "origin", url]), "remote add")
        r = _git_ok(_git(user, project, ["remote", "-v"]), "remote")
        return {"project": project.name, "remotes": r["stdout"]}
    if action == "patch":
        ref = (args.get("ref") or "").strip()
        argv = ["diff", "--no-color"] + ([ref] if ref else []) + (["--cached"] if args.get("staged") else [])
        if files:
            argv += ["--", *files]
        if ref and args.get("commits"):
            argv = ["format-patch", "--stdout", ref]
        r = _git_ok(_git(user, project, argv), "patch")
        if not r["stdout"].strip():
            raise ToolError("there is nothing to put in a patch (no changes against that ref)")
        path, url = _generated(user, ".patch", project.name)
        path.write_text(r["stdout"], encoding="utf-8")
        out = _file_result(path, url, "patch", "put the markdown link in your reply so the user can download the patch")
        out["project"] = project.name
        return out
    raise ToolError("unknown git action")


# ── diffs and patches ───────────────────────────────────────────────────────

def diff_text(args: dict, user=None) -> dict:
    a, b = args.get("a"), args.get("b")
    name_a, name_b = args.get("name_a") or "a", args.get("name_b") or "b"
    if args.get("project") and (args.get("path_a") or args.get("path_b")):
        project = _project_dir(user, args, create=False)
        if args.get("path_a"):
            a = _inside(project, args["path_a"], must_exist=True).read_text(encoding="utf-8", errors="replace")
            name_a = args["path_a"]
        if args.get("path_b"):
            b = _inside(project, args["path_b"], must_exist=True).read_text(encoding="utf-8", errors="replace")
            name_b = args["path_b"]
    if not isinstance(a, str) or not isinstance(b, str):
        raise ToolError("give a and b (two texts), or a project with path_a and path_b")
    ctx = int(_num(args.get("context"), "context", 0, 50, 3))
    al, bl = a.splitlines(keepends=True), b.splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(al, bl, fromfile=name_a, tofile=name_b, n=ctx))
    cut = len(diff) > 40000
    sm = difflib.SequenceMatcher(None, al, bl)
    added = sum(j2 - j1 for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag in ("insert", "replace"))
    removed = sum(i2 - i1 for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag in ("delete", "replace"))
    return {"identical": a == b, "lines_added": added, "lines_removed": removed,
            "similarity": round(sm.ratio(), 3), "diff": diff[:40000] + ("\n…[cut]" if cut else "")}


def apply_patch(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    patch = args.get("patch")
    if not isinstance(patch, str) or not patch.strip():
        raise ToolError("patch is a unified diff, as diff_text or git diff produce")
    if not patch.endswith("\n"):
        patch += "\n"
    strip = int(_num(args.get("strip"), "strip", 0, 5, 1))
    # --unidiff-zero: a hunk with trimmed context (as models write them) still applies
    # where its lines match, instead of being refused for not sitting at the end of the file
    base = ["git", "apply", f"-p{strip}", "--whitespace=nowarn", "--recount", "--unidiff-zero"]
    if args.get("reverse"):
        base.append("-R")
    chk = _run(base + ["--check", "-"], user=user, project=project, timeout=30, stdin=patch,
               env=_git_env(user, False))
    if chk.get("exit_code") != 0:
        raise ToolError("the patch does not apply: " + (chk.get("stderr") or chk.get("stdout") or "").strip()[-800:])
    r = _run(base + ["--stat", "--apply", "-"], user=user, project=project, timeout=30, stdin=patch,
             env=_git_env(user, False))
    if r.get("exit_code") != 0:
        raise ToolError("git apply failed: " + (r.get("stderr") or r.get("stdout") or "").strip()[-800:])
    return {"project": project.name, "applied": True, "stat": (r.get("stdout") or "").strip()}


# ── lint, format, tests ─────────────────────────────────────────────────────

_LANG_EXT = {"python": ".py", "py": ".py", "javascript": ".js", "js": ".js", "typescript": ".ts", "ts": ".ts",
             "tsx": ".tsx", "jsx": ".jsx", "json": ".json", "yaml": ".yaml", "yml": ".yaml", "css": ".css",
             "scss": ".scss", "html": ".html", "markdown": ".md", "md": ".md", "bash": ".sh", "sh": ".sh",
             "shell": ".sh", "sql": ".sql", "toml": ".toml", "vue": ".vue"}
_PRETTIER = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".json", ".yaml", ".yml", ".css", ".scss", ".html",
             ".md", ".vue"}


def _code_target(args: dict, user) -> tuple:
    """(project or None, relative path or None, inline code or None, extension)."""
    code = args.get("code")
    if isinstance(code, str) and code.strip() and not args.get("path"):
        lang = (args.get("language") or "").strip().lower().lstrip(".")
        ext = _LANG_EXT.get(lang) or ("." + lang if lang else "")
        if not ext:
            if re.search(r"^\s*(def |import |from \S+ import|print\()", code, re.M):
                ext = ".py"
            elif re.search(r"\b(const|let|function|=>|console\.log)\b", code):
                ext = ".js"
            elif code.lstrip().startswith("#!") and "sh" in code.split("\n", 1)[0]:
                ext = ".sh"
            else:
                raise ToolError("give language (python, javascript, typescript, json, yaml, css, html, markdown, bash)")
        return None, None, code, ext
    if not args.get("path"):
        raise ToolError("give code (with language) or a project and path")
    project = _project_dir(user, args, create=False)
    p = _inside(project, args["path"], must_exist=True)
    if p.is_dir():
        return project, p.relative_to(project).as_posix(), None, ""
    return project, p.relative_to(project).as_posix(), None, p.suffix.lower()


def lint_code(args: dict, user=None) -> dict:
    project, rel, code, ext = _code_target(args, user)
    target = rel or "-"
    if project is not None and (project / rel).is_dir():
        cmds = [("ruff", f"ruff check --no-cache --output-format concise {quote(rel)}"),
                ("shellcheck", f"find {quote(rel)} -name '*.sh' -not -path '*/node_modules/*' -print0 | xargs -0 -r shellcheck -f gcc"),
                ("node --check", f"find {quote(rel)} \\( -name '*.js' -o -name '*.mjs' -o -name '*.cjs' \\) -not -path '*/node_modules/*' -print0 | xargs -0 -r -n1 node --check")]
    elif ext == ".py":
        cmds = [("ruff", f"ruff check --no-cache --output-format concise " +
                 (f"--stdin-filename {quote(target)} -" if code else quote(target)))]
    elif ext in (".sh", ".bash"):
        cmds = [("shellcheck", "shellcheck -f gcc -s bash " + ("-" if code else quote(target)))]
    elif ext in (".js", ".mjs", ".cjs"):
        cmds = [("node --check", ("cat > /tmp/lint" + ext + " && node --check /tmp/lint" + ext) if code else f"node --check {quote(target)}")]
    elif ext in (".ts", ".tsx", ".jsx"):
        cmds = [("prettier --check", f"prettier --check " + (f"--stdin-filepath x{ext} < /dev/stdin" if code else quote(target)))]
    elif ext in (".json",):
        cmds = [("json", "python -c \"import json,sys; json.load(sys.stdin if sys.argv[1]=='-' else open(sys.argv[1])); print('valid JSON')\" " + ("-" if code else quote(target)))]
    elif ext in (".yaml", ".yml"):
        cmds = [("yaml", "python -c \"import yaml,sys; list(yaml.safe_load_all(sys.stdin if sys.argv[1]=='-' else open(sys.argv[1]))); print('valid YAML')\" " + ("-" if code else quote(target)))]
    elif ext in _PRETTIER:
        cmds = [("prettier --check", "prettier --check " + (f"--stdin-filepath x{ext}" if code else quote(target)))]
    else:
        raise ToolError(f"no linter here for {ext or 'that file'}: Python (ruff), shell (shellcheck), "
                        "JavaScript (syntax), TypeScript/JSON/YAML/CSS/HTML/Markdown (prettier)")
    results = []
    for tool, cmd in cmds:
        r = _run(_sh(cmd), user=user, project=project, timeout=120, stdin=code if code else None,
                 workdir="/work" if project else "/tmp")
        text = ((r.get("stdout") or "") + (r.get("stderr") or "")).strip()
        results.append({"tool": tool, "clean": r.get("exit_code") == 0, "output": text[-8000:] or "(no findings)"})
    return {"project": project.name if project else None, "path": rel, "results": results,
            "clean": all(x["clean"] for x in results)}


def format_code(args: dict, user=None) -> dict:
    project, rel, code, ext = _code_target(args, user)
    write = bool(args.get("write", True)) and project is not None
    if project is not None and (project / rel).is_dir():
        cmd = (f"ruff format --no-cache {quote(rel)}; prettier --write --log-level warn "
               f"'{rel}/**/*.{{js,mjs,cjs,jsx,ts,tsx,json,yaml,yml,css,scss,html,md,vue}}' 2>/dev/null; true")
        r = _run(_sh(cmd), user=user, project=project, timeout=180)
        return {"project": project.name, "path": rel, "formatted": True,
                "output": ((r.get("stdout") or "") + (r.get("stderr") or "")).strip()[-6000:]}
    if ext == ".py":
        tool = (args.get("formatter") or "ruff").lower()
        if code or not write:
            cmd = ("black -q -" if tool == "black" else "ruff format --no-cache -q -") if code else \
                  (f"black -q - < {quote(rel)}" if tool == "black" else f"ruff format --no-cache -q --stdin-filename {quote(rel)} - < {quote(rel)}")
        else:
            cmd = f"black -q {quote(rel)}" if tool == "black" else f"ruff format --no-cache -q {quote(rel)}"
    elif ext in _PRETTIER:
        if code or not write:
            cmd = f"prettier --stdin-filepath {quote(rel or 'x' + ext)}" + ("" if code else f" < {quote(rel)}")
        else:
            cmd = f"prettier --write --log-level warn {quote(rel)}"
    else:
        raise ToolError(f"no formatter here for {ext or 'that file'}: Python (ruff or black), "
                        "JavaScript/TypeScript/JSON/YAML/CSS/HTML/Markdown (prettier)")
    r = _run(_sh(cmd), user=user, project=project, timeout=120, stdin=code if code else None,
             workdir="/work" if project else "/tmp")
    if r.get("exit_code") != 0:
        raise ToolError("the formatter failed: " + ((r.get("stderr") or r.get("stdout") or "").strip()[-800:]))
    out = {"project": project.name if project else None, "path": rel, "changed": None}
    if code or not write:
        out["code"] = r["stdout"]
        out["changed"] = (r["stdout"] != code) if code else None
    else:
        out["written"] = True
        out["output"] = (r.get("stderr") or "").strip()[-2000:]
    return out


def run_tests(args: dict, user=None) -> dict:
    project = _project_dir(user, args, create=False)
    cmd = (args.get("command") or "").strip()
    path = (args.get("path") or "").strip()
    runner = "custom"
    if not cmd:
        if path:
            _inside(project, path, must_exist=True)
        has = lambda *names: any((project / n).exists() for n in names)
        pyfiles = list(project.rglob("test_*.py")) + list(project.rglob("*_test.py")) + list(project.rglob("tests"))
        pkg = {}
        if (project / "package.json").exists():
            try:
                pkg = json.loads((project / "package.json").read_text())
            except ValueError:
                pkg = {}
        if path.endswith(".py") or (pyfiles and not (pkg.get("scripts") or {}).get("test")):
            runner, cmd = "pytest", f"python -m pytest -q -p no:cacheprovider --color=no {quote(path) if path else ''}"
        elif (pkg.get("scripts") or {}).get("test"):
            runner, cmd = "npm test", "npm test --silent" + (f" -- {quote(path)}" if path else "")
        elif has("go.mod"):
            raise ToolError("this looks like a Go project, and the sandbox has no Go toolchain")
        elif has("Cargo.toml"):
            raise ToolError("this looks like a Rust project, and the sandbox has no Rust toolchain")
        else:
            raise ToolError("no tests found: add test_*.py files (pytest) or a test script in package.json, "
                            "or give the command to run")
    limit = int(_num(args.get("timeout_s"), "timeout_s", 1, 600, 120))
    r = _run(_sh(cmd), user=user, project=project, timeout=limit, memory="2g")
    text = (r.get("stdout") or "") + (r.get("stderr") or "")
    summary = ""
    m = re.findall(r"^(?:=+ )?((?:\d+ (?:passed|failed|error|errors|skipped|xfailed|xpassed|warnings?)(?:, )?)+)(?: in [\d.]+s)?", text, re.M)
    if m:
        summary = m[-1]
    else:
        m = re.search(r"Tests:\s+(.+)", text)
        if m:
            summary = m.group(1).strip()
    lines = text.strip().split("\n")
    tail = "\n".join(lines[-80:])
    return {"project": project.name, "runner": runner, "command": cmd, "passed": r.get("exit_code") == 0,
            "exit_code": r.get("exit_code"), "timed_out": bool(r.get("timed_out")), "summary": summary,
            "seconds": r.get("seconds"), "output": ("…\n" if len(lines) > 80 else "") + tail[-10000:]}


# ── regex ───────────────────────────────────────────────────────────────────

_REGEX_SCRIPT = r'''
import json, re, sys
a = json.load(sys.stdin)
fl = 0
for ch in a.get("flags") or "":
    fl |= {"i": re.I, "m": re.M, "s": re.S, "x": re.X, "a": re.A}.get(ch.lower(), 0)
try:
    rx = re.compile(a["pattern"], fl)
except re.error as e:
    print(json.dumps({"error": f"bad pattern: {e}", "position": e.pos})); sys.exit()
text = a["text"]; out = []
for m in rx.finditer(text):
    if len(out) >= a["max"]: break
    out.append({"match": m.group(0)[:500], "start": m.start(), "end": m.end(),
                "groups": [g[:200] if g is not None else None for g in m.groups()],
                "named": {k: (v[:200] if v is not None else None) for k, v in m.groupdict().items()}})
r = {"matches": out, "count": len(out), "more": len(out) >= a["max"], "groups": rx.groups,
     "group_names": list(rx.groupindex), "fullmatch": rx.fullmatch(text) is not None}
if a.get("replacement") is not None:
    try: r["replaced"] = rx.sub(a["replacement"], text)[:20000]
    except (re.error, IndexError) as e: r["replace_error"] = str(e)
if a.get("split"): r["split"] = rx.split(text)[:200]
print(json.dumps(r))
'''


def test_regex(args: dict) -> dict:
    pat, text = args.get("pattern"), args.get("text")
    if not isinstance(pat, str) or not pat:
        raise ToolError("pattern is required")
    if not isinstance(text, str):
        raise ToolError("text is the sample to match against")
    payload = {"pattern": pat, "text": text[:200000], "flags": str(args.get("flags") or ""),
               "max": int(_num(args.get("max_matches"), "max_matches", 1, 500, 50)),
               "replacement": args.get("replacement") if isinstance(args.get("replacement"), str) else None,
               "split": bool(args.get("split"))}
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _REGEX_SCRIPT], input=json.dumps(payload),
                           capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        raise ToolError("the pattern took over 5 s on that text (catastrophic backtracking?); simplify it")
    if r.returncode != 0:
        raise ToolError("regex test failed: " + r.stderr.strip()[-300:])
    out = json.loads(r.stdout)
    out["flavor"] = "Python re (flags: i m s x a). JavaScript differs in lookbehind support and named-group syntax (?<name>)."
    return out


# ── documentation lookup ────────────────────────────────────────────────────

def package_info(args: dict) -> dict:
    name = (args.get("name") or "").strip()
    eco = (args.get("ecosystem") or "pypi").strip().lower()
    ver = (args.get("version") or "").strip()
    if not name or len(name) > 200 or re.search(r"[\s/]", name) and eco != "go" and not name.startswith("@"):
        raise ToolError("name is a package name, e.g. requests, express, serde or github.com/gin-gonic/gin")
    with _client() as c:
        if eco in ("pypi", "pip", "python"):
            r = c.get(f"https://pypi.org/pypi/{quote(name)}/{quote(ver) + '/' if ver else ''}json")
            if r.status_code == 404:
                raise ToolError(f"{name} is not on PyPI")
            d = r.json()
            info, rels = d.get("info") or {}, d.get("releases") or {}
            latest = info.get("version")
            when = max((f.get("upload_time_iso_8601") or "" for f in (d.get("urls") or [])), default="")
            return {"ecosystem": "pypi", "name": info.get("name"), "version": latest, "released": when[:10],
                    "summary": info.get("summary"), "license": (info.get("license") or "")[:120],
                    "requires_python": info.get("requires_python"),
                    "homepage": info.get("home_page") or (info.get("project_urls") or {}).get("Homepage"),
                    "docs": (info.get("project_urls") or {}).get("Documentation"),
                    "repository": next((v for k, v in (info.get("project_urls") or {}).items()
                                        if k.lower() in ("source", "repository", "source code", "github")), None),
                    "pypi": f"https://pypi.org/project/{quote(name)}/",
                    "dependencies": [x for x in (info.get("requires_dist") or []) if "extra ==" not in x][:25],
                    "release_count": len(rels), "install": f"pip install {name}" + (f"=={ver}" if ver else "")}
        if eco in ("npm", "node", "js"):
            r = c.get(f"https://registry.npmjs.org/{quote(name, safe='@')}")
            if r.status_code == 404:
                raise ToolError(f"{name} is not on npm")
            d = r.json()
            tag = ver or (d.get("dist-tags") or {}).get("latest")
            v = (d.get("versions") or {}).get(tag) or {}
            repo = d.get("repository")
            return {"ecosystem": "npm", "name": d.get("name"), "version": tag,
                    "released": ((d.get("time") or {}).get(tag) or "")[:10], "summary": v.get("description") or d.get("description"),
                    "license": v.get("license") or d.get("license"), "homepage": d.get("homepage"),
                    "repository": repo.get("url") if isinstance(repo, dict) else repo,
                    "npm": f"https://www.npmjs.com/package/{name}", "engines": v.get("engines"),
                    "dependencies": [f"{k} {s}" for k, s in (v.get("dependencies") or {}).items()][:25],
                    "version_count": len(d.get("versions") or {}), "install": f"npm install {name}" + (f"@{ver}" if ver else "")}
        if eco in ("crates", "cargo", "rust"):
            r = c.get(f"https://crates.io/api/v1/crates/{quote(name)}")
            if r.status_code == 404:
                raise ToolError(f"{name} is not on crates.io")
            cr = r.json().get("crate") or {}
            return {"ecosystem": "crates.io", "name": cr.get("name"), "version": cr.get("max_stable_version") or cr.get("max_version"),
                    "released": (cr.get("updated_at") or "")[:10], "summary": cr.get("description"),
                    "homepage": cr.get("homepage"), "docs": cr.get("documentation") or f"https://docs.rs/{name}",
                    "repository": cr.get("repository"), "downloads": cr.get("downloads"),
                    "crates": f"https://crates.io/crates/{name}", "install": f"cargo add {name}"}
        if eco in ("go", "golang"):
            mod = name.lower()
            r = c.get(f"https://proxy.golang.org/{quote(mod, safe='/')}/@latest")
            if r.status_code != 200:
                raise ToolError(f"{name} is not a Go module the module proxy knows")
            d = r.json()
            return {"ecosystem": "go", "module": mod, "version": d.get("Version"), "released": (d.get("Time") or "")[:10],
                    "docs": f"https://pkg.go.dev/{mod}", "install": f"go get {mod}@{d.get('Version')}"}
    raise ToolError("ecosystem is pypi, npm, crates or go")


def python_help(args: dict, user=None) -> dict:
    name = (args.get("name") or "").strip()
    if not re.match(r"^[A-Za-z_][\w.]*$", name):
        raise ToolError("name is a module, class or function, e.g. json, pathlib.Path or pandas.DataFrame.merge")
    code = ("import pydoc, sys\n"
            f"obj = pydoc.locate({name!r})\n"
            "if obj is None:\n"
            f"    print('nothing called {name} is installed in the sandbox', file=sys.stderr); sys.exit(1)\n"
            "print(pydoc.render_doc(obj, renderer=pydoc.plaintext))\n")
    r = _run(["python", "-B", "-"], user=user, timeout=30, stdin=code, workdir="/tmp")
    if r.get("exit_code") != 0:
        raise ToolError((r.get("stderr") or "").strip()[-400:] or "pydoc failed")
    text = r["stdout"]
    return {"name": name, "truncated": len(text) > 20000, "help": text[:20000],
            "note": "from the sandbox's Python (3.12 with numpy, pandas, sympy, matplotlib, requests and installed packages)"}


# ── JSON and YAML ───────────────────────────────────────────────────────────

def _load_data(data, what="data"):
    if isinstance(data, (dict, list)):
        return data
    if not isinstance(data, str) or not data.strip():
        raise ToolError(f"{what} is required: JSON (or YAML) text")
    try:
        return json.loads(data)
    except ValueError as e:
        import yaml
        try:
            return yaml.safe_load(data)
        except yaml.YAMLError:
            raise ToolError(f"{what} is neither valid JSON ({e}) nor valid YAML")


def _outline(v, depth=0, max_depth=4):
    if isinstance(v, dict):
        if depth >= max_depth:
            return f"object({len(v)} keys)"
        return {k: _outline(x, depth + 1, max_depth) for k, x in list(v.items())[:40]}
    if isinstance(v, list):
        if not v:
            return "array(0)"
        return [f"array({len(v)})", _outline(v[0], depth + 1, max_depth)]
    return type(v).__name__ if not isinstance(v, str) else "string"


def json_yaml(args: dict) -> dict:
    action = (args.get("action") or "validate").strip().lower()
    data = args.get("data")
    indent = int(_num(args.get("indent"), "indent", 0, 8, 2))
    import yaml
    if action == "validate":
        if not isinstance(data, str):
            return {"valid": True, "type": type(data).__name__, "note": "data arrived as parsed JSON"}
        try:
            v = json.loads(data)
            return {"valid": True, "format": "json", "type": type(v).__name__,
                    "length": len(v) if isinstance(v, (list, dict)) else None}
        except json.JSONDecodeError as e:
            lines = data.split("\n")
            ctx = lines[e.lineno - 1][:200] if 0 < e.lineno <= len(lines) else ""
            return {"valid": False, "format": "json", "error": e.msg, "line": e.lineno, "column": e.colno,
                    "near": ctx, "pointer": " " * max(0, min(e.colno - 1, 199)) + "^"}
    if action == "validate_yaml":
        if not isinstance(data, str):
            raise ToolError("data must be YAML text")
        try:
            docs = list(yaml.safe_load_all(data))
            return {"valid": True, "format": "yaml", "documents": len(docs)}
        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            return {"valid": False, "format": "yaml", "error": str(getattr(e, "problem", e)),
                    "line": mark.line + 1 if mark else None, "column": mark.column + 1 if mark else None}
    v = _load_data(data)
    if action in ("format", "pretty"):
        return {"result": json.dumps(v, indent=indent or None, ensure_ascii=False, sort_keys=bool(args.get("sort_keys")))[:60000]}
    if action == "minify":
        return {"result": json.dumps(v, separators=(",", ":"), ensure_ascii=False)[:60000]}
    if action == "to_yaml":
        return {"result": yaml.safe_dump(v, sort_keys=bool(args.get("sort_keys")), allow_unicode=True, default_flow_style=False)[:60000]}
    if action == "from_yaml":
        return {"result": json.dumps(v, indent=indent or None, ensure_ascii=False)[:60000]}
    if action == "outline":
        return {"outline": _outline(v)}
    if action == "query":
        q = args.get("query")
        if not isinstance(q, str) or not q.strip():
            raise ToolError("query is a JMESPath expression, e.g. items[?price > `10`].name")
        import jmespath
        try:
            res = jmespath.search(q, v)
        except jmespath.exceptions.JMESPathError as e:
            raise ToolError(f"bad JMESPath query: {e}")
        text = json.dumps(res, indent=indent or None, ensure_ascii=False, default=str)
        return {"query": q, "result": res if len(text) <= 60000 else None,
                "result_text": text[:60000] if len(text) > 60000 else None,
                "count": len(res) if isinstance(res, (list, dict)) else None, "syntax": "JMESPath"}
    if action in ("validate_schema", "schema"):
        import jsonschema
        schema = _load_data(args.get("schema"), "schema")
        try:
            cls = jsonschema.validators.validator_for(schema)
            cls.check_schema(schema)
            errs = sorted(cls(schema).iter_errors(v), key=lambda e: list(e.path))
        except jsonschema.SchemaError as e:
            raise ToolError(f"the schema itself is invalid: {e.message}")
        return {"valid": not errs, "errors": [{"path": "/".join(str(p) for p in e.path) or "(root)",
                                               "message": e.message[:300]} for e in errs[:50]]}
    raise ToolError("action is validate, validate_yaml, format, minify, to_yaml, from_yaml, outline, query or validate_schema")


# ── SQL scratch database ────────────────────────────────────────────────────

_DB_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_DENY_FUNCS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


def _db_path(user, args: dict) -> Path:
    name = str(args.get("database") or "scratch").strip().lower()
    if not _DB_RE.match(name):
        raise ToolError("a database name is 1–40 characters: lowercase letters, digits, '-' or '_'")
    d = _account_root(user) / ".sql"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d / (name + ".sqlite")


def _connect(path: Path, limit_s: float = 15.0) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=5, isolation_level=None)
    conn.row_factory = sqlite3.Row

    def auth(action, a1, a2, db, trigger):
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and (a2 or "").lower() in _DENY_FUNCS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    conn.set_authorizer(auth)
    deadline = time.time() + limit_s
    conn.set_progress_handler(lambda: 1 if time.time() > deadline else 0, 20000)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _statements(sql: str):
    buf = ""
    for line in sql.split("\n"):
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            yield buf.strip()
            buf = ""
    if buf.strip():
        yield buf.strip()


def run_sql(args: dict, user=None) -> dict:
    sql = args.get("sql")
    if not isinstance(sql, str) or not sql.strip():
        raise ToolError("sql is required")
    path = _db_path(user, args)
    limit = int(_num(args.get("max_rows"), "max_rows", 1, 1000, 200))
    params = args.get("params")
    if params is not None and not isinstance(params, (list, dict)):
        raise ToolError("params is a list (for ? placeholders) or an object (for :name placeholders)")
    cmd = sql.strip().lower()
    if cmd in (".tables", ".schema", "\\dt"):
        sql = ("SELECT name, type, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
               if cmd == ".schema" else
               "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")
    if cmd == ".databases":
        d = path.parent
        return {"databases": [{"database": p.stem, "bytes": p.stat().st_size} for p in sorted(d.glob("*.sqlite"))]}
    results = []
    conn = _connect(path)
    try:
        for i, st in enumerate(_statements(sql)):
            if i >= 50:
                results.append({"error": "stopped after 50 statements"})
                break
            entry = {"sql": st[:200] + ("…" if len(st) > 200 else "")}
            try:
                cur = conn.execute(st, params if params is not None and i == 0 else ()) if params is not None and i == 0 \
                    else conn.execute(st)
                if cur.description:
                    cols = [c[0] for c in cur.description]
                    rows = cur.fetchmany(limit + 1)
                    entry.update({"columns": cols, "rows": [list(r) for r in rows[:limit]],
                                  "row_count": len(rows[:limit]), "more_rows": len(rows) > limit})
                else:
                    entry.update({"changes": cur.rowcount if cur.rowcount >= 0 else 0,
                                  "last_row_id": cur.lastrowid if cur.lastrowid else None})
            except (sqlite3.DatabaseError, sqlite3.ProgrammingError, ValueError) as e:
                msg = str(e)
                if "interrupted" in msg:
                    msg = "the statement took over 15 s and was stopped"
                elif "not authorized" in msg:
                    msg = "that is not allowed here (ATTACH and file functions are disabled)"
                entry["error"] = msg
                results.append(entry)
                break
            results.append(entry)
    finally:
        conn.close()
    size = path.stat().st_size if path.exists() else 0
    if size > MAX_DB:
        raise ToolError("the database is over 256 MB; drop tables or use another database")
    return {"database": path.stem, "results": results, "database_bytes": size}


def sql_import(args: dict, user=None) -> dict:
    path = _db_path(user, args)
    table = (args.get("table") or "").strip()
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", table):
        raise ToolError("table is a plain SQL identifier, e.g. sales")
    text = args.get("csv")
    if not isinstance(text, str) and args.get("project") and args.get("path"):
        project = _project_dir(user, args, create=False)
        p = _inside(project, args["path"], must_exist=True)
        if p.stat().st_size > 64 * 1024 * 1024:
            raise ToolError("the file is over 64 MB")
        text = p.read_text(encoding="utf-8", errors="replace")
    if not isinstance(text, str) or not text.strip():
        raise ToolError("give csv (the text) or a project and path of a CSV file in the workspace")
    delim = args.get("delimiter") or ("\t" if text.count("\t") > text.count(",") else ",")
    rows = list(csv.reader(io.StringIO(text), delimiter=delim[:1]))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise ToolError("the CSV has no rows")
    header = args.get("header", True)
    if header:
        cols = [re.sub(r"\W+", "_", c.strip()).strip("_") or f"col{i + 1}" for i, c in enumerate(rows[0])]
        rows = rows[1:]
    else:
        cols = [f"col{i + 1}" for i in range(max(len(r) for r in rows))]
    seen, uniq = set(), []
    for c in cols:
        base, k = c, 1
        while c.lower() in seen:
            k += 1
            c = f"{base}_{k}"
        seen.add(c.lower())
        uniq.append(c)
    cols = uniq

    def typed(v):
        if v is None or v == "":
            return None
        try:
            return int(v)
        except ValueError:
            try:
                return float(v)
            except ValueError:
                return v
    width = len(cols)
    data = [[typed(c) for c in (r + [None] * width)[:width]] for r in rows]
    kinds = []
    for i in range(width):
        vals = [r[i] for r in data if r[i] is not None]
        kinds.append("INTEGER" if vals and all(isinstance(x, int) for x in vals)
                     else "REAL" if vals and all(isinstance(x, (int, float)) for x in vals) else "TEXT")
    conn = _connect(path, 60)
    try:
        if args.get("replace"):
            conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        conn.execute(f'CREATE TABLE IF NOT EXISTS "{table}" (' + ", ".join(f'"{c}" {k}' for c, k in zip(cols, kinds)) + ")")
        conn.execute("BEGIN")
        conn.executemany(f'INSERT INTO "{table}" VALUES (' + ",".join("?" * width) + ")", data)
        conn.execute("COMMIT")
    finally:
        conn.close()
    return {"database": path.stem, "table": table, "columns": [{"name": c, "type": k} for c, k in zip(cols, kinds)],
            "rows_inserted": len(data), "note": f'query it with run_sql, e.g. SELECT * FROM "{table}" LIMIT 10'}


# ── browser ─────────────────────────────────────────────────────────────────

_STEP_ACTIONS = ("goto", "click", "fill", "type", "press", "select", "check", "uncheck", "hover", "wait",
                 "scroll", "eval", "back")


def browse(args: dict, user=None) -> dict:
    url = (args.get("url") or "").strip()
    steps = args.get("steps") or []
    if isinstance(steps, dict):
        steps = [steps]
    if not isinstance(steps, list) or len(steps) > 40:
        raise ToolError("steps is a list of up to 40 actions")
    if url:
        url = _check_public(url)
    elif not (steps and (steps[0] or {}).get("action") == "goto"):
        raise ToolError("url is required")
    clean = []
    for s in steps:
        if not isinstance(s, dict) or (s.get("action") or "") not in _STEP_ACTIONS:
            raise ToolError("each step is {action: one of " + ", ".join(_STEP_ACTIONS) + ", selector?, text?, key?, ms?, url?}")
        if s.get("action") == "goto":
            s["url"] = _check_public(str(s.get("url") or ""))
        clean.append({k: s[k] for k in ("action", "selector", "text", "key", "ms", "url", "value") if k in s})
    payload = {"url": url, "steps": clean, "screenshot": bool(args.get("screenshot", True)),
               "full_page": bool(args.get("full_page", False)), "wait_ms": int(_num(args.get("wait_ms"), "wait_ms", 0, 15000, 0)),
               "width": int(_num(args.get("width"), "width", 320, 1920, 1280)),
               "height": int(_num(args.get("height"), "height", 320, 3000, 800)),
               "text": bool(args.get("text", True)), "max_text": int(_num(args.get("max_text"), "max_text", 500, 60000, 15000)),
               "selector": args.get("selector") if isinstance(args.get("selector"), str) else None,
               "mobile": bool(args.get("mobile", False))}
    image = browser_image()
    r = _run(["python3", "/opt/browse.py"], user=None, net=True, timeout=120, stdin=json.dumps(payload),
             image=image, memory="2g", workdir="/tmp", extra=["--shm-size=512m", "--ipc=private"], raw=True)
    if r.get("timed_out"):
        raise ToolError("the browser took over 120 s")
    try:
        out = json.loads(r["stdout"].strip().split("\n")[-1])
    except (ValueError, IndexError):
        raise ToolError("the browser failed: " + (r.get("stderr") or r.get("stdout") or "")[-600:])
    if out.get("fatal"):
        raise ToolError(out["fatal"])
    shot = out.pop("screenshot", None)
    if shot:
        path, url_ = _generated(user, ".png", "page")
        path.write_bytes(base64.b64decode(shot))
        out["screenshot_url"] = url_
        out["markdown"] = f"![screenshot]({url_})"
    return out


# ── definitions and dispatch ────────────────────────────────────────────────

_P = {"type": "string", "description": "Project name (lowercase, digits, - or _). Default 'scratch'."}
_PATH = {"type": "string", "description": "Path inside the project, e.g. src/app.py."}

DEFINITIONS = [
    _fn("workspace_list",
        "List the account's code projects, or the files in one. A project is a folder that persists "
        "between chats; files in it can be read, edited, run and exported. Use this before guessing "
        "what exists.",
        {"project": {"type": "string", "description": "Omit to list projects."}, "path": {"type": "string", "description": "A sub-folder to list."}}),
    _fn("workspace_read",
        "Read a text file from a project, with line numbers via start_line/end_line for long files.",
        {"project": _P, "path": _PATH, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
        required=["project", "path"]),
    _fn("workspace_write",
        "Create or overwrite a file in a project (folders are made as needed). Writing to a new "
        "project name creates the project. Prefer workspace_edit for small changes to a big file.",
        {"project": _P, "path": _PATH, "content": {"type": "string"}}, required=["project", "path", "content"]),
    _fn("workspace_edit",
        "Replace one exact passage of a file with new text. old must occur exactly once (set all=true "
        "to replace every occurrence). Read the file first and copy old verbatim, whitespace included.",
        {"project": _P, "path": _PATH, "old": {"type": "string"}, "new": {"type": "string"}, "all": {"type": "boolean"}},
        required=["project", "path", "old", "new"]),
    _fn("workspace_delete",
        "Delete a file or folder in a project, or the whole project (no path, confirm=true).",
        {"project": _P, "path": _PATH, "confirm": {"type": "boolean"}}, required=["project"]),
    _fn("workspace_grep",
        "Search a project's files for a regular expression; file, line and text of each hit.",
        {"project": _P, "pattern": {"type": "string"}, "glob": {"type": "string", "description": "Only files matching, e.g. *.py or src/**"},
         "ignore_case": {"type": "boolean"}, "max_results": {"type": "integer"}}, required=["project", "pattern"]),
    _fn("workspace_run",
        "Run a shell command in a project inside the sandbox (bash, Python 3.12 with numpy/pandas/"
        "sympy/matplotlib/pytest, Node 24, git, ruff, black, prettier, shellcheck, sqlite3; the "
        "account's installed packages; no network; 2 CPUs, 2 GB, a timeout). The project is at /work "
        "and is the working directory; files it writes stay in the project.",
        {"project": _P, "command": {"type": "string"}, "stdin": {"type": "string"},
         "timeout_s": {"type": "integer", "description": "Up to 600 (default 60)."}}, required=["project", "command"]),
    _fn("workspace_export",
        "Zip a project (without node_modules) for the user to download.",
        {"project": _P}, required=["project"]),
    _fn("install_packages",
        "Install packages for the sandbox: pip (wheels only, into the account's package folder that "
        "run_python and every project see) or npm (into a project's node_modules, scripts disabled). "
        "The only sandbox step with network access.",
        {"manager": {"type": "string", "enum": ["pip", "npm"]},
         "packages": {"type": "array", "items": {"type": "string"}, "description": "Names, optionally with versions: requests, 'fastapi>=0.110', express@4."},
         "project": {"type": "string", "description": "For npm: the project to install into."},
         "dev": {"type": "boolean", "description": "npm: save as a dev dependency."}}, required=["manager", "packages"]),
    _fn("git",
        "Git on a project: clone (an https URL or owner/name on GitHub; the project is named after the "
        "repo unless given), init, status, diff (staged, ref, files), log (count, ref), add (files), "
        "commit (message; files, else everything), branch (branch to create and switch, else list), "
        "checkout (ref or files), fetch, pull, push (needs the deck's GitHub token and the admin's "
        "permission), remote (url to set origin), patch (a downloadable .patch of the diff, or of commits "
        "since ref with commits=true).",
        {"action": {"type": "string", "enum": list(_GIT_ACTIONS)}, "project": _P,
         "url": {"type": "string"}, "message": {"type": "string"}, "files": {"type": "array", "items": {"type": "string"}},
         "branch": {"type": "string"}, "ref": {"type": "string"}, "staged": {"type": "boolean"},
         "count": {"type": "integer"}, "depth": {"type": "integer"}, "commits": {"type": "boolean"},
         "set_upstream": {"type": "boolean"}, "rebase": {"type": "boolean"}}, required=["action"]),
    _fn("diff_text",
        "A unified diff between two texts (a, b) or two project files (project, path_a, path_b), with "
        "line counts and a similarity ratio.",
        {"a": {"type": "string"}, "b": {"type": "string"}, "name_a": {"type": "string"}, "name_b": {"type": "string"},
         "project": {"type": "string"}, "path_a": {"type": "string"}, "path_b": {"type": "string"},
         "context": {"type": "integer", "description": "Context lines (default 3)."}}),
    _fn("apply_patch",
        "Apply a unified diff to a project's files (checked first; nothing changes if any hunk fails).",
        {"project": _P, "patch": {"type": "string"}, "strip": {"type": "integer", "description": "Path components to strip (default 1, as git diffs need)."},
         "reverse": {"type": "boolean"}}, required=["project", "patch"]),
    _fn("lint_code",
        "Lint code or a project file/folder: ruff for Python, shellcheck for shell, a syntax check for "
        "JavaScript, prettier --check for TypeScript/CSS/HTML/Markdown, validity for JSON and YAML. Give "
        "code with language, or project and path.",
        {"code": {"type": "string"}, "language": {"type": "string"}, "project": {"type": "string"}, "path": {"type": "string"}}),
    _fn("format_code",
        "Format code or a project file/folder: ruff (or black) for Python, prettier for JavaScript, "
        "TypeScript, JSON, YAML, CSS, HTML, Markdown. Inline code comes back formatted; a project file is "
        "rewritten in place unless write=false.",
        {"code": {"type": "string"}, "language": {"type": "string"}, "project": {"type": "string"}, "path": {"type": "string"},
         "formatter": {"type": "string", "enum": ["ruff", "black"]}, "write": {"type": "boolean"}}),
    _fn("run_tests",
        "Run a project's tests in the sandbox: pytest for Python, npm test for Node, or a given command; "
        "pass/fail, a summary line and the tail of the output.",
        {"project": _P, "command": {"type": "string"}, "path": {"type": "string", "description": "A test file or folder to limit the run to."},
         "timeout_s": {"type": "integer", "description": "Up to 600 (default 120)."}}, required=["project"]),
    _fn("test_regex",
        "Test a regular expression against sample text: every match with its span and groups, the "
        "result of a replacement, an optional split. Python re; the note explains how JavaScript differs.",
        {"pattern": {"type": "string"}, "text": {"type": "string"}, "flags": {"type": "string", "description": "Any of i m s x."},
         "replacement": {"type": "string"}, "split": {"type": "boolean"}, "max_matches": {"type": "integer"}},
        required=["pattern", "text"]),
    _fn("package_info",
        "Look up a package on PyPI, npm, crates.io or the Go module proxy: latest version and date, "
        "summary, license, homepage, docs and repository links, dependencies, the install command. Use it "
        "instead of guessing a version or an API's existence; fetch_url reads the docs page it points to.",
        {"name": {"type": "string"}, "ecosystem": {"type": "string", "enum": ["pypi", "npm", "crates", "go"]},
         "version": {"type": "string", "description": "A specific version (PyPI, npm)."}}, required=["name"]),
    _fn("python_help",
        "The built-in documentation (pydoc) of a Python module, class or function available in the "
        "sandbox: signatures, docstrings, methods. E.g. pathlib.Path, pandas.DataFrame.merge, re.sub.",
        {"name": {"type": "string"}}, required=["name"]),
    _fn("json_yaml",
        "Work with JSON and YAML text: validate (error with line and column), validate_yaml, format, "
        "minify, to_yaml, from_yaml, outline (the structure of big data), query (JMESPath), "
        "validate_schema (JSON Schema).",
        {"action": {"type": "string", "enum": ["validate", "validate_yaml", "format", "minify", "to_yaml", "from_yaml", "outline", "query", "validate_schema"]},
         "data": {"type": "string"}, "query": {"type": "string"}, "schema": {"type": "string"},
         "indent": {"type": "integer"}, "sort_keys": {"type": "boolean"}}, required=["action", "data"]),
    _fn("run_sql",
        "Run SQL on the account's SQLite scratch database (several statements allowed; rows come back "
        "for queries, change counts for the rest). '.tables', '.schema' and '.databases' list what is "
        "there. Data persists between chats. ATTACH and file functions are disabled.",
        {"sql": {"type": "string"}, "database": {"type": "string", "description": "Name (default 'scratch'); a new name makes a new database."},
         "params": {"type": "array", "items": {}, "description": "Values for ? placeholders in the first statement."},
         "max_rows": {"type": "integer", "description": "Rows returned per query, up to 1000 (default 200)."}}, required=["sql"]),
    _fn("sql_import",
        "Load CSV into a table of the scratch database, from text or from a CSV file in a project; "
        "column types are inferred.",
        {"table": {"type": "string"}, "csv": {"type": "string"}, "project": {"type": "string"}, "path": {"type": "string"},
         "database": {"type": "string"}, "header": {"type": "boolean", "description": "First row holds column names (default true)."},
         "delimiter": {"type": "string"}, "replace": {"type": "boolean", "description": "Drop the table first."}},
        required=["table"]),
    _fn("browse",
        "Open a web page in a real headless browser, optionally act on it, and get its text, title, links "
        "and a screenshot (shown in the chat). Steps run in order: goto {url}, click {selector}, fill "
        "{selector, text}, type, press {key}, select {selector, value}, check, uncheck, hover, wait {ms or "
        "selector}, scroll {text: bottom|top or ms pixels}, eval {text: JS expression}, back. Selectors are "
        "CSS or Playwright text= selectors. For plain reading, fetch_url is cheaper; use this for pages "
        "that need JavaScript, for interaction, or to see how a page looks.",
        {"url": {"type": "string"}, "steps": {"type": "array", "items": {"type": "object"}},
         "screenshot": {"type": "boolean", "description": "Default true."}, "full_page": {"type": "boolean"},
         "selector": {"type": "string", "description": "Return only this element's text."},
         "wait_ms": {"type": "integer", "description": "Extra wait after loading, up to 15000."},
         "width": {"type": "integer"}, "height": {"type": "integer"}, "mobile": {"type": "boolean"},
         "max_text": {"type": "integer"}}, required=["url"]),
]

RUN = {"workspace_list": workspace_list, "workspace_read": workspace_read, "workspace_write": workspace_write,
       "workspace_edit": workspace_edit, "workspace_delete": workspace_delete, "workspace_grep": workspace_grep,
       "workspace_run": workspace_run, "workspace_export": workspace_export, "install_packages": install_packages,
       "git": git, "diff_text": diff_text, "apply_patch": apply_patch, "lint_code": lint_code,
       "format_code": format_code, "run_tests": run_tests, "test_regex": test_regex, "package_info": package_info,
       "python_help": python_help, "json_yaml": json_yaml, "run_sql": run_sql, "sql_import": sql_import,
       "browse": browse, "run_python": run_python}
# every coding tool but these takes the calling account
PER_USER = set(RUN) - {"test_regex", "package_info", "json_yaml"}
DOCKER_TOOLS = {"workspace_run", "workspace_export", "install_packages", "git", "apply_patch", "lint_code",
                "format_code", "run_tests", "python_help", "browse", "run_python"}

NEEDS = {
    "run_python": "Docker on the deck (the sandbox image builds itself on first use)",
    **{n: "Docker on the deck (the sandbox image builds itself on first use)"
       for n in ("workspace_run", "git", "apply_patch", "lint_code", "format_code", "run_tests", "python_help")},
    "workspace_export": "nothing",
    "install_packages": "Docker, and Sandbox Package Installs on under Settings → Chat Tools",
    "browse": "Docker on the deck (the browser image, about 2 GB, builds itself on first use)",
    "run_sql": "nothing", "sql_import": "nothing",
}


def offered(name: str) -> bool:
    if name == "install_packages" and not getattr(config, "SANDBOX_INSTALLS", True):
        return False
    if name in DOCKER_TOOLS and name != "workspace_export":
        return shutil.which("docker") is not None
    return True
