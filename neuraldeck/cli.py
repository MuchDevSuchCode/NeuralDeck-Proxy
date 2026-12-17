"""Command line entry point: `neuraldeck <command>`."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time


def _doctor() -> int:
    """Print what this machine looks like to NeuralDeck, and what is missing."""
    from . import config, launcher, models, procs, services, sysinfo
    from . import BUILD
    print("NeuralDeck configuration")
    print("=" * 56)
    print(f"  {'version':<16} {BUILD['version']}" + (f" ({BUILD['commit']})" if BUILD["commit"] else ""))
    for k, v in config.summary().items():
        if k == "config_error":
            if v:
                print(f"  {'CONFIG ERROR':<16} {v}")
            continue
        if isinstance(v, (list, dict)):
            v = json.dumps(v, indent=None)
        print(f"  {k:<16} {v}")

    print("\nHardware")
    print("=" * 56)
    g = sysinfo.gpu()
    print(f"  cpu              {sysinfo.cpu_name()}")
    temp, volts = sysinfo.cpu_metrics()
    print(f"  cpu temp         {temp if temp is not None else 'unavailable'}")
    print(f"  gpu              {g.get('name') or 'not detected'}")
    print(f"  gpu probes       {', '.join(g.get('sources') or []) or 'none'}")
    vt = g.get("vram_total_bytes")
    print(f"  vram             {vt / 1024**3:.1f} GiB" if vt else
          "  vram             unknown (set NEURALDECK_VRAM_TOTAL_GB)")

    print("\nBinaries")
    print("=" * 56)
    ok = True
    for label, binary in config.BACKENDS.items():
        found = os.path.isfile(binary) or shutil.which(binary)
        kind = config.backend_kind(binary)
        if kind == "vllm":
            # a vllm script that exists can still fail to import (a broken
            # env); running it is the only real check
            ver = launcher.vllm_version(binary) if found else None
            ok = ok and bool(ver)
            state = "ok " if ver else ("BROKEN" if found else "MISSING")
            print(f"  vllm             [{state}] {label}: {binary}")
            if found:
                print(f"                   version: "
                      f"{ver or '`vllm --version` failed or timed out'}")
            continue
        if kind == "crucible":
            root = launcher.crucible_root(binary) if found else None
            engine = root and (root / "build" / "engine" / "crucible-qwen4").is_file()
            ok = ok and bool(engine)
            state = "ok " if engine else ("NO ENGINE" if found else "MISSING")
            print(f"  crucible         [{state}] {label}: {binary}")
            if found:
                print(f"                   python: {launcher.crucible_python(binary)}")
                if not engine:
                    print(f"                   run `make qwen4-engine` in {root}")
            continue
        ok = ok and bool(found)
        print(f"  llama-server     [{'ok ' if found else 'MISSING'}] {label}: {binary}")
        if found:
            c = launcher.caps(binary)
            feats = [k for k in ("spec_type", "reasoning_budget", "mmproj",
                                 "embeddings", "jinja") if c.get(k)]
            print(f"                   supports: {', '.join(feats) or 'unknown'}")
    for label, path in (("whisper-server", config.WHISPER_BIN),
                        ("whisper model", config.WHISPER_MODEL),
                        ("ffmpeg", config.FFMPEG)):
        found = os.path.isfile(path) or shutil.which(path)
        note = "" if found else "  (optional)"
        print(f"  {label:<16} [{'ok ' if found else 'missing'}] {path}{note}")

    print("\nModels")
    print("=" * 56)
    found = models.discover()
    for m in found[:20]:
        flags = "".join(c if m[k] else "·" for c, k in
                        (("V", "vision"), ("M", "mtp"), ("T", "thinking"),
                         ("E", "embed")))
        fmt = (f"  (safetensors{', ' + m['quant'] if m.get('quant') else ''})"
               if m.get("format") == "hf" else "")
        print(f"  [{flags}] {m['vram_bytes'] / 1024**3:6.1f} GiB  {m['name']}{fmt}")
    if len(found) > 20:
        print(f"  … and {len(found) - 20} more")
    if not found:
        print(f"  none found in {config.MODEL_DIRS}")

    print("\nRunning")
    print("=" * 56)
    for inst in procs.llama_instances():
        print(f"  :{inst['port']} {inst['backend']:<16} {inst['alias']}"
              f"  ({inst.get('kind', 'llama.cpp')})")
    for name, svc in services.snapshot().items():
        print(f"  :{svc['port']} {name:<16} {'running' if svc['up'] else 'stopped'}")
    return 0 if ok else 1


def _open_when_ready(host: str, port: int, timeout: float = 90.0) -> None:
    """Open the dashboard in a browser once it answers.

    Used by the installers so the first run lands on the page instead of a
    URL the user has to copy out of a terminal. A wildcard bind is reached
    on localhost; a specific address is only reachable at that address.
    """
    import socket
    import threading
    import time
    import webbrowser

    host = (host or "").strip()
    if host in ("", "0.0.0.0", "::", "[::]"):
        probe, shown = "127.0.0.1", "localhost"
    else:
        probe = host
        shown = f"[{host}]" if ":" in host else host

    def wait():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                socket.create_connection((probe, port), timeout=0.5).close()
            except OSError:
                time.sleep(0.5)
                continue
            webbrowser.open(f"http://{shown}:{port}/")
            return

    threading.Thread(target=wait, daemon=True).start()


def _run_all(args) -> int:
    """Proxy as a child, deck in the foreground: one command for the stack."""
    from . import config, services
    if getattr(args, "open", False):
        _open_when_ready(config.DECK_HOST, config.DECK_PORT)
    child = None
    if not args.no_proxy:
        try:
            info = services.start("proxy")
            print(f"proxy started (pid {info['pid']}) -> {info['log']}", flush=True)
            child = info["pid"]
        except RuntimeError:
            print("proxy already running", flush=True)
        except Exception as e:
            print(f"could not start the proxy: {e}", file=sys.stderr)
    try:
        from .deck import main as deck_main
        deck_main()
    finally:
        if child and args.stop_proxy:
            from . import procs
            procs.stop_pid(child)
    return 0


LAUNCH_TOKEN = "neuraldeck launch"
AGENTS = {"claude": "Claude Code", "codex": "Codex CLI", "env": "print the settings for any other tool"}


def _launch_token() -> str:
    """The proxy token the launched tools use: one token of its own, made
    the first time, so it shows up by name in the token list and the usage
    tally. Empty while the proxy takes requests without one."""
    from . import tokens
    if not tokens.required():
        return ""
    for row in tokens.list_tokens():
        if row["name"] == LAUNCH_TOKEN and not row.get("user"):
            secret = tokens.secret(row["id"])
            if secret:
                return secret
    return tokens.create(LAUNCH_TOKEN)[1]


def _launch_model(base: str, token: str, asked: str):
    """(model, note). Without --model: the chat model being served, when
    there is exactly one way to read that."""
    import httpx
    try:
        r = httpx.get(f"{base}/v1/models", timeout=10.0,
                      headers={"Authorization": f"Bearer {token}"} if token else {})
        r.raise_for_status()
        listed = [m.get("id") for m in r.json().get("data", []) if m.get("id")]
    except (httpx.HTTPError, ValueError) as e:
        raise SystemExit(f"the proxy at {base} did not answer ({type(e).__name__}): is NeuralDeck running?")
    if asked:
        return asked, (None if asked in listed else
                       f"note: '{asked}' is not being served right now; it will work once it is "
                       "(or at once, with load on request)")
    from . import procs
    local = [i.get("alias") for i in procs.llama_instances()
             if i.get("alias") and not i.get("embeddings")]
    chat = [m for m in listed if m in local] or local
    if not chat:
        raise SystemExit("no chat model is being served: launch one in the dashboard, or name one with --model "
                         + (f"(the proxy lists: {', '.join(listed)})" if listed else ""))
    return chat[0], (f"note: several models are serving; using {chat[0]} (pick another with --model: "
                     f"{', '.join(chat[1:])})" if len(chat) > 1 else None)


def _launch_ctx(base: str, token: str, model: str):
    """The model's context window in tokens, when the proxy can say."""
    import httpx
    try:
        r = httpx.get(f"{base}/props", params={"model": model}, timeout=10.0,
                      headers={"Authorization": f"Bearer {token}"} if token else {})
        n = (r.json().get("default_generation_settings") or {}).get("n_ctx") if r.status_code == 200 else None
        return n if isinstance(n, int) and n > 0 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def _launch(args) -> int:
    """Start a coding agent against this proxy, with everything it needs set."""
    from . import config
    base = f"http://127.0.0.1:{config.PROXY_PORT}"
    token = _launch_token()
    model, note = _launch_model(base, token, args.model)
    small = args.small_model or model
    if note:
        print(note, file=sys.stderr)
    env = dict(os.environ)
    ctx = _launch_ctx(base, token, model) if args.agent in ("claude", "codex") else None
    if args.agent == "claude":
        sets = {"ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": token or "none",
                "ANTHROPIC_MODEL": model, "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
                "ANTHROPIC_DEFAULT_SONNET_MODEL": model, "ANTHROPIC_DEFAULT_HAIKU_MODEL": small,
                # the update check, telemetry and error reports go to Anthropic, not here
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
        if ctx:
            # or it assumes a window far larger than a local model's and never compacts in time
            sets["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(ctx)
        env.pop("ANTHROPIC_API_KEY", None)       # it would win over the token above
        argv = ["claude", *args.rest]
    elif args.agent == "codex":
        # a profile of its own beside the user's config.toml, which is left alone
        home = os.environ.get("CODEX_HOME") or os.path.join(os.path.expanduser("~"), ".codex")
        os.makedirs(home, exist_ok=True)
        profile = os.path.join(home, "neuraldeck.config.toml")
        with open(profile, "w", encoding="utf-8") as f:
            f.write("# Written by `neuraldeck launch codex`; rewritten on every launch.\n"
                    f"model = {json.dumps(model)}\n"
                    + (f"model_context_window = {ctx}\n" if ctx else "")
                    + 'model_provider = "neuraldeck"\n\n'
                    "[model_providers.neuraldeck]\n"
                    'name = "NeuralDeck"\n'
                    f'base_url = "{base}/v1"\n'
                    'env_key = "NEURALDECK_API_KEY"\n'
                    'wire_api = "responses"\n')
        sets = {"NEURALDECK_API_KEY": token or "none"}
        argv = ["codex", "-p", "neuraldeck", *args.rest]
    else:
        sets = {"OPENAI_BASE_URL": f"{base}/v1", "OPENAI_API_KEY": token or "none",
                "ANTHROPIC_BASE_URL": base, "ANTHROPIC_AUTH_TOKEN": token or "none",
                "OLLAMA_HOST": base, "NEURALDECK_MODEL": model}
        argv = None
    if argv is None or args.print_env:
        # for `eval "$(neuraldeck launch env)"`: the token is printed, on purpose
        for k, v in sets.items():
            print(f"export {k}={json.dumps(v)}")
        return 0
    if not shutil.which(argv[0]):
        raise SystemExit(f"'{argv[0]}' is not installed (or not on PATH)")
    print(f"{AGENTS[args.agent]} → {base} · model {model}"
          + (f" · background model {small}" if args.agent == "claude" and small != model else ""),
          file=sys.stderr)
    env.update(sets)
    if os.name == "nt":
        return subprocess.call(argv, env=env)
    os.execvpe(argv[0], argv, env)


def _ensure_streams() -> None:
    """Give pythonw somewhere to write.

    Under pythonw.exe (the Start Menu shortcut) sys.stdout and sys.stderr
    are None, and the first print — or uvicorn configuring its log
    formatter — would kill the process before the page ever loads, with
    no window to show why. Send both to deck.log in the log directory.
    """
    if sys.stdout is not None and sys.stderr is not None:
        # a Windows console or log file may be cp1252, which cannot take the
        # arrows and dashes in the banners; never let a print end the deck
        for s in (sys.stdout, sys.stderr):
            if hasattr(s, "reconfigure"):
                try:
                    s.reconfigure(encoding="utf-8", errors="replace")
                except (ValueError, OSError):
                    pass
        return
    try:
        from . import config
        sink = open(config.LOG_DIR / "deck.log", "a", encoding="utf-8",
                    buffering=1)
    except Exception:
        sink = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = sink
    if sys.stderr is None:
        sys.stderr = sink


def main(argv=None) -> int:
    _ensure_streams()
    p = argparse.ArgumentParser(
        prog="neuraldeck",
        description="Local LLM dashboard, prompt lab, benchmarks and "
                    "multimodal proxy for llama.cpp.")
    from . import BUILD
    p.add_argument("--version", action="version",
                   version="neuraldeck " + BUILD["version"] + (f" ({BUILD['commit']})" if BUILD["commit"] else ""))
    sub = p.add_subparsers(dest="cmd")

    p_all = sub.add_parser("up", help="start the proxy and the dashboard (default)")
    p_all.add_argument("--no-proxy", action="store_true",
                       help="dashboard only; leave the proxy alone")
    p_all.add_argument("--stop-proxy", action="store_true",
                       help="stop the proxy again when the dashboard exits")
    p_all.add_argument("--open", action="store_true",
                       help="open the dashboard in a browser once it is up")

    p_deck = sub.add_parser("deck", help="dashboard only")
    p_deck.add_argument("--open", action="store_true",
                        help="open the dashboard in a browser once it is up")
    sub.add_parser("proxy", help="multimodal proxy only")
    sub.add_parser("doctor", help="show what this machine looks like to NeuralDeck")
    p_launch = sub.add_parser(
        "launch", help="start a coding agent (claude, codex) against this proxy",
        description="Start a coding agent with its address, token and model already set to "
                    "this machine's proxy. Arguments after -- go to the agent itself.")
    p_launch.add_argument("agent", choices=sorted(AGENTS),
                          help="; ".join(f"{k}: {v}" for k, v in sorted(AGENTS.items())))
    p_launch.add_argument("--model", "-m", default="",
                          help="model, alias or router to use (default: the chat model being served)")
    p_launch.add_argument("--small-model", default="",
                          help="claude only: the model for its background requests (default: the same)")
    p_launch.add_argument("--print-env", action="store_true",
                          help="print the environment it would set, and do not start anything")

    # bare `neuraldeck` means `up`, which reads these without a subparser
    p.set_defaults(no_proxy=False, stop_proxy=False, open=False)

    # `neuraldeck launch claude -- <its own arguments>`: what follows the --
    # is the agent's, and argparse must not read it as ours
    argv = list(sys.argv[1:] if argv is None else argv)
    rest = []
    if argv[:1] == ["launch"] and "--" in argv:
        at = argv.index("--")
        argv, rest = argv[:at], argv[at + 1:]
    args = p.parse_args(argv)
    cmd = args.cmd or "up"

    if cmd == "deck":
        from . import config
        if getattr(args, "open", False):
            _open_when_ready(config.DECK_HOST, config.DECK_PORT)
        from .deck import main as deck_main
        deck_main()
        return 0
    if cmd == "proxy":
        from .proxy import main as proxy_main
        proxy_main()
        return 0
    if cmd == "doctor":
        return _doctor()
    if cmd == "launch":
        args.rest = rest
        return _launch(args)
    return _run_all(args)
