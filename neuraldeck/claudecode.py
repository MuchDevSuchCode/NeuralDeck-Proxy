"""Claude Code as a chat tool: ask Anthropic's agent a question.

The ``claude_code`` tool runs the Claude Code program installed on this
machine (``claude -p``), unmodified, and hands its answer back to the chat
model. Each account uses its own Claude Code sign-in, so the account that
asked is the one whose Claude plan is used:

* an account signs in once, in a terminal on this machine, with the
  command the Account dialog shows. The sign-in is Claude Code's own
  (``claude auth login``) into a folder that belongs to that account;
  NeuralDeck never sees or stores the credentials, it only tells the
  program which folder to use;
* the account named in Settings → Tool Integrations → Claude Code Account
  uses this machine's existing Claude Code sign-in (``~/.claude``).

It runs with no tools of its own (no shell, no file access, no MCP
servers) and in an empty folder, so a chat cannot reach this machine
through it. The chat asks before each call.
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import config

ROOT = config.DATA_DIR / "claude-code"
TIMEOUT = 600
MAX_PROMPT = 200_000
_status = {}              # config dir -> (monotonic ts, dict)
_lock = threading.Lock()
_running = {}             # account -> count


def binary() -> str:
    b = (getattr(config, "CLAUDE_BIN", "") or "").strip()
    if b:
        return b if os.path.isfile(b) else ""
    return shutil.which("claude") or next(
        (p for p in (os.path.expanduser("~/.local/bin/claude"), "/usr/local/bin/claude") if os.path.isfile(p)), "")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name or "")[:64]


def owner() -> str:
    return (getattr(config, "CLAUDE_CODE_ACCOUNT", "") or "").strip()


def config_dir(name: str):
    """The folder Claude Code keeps this account's sign-in in; None for the
    account that uses the machine's own."""
    if name and name == owner():
        return None
    return ROOT / "accounts" / _safe(name)


def _env(name: str) -> dict:
    # nothing of a surrounding Claude Code session, and no API key: the
    # point is the account's own plan sign-in
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CLAUDE", "ANTHROPIC_")) and k not in ("NODE_OPTIONS",)}
    d = config_dir(name)
    if d is not None:
        env["CLAUDE_CONFIG_DIR"] = str(d)
    env.update(NO_COLOR="1", DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
    return env


def status(name: str, fresh: bool = False) -> dict:
    """Whether Claude Code is here and this account is signed in to it."""
    b = binary()
    d = config_dir(name)
    out = {"installed": bool(b), "signed_in": False, "shared": d is None, "plan": None,
           "login_command": None if d is None or not b else f"CLAUDE_CONFIG_DIR='{d}' '{b}' auth login"}
    if not b or not name:
        return out
    key = str(d)
    hit = _status.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < 120:
        return {**out, **hit[1]}
    got = {"signed_in": False, "plan": None}
    try:
        if d is not None:
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
        r = subprocess.run([b, "auth", "status", "--json"], env=_env(name), capture_output=True,
                           text=True, timeout=20, stdin=subprocess.DEVNULL)
        st = json.loads(r.stdout)
        got = {"signed_in": bool(st.get("loggedIn")),
               "plan": st.get("subscriptionType") or st.get("authMethod")}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    _status[key] = (time.monotonic(), got)
    return {**out, **got}


def ask(name: str, prompt: str, model: str = "") -> dict:
    """One question to Claude Code, as this account. Raises RuntimeError
    with a line for the chat model."""
    b = binary()
    if not b:
        raise RuntimeError("Claude Code is not installed on this machine")
    if not status(name)["signed_in"]:
        raise RuntimeError("this account is not signed in to Claude Code (Account dialog → Claude Code)")
    prompt = (prompt or "").strip()
    if not prompt:
        raise RuntimeError("give a prompt")
    if len(prompt) > MAX_PROMPT:
        raise RuntimeError(f"the prompt is over {MAX_PROMPT} characters")
    with _lock:
        if _running.get(name, 0) >= 2:
            raise RuntimeError("two Claude Code calls are already running for this account")
        _running[name] = _running.get(name, 0) + 1
    work = ROOT / "work" / _safe(name)
    try:
        work.mkdir(parents=True, exist_ok=True)
        argv = [b, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
                "--no-session-persistence"]
        if model and re.fullmatch(r"[A-Za-z0-9._\[\]-]{1,64}", model):
            argv += ["--model", model]
        t0 = time.monotonic()
        try:
            r = subprocess.run(argv, input=prompt, env=_env(name), cwd=str(work), capture_output=True,
                               text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Claude Code did not answer within {TIMEOUT // 60} minutes")
        except OSError as e:
            raise RuntimeError(f"Claude Code could not be started: {e}")
        try:
            out = json.loads(r.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            tail = (r.stderr or r.stdout or "").strip().splitlines()
            raise RuntimeError("Claude Code failed: " + (tail[-1][:300] if tail else f"exit {r.returncode}"))
        if out.get("is_error") or r.returncode != 0:
            _status.pop(str(config_dir(name)), None)     # perhaps signed out since
            raise RuntimeError("Claude Code: " + str(out.get("result") or out.get("subtype") or "failed")[:500])
        return {"answer": out.get("result") or "", "seconds": round(time.monotonic() - t0, 1),
                "model": next(iter(out.get("modelUsage") or {}), None)}
    finally:
        with _lock:
            _running[name] -= 1
