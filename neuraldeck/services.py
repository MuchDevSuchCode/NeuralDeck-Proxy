"""The other processes the deck can see and control.

Each service is described once: which port it answers on, how to recognize
it in the process table, where its log goes, and how to start it. Anything
without a start command is still watched — it just cannot be started from
the dashboard, which is the right behavior for something installed
elsewhere on the machine.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import psutil

from . import config, procs


def _python() -> str:
    return sys.executable or "python"


def _whisper_cmd() -> list:
    """whisper.cpp's own server, with an OpenAI-compatible route."""
    if not os.path.isfile(config.WHISPER_BIN):
        return []
    if not os.path.isfile(config.WHISPER_MODEL):
        return []
    return [config.WHISPER_BIN,
            "-m", config.WHISPER_MODEL,
            "--host", "0.0.0.0",
            "--port", str(config.WHISPER_PORT),
            "--inference-path", "/v1/audio/transcriptions",
            "--convert"]


def _sd_cmd() -> list:
    """stable-diffusion.cpp's server: the OpenAI images API on a local port.
    Needs the binary and a diffusion model; the text encoder and VAE are
    added when set (Z-Image, FLUX and friends need both)."""
    if not os.path.isfile(config.SD_BIN) or not os.path.isfile(config.SD_DIFFUSION_MODEL):
        return []
    cmd = [config.SD_BIN, "--diffusion-model", config.SD_DIFFUSION_MODEL,
           "--listen-ip", "127.0.0.1", "--listen-port", str(config.SD_PORT),
           "--steps", str(config.SD_STEPS), "--cfg-scale", str(config.SD_CFG_SCALE)]
    if config.SD_TEXT_ENCODER:
        cmd += ["--llm", config.SD_TEXT_ENCODER]
    if config.SD_VAE:
        cmd += ["--vae", config.SD_VAE]
    return cmd + list(config.SD_EXTRA_ARGS)


def music_ready() -> bool:
    """The Music tab is offered once the program and its models are set."""
    return bool(config.MUSIC_BIN) and os.path.isfile(config.MUSIC_BIN) \
        and os.path.isdir(config.MUSIC_MODELS)


def _music_cmd() -> list:
    """ACE Music's service in the foreground (`serve`), so the deck holds
    its pid and log. It binds loopback only; the deck relays to it."""
    if not music_ready():
        return []
    cmd = [config.MUSIC_BIN, "serve", "--port", str(config.MUSIC_PORT),
           "--models", config.MUSIC_MODELS]
    if config.MUSIC_OUT:
        cmd += ["--out", config.MUSIC_OUT]
    return cmd + list(config.MUSIC_EXTRA_ARGS)


MUSIC_TRASH = "deck:trash"


def _music_purge():
    """Remove the files of songs deleted on the Music tab (moved to the
    trash workspace), while the service is stopped and cannot hold them."""
    import json
    import re
    root = Path(config.MUSIC_OUT) / "versions"
    try:
        lib = json.loads((root / "library.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    trash = {w.get("id") for w in lib.get("workspaces", []) if w.get("name") == MUSIC_TRASH}
    trash.discard(None)
    trash.discard("default")
    if not trash:
        return
    for d in root.iterdir():
        if not (d.is_dir() and re.fullmatch(r"[0-9a-f]{8,64}", d.name)):
            continue
        try:
            song = json.loads((d / "song.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if song.get("workspace") in trash:
            shutil.rmtree(d, ignore_errors=True)


def _music_env() -> dict:
    env = {"ACEMUSIC_HOST": f"http://127.0.0.1:{config.MUSIC_PORT}"}
    if config.MUSIC_PYTHON:
        env["ACEMUSIC_PYTHON"] = config.MUSIC_PYTHON
    if config.MUSIC_VRAM_GIB > 0:
        env["ACEMUSIC_SIMULATE_VRAM_GIB"] = str(config.MUSIC_VRAM_GIB)
    return env


KOKORO_CONTAINER = "neuraldeck-kokoro"


def _tts_cmd() -> list:
    """The configured TTS server, or Kokoro in Docker when there is none
    and Docker is here. The container's 8880 is published on the TTS port,
    loopback only, so the proxy's default endpoint reaches it unchanged."""
    if config.TTS_CMD:
        return list(config.TTS_CMD)
    if config.TTS_KOKORO and shutil.which("docker"):
        return ["docker", "run", "--rm", "--name", KOKORO_CONTAINER,
                "-p", f"127.0.0.1:{config.TTS_PORT}:8880", config.TTS_KOKORO_IMAGE]
    return []


def _kokoro_rm():
    """Drop a container left behind (the deck restarted, the client was
    killed): it would hold the name and the port against the next start."""
    try:
        subprocess.run(["docker", "rm", "-f", KOKORO_CONTAINER], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=30)
    except Exception:
        pass


def registry() -> dict:
    """name -> descriptor, in the order the dashboard should list them."""
    out = {
        "proxy": {
            "label": "multimodal proxy",
            "port": config.PROXY_PORT,
            "needle": "neuraldeck.proxy",
            "log": config.PROXY_LOG,
            # Started as a module so its command line is unmistakable in the
            # process table — and so it can never match the deck's own.
            "cmd": [_python(), "-m", "neuraldeck.proxy"],
        },
        "whisper": {
            "label": "whisper-server",
            "port": config.WHISPER_PORT,
            "names": procs.WHISPER_NAMES,
            "needle": "whisper-server",
            "log": config.WHISPER_LOG,
            "cmd": _whisper_cmd(),
        },
    }
    # The whole command line is the needle: its last word alone is often
    # something generic ("--listen", "main.py") that other processes share.
    tts_cmd = _tts_cmd()
    if tts_cmd:
        kokoro = not config.TTS_CMD
        out["tts"] = {"label": "Kokoro TTS (Docker)" if kokoro else "TTS server",
                      "port": config.TTS_PORT, "needle": " ".join(tts_cmd),
                      "log": config.TTS_LOG, "cmd": tts_cmd,
                      "before_start": _kokoro_rm if kokoro else None,
                      "after_stop": _kokoro_rm if kokoro else None}
    if config.COMFY_CMD:
        out["comfy"] = {"label": "ComfyUI", "port": config.COMFY_PORT,
                        "needle": " ".join(config.COMFY_CMD),
                        "log": config.COMFY_LOG, "cmd": config.COMFY_CMD}
    if os.path.isfile(config.SD_BIN):
        out["sd"] = {"label": "sd-server (images)", "port": config.SD_PORT,
                     "needle": os.path.basename(config.SD_BIN) + " ",
                     "log": config.SD_LOG, "cmd": _sd_cmd()}
    if music_ready():
        out["music"] = {"label": "ACE Music", "port": config.MUSIC_PORT,
                        "needle": config.MUSIC_BIN + " serve", "log": config.MUSIC_LOG,
                        "cmd": _music_cmd(), "env": _music_env(),
                        "before_start": _music_purge}
    return out


def find(name: str):
    svc = registry().get(name)
    if svc is None:
        return None
    proc = procs.find_proc(svc["needle"])
    if proc is None and svc.get("names"):
        proc = procs.find_by_name(svc["names"])
    return proc


def snapshot() -> dict:
    """{name: {up, port, pid, cpu, rss}} for the Servers panel."""
    out = {}
    for name, svc in registry().items():
        proc = find(name)
        out[name] = {**(procs.metrics(proc)), "up": proc is not None,
                     "port": svc["port"], "label": svc["label"],
                     "can_start": bool(svc["cmd"])}
    return out


def start(name: str) -> dict:
    svc = registry().get(name)
    if svc is None:
        raise LookupError(f"unknown service '{name}'")
    if not svc["cmd"]:
        raise LookupError(
            f"'{name}' has no start command on this machine — set "
            f"NEURALDECK_{name.upper()}_CMD, or start it yourself")
    if find(name) is not None:
        raise RuntimeError(f"{name} is already running")
    if svc.get("before_start"):
        svc["before_start"]()
    if procs.port_in_use(svc["port"]):
        raise RuntimeError(f"port {svc['port']} is already in use by something else")
    log = Path(svc["log"])
    log.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **(svc.get("env") or {})}
    # The proxy is part of this package: make sure a child process can
    # import it even when the deck was started from a checkout.
    env["PYTHONPATH"] = os.pathsep.join(
        [str(Path(__file__).resolve().parent.parent)]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    kwargs = {"stdin": subprocess.DEVNULL, "env": env}
    if config.IS_WINDOWS:
        kwargs["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP
                                  | getattr(subprocess, "DETACHED_PROCESS", 0))
    else:
        kwargs["start_new_session"] = True
    with open(log, "ab", buffering=0) as fh:
        proc = subprocess.Popen(svc["cmd"], stdout=fh, stderr=subprocess.STDOUT,
                                **kwargs)
    (config.RUN_DIR / f"{name}.pid").write_text(str(proc.pid), encoding="utf-8")
    return {"starting": name, "pid": proc.pid, "log": str(log),
            "cmd": svc["cmd"]}


def _pidfile_pid(name: str, svc: dict):
    """The pid we recorded at start — trusted only while that pid is still
    the service. Pids are reused; a stale file must never point stop() at
    whatever unrelated process (and its children) got the number since."""
    pidfile = config.RUN_DIR / f"{name}.pid"
    try:
        pid = int(pidfile.read_text(encoding="utf-8").strip())
        p = psutil.Process(pid)
        if svc["needle"] in " ".join(p.cmdline() or []) \
                or (p.name() or "") in (svc.get("names") or ()):
            return pid
    except Exception:
        pass
    return None


def stop(name: str) -> dict:
    """Stop a service by the pid we can identify, never by pattern."""
    svc = registry().get(name)
    if svc is None:
        raise LookupError(f"unknown service '{name}'")
    proc = find(name)
    pid = proc.pid if proc else _pidfile_pid(name, svc)
    if pid is None:
        raise LookupError(f"{name} does not appear to be running")
    gone = procs.stop_pid(pid)
    if gone:
        try:
            (config.RUN_DIR / f"{name}.pid").unlink()
        except OSError:
            pass
    if svc.get("after_stop"):
        svc["after_stop"]()
    return {"stopped": name, "pid": pid, "gone": gone}


def log_path(name: str):
    if name == "llama":
        return procs.newest_llama_log()
    svc = registry().get(name)
    return str(svc["log"]) if svc else None


def log_names() -> list:
    """Which log tabs the dashboard should offer."""
    return ["llama"] + list(registry().keys()) + ["launch"]
