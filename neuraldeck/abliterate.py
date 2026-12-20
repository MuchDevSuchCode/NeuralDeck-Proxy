"""Abliteration: the deck runs Heretic on a model.

Heretic (github.com/p-e-w/heretic, AGPL) finds and removes a behaviour's
direction from a model's weights without training; by default the
behaviour is refusing. It is a program of its own, run here as one: the
deck writes its config.toml, starts it, reads its output, and never
imports it.

A job has two halves, because Heretic's own choice in the middle is the
user's to make:

1. **Optimise.** Heretic tries parameter sets (trials) and scores each by
   how often the model still refuses and how far it has drifted from the
   original (KL divergence). The study is kept in the job's folder, so a
   stopped job resumes where it was.
2. **Save.** The trials worth having are the ones no other trial beats on
   both scores. The user picks one; Heretic is run again on the finished
   study, told which trial, and writes a merged safetensors model into a
   models folder, where the deck finds it like any other.

One job runs at a time: it loads the whole model at full precision.
Jobs live in ``abliterate/<id>/`` in the data directory.
"""

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config

ROOT = config.DATA_DIR / "abliterate"
HELPER = Path(__file__).with_name("abl_trials.py")
_lock = threading.Lock()
_proc = {"job": None, "popen": None, "phase": None}

TRIALS_MIN, TRIALS_MAX = 10, 1000
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TRIAL = re.compile(r"Running trial (\d+) of (\d+)")
_SCORE = re.compile(r"^\s*\*\s+([A-Za-z][\w ./-]{0,40}):\s+(.+?)\s*$")
_LEFT = re.compile(r"Estimated remaining time:\s*(.+)$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")


class AblError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


# ── Heretic itself ──────────────────────────────────────────────────────────

def binary():
    """The heretic executable: the setting, else ~/heretic's own
    environment, else whatever is on PATH. None when there is none."""
    for cand in (getattr(config, "HERETIC_BIN", "") or "",
                 str(Path.home() / "heretic" / ".venv" / "bin" / "heretic")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which("heretic")


def _python(heretic: str) -> str:
    """The interpreter Heretic runs in (the helper needs its optuna)."""
    try:
        first = open(heretic, "rb").readline().decode(errors="replace").strip()
    except OSError:
        first = ""
    if first.startswith("#!"):
        cand = first[2:].strip().split()[0]
        if os.path.isfile(cand):
            return cand
    cand = str(Path(heretic).with_name("python"))
    return cand if os.path.isfile(cand) else sys.executable


def out_dir() -> str:
    return (getattr(config, "ABLITERATE_OUT", "") or config.MODELS_DOWNLOAD_DIR
            or (config.MODEL_DIRS[0] if config.MODEL_DIRS else ""))


# ── jobs on disk ────────────────────────────────────────────────────────────

def _dir(job_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{10}", job_id or ""):
        raise AblError(404, "no such job")
    return ROOT / job_id


def _load(job_id: str) -> dict:
    try:
        return json.loads((_dir(job_id) / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AblError(404, "no such job")


def _save(job: dict) -> None:
    d = _dir(job["id"])
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    os.replace(tmp, d / "job.json")


def _checkpoint(job: dict) -> Path:
    # Heretic names the study after the model, as it was given to it
    safe = "".join(c if (c.isalnum() or c in "_-") else "--" for c in job["model"])
    return _dir(job["id"]) / "checkpoints" / (safe + ".jsonl")


def _toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value))          # a JSON string is a TOML basic string


def _write_config(job: dict, extra: dict = None) -> None:
    keys = {"model": job["model"], "n_trials": job["trials"],
            "n_startup_trials": min(30, max(5, job["trials"] // 3)),
            "quantization": job["quantization"], "study_checkpoint_dir": "checkpoints",
            **({"device_map": "cpu"} if job.get("device") == "cpu" else {}),
            **(extra or {})}
    text = "# written by NeuralDeck for this job; Heretic reads it from its working directory\n" \
           + "".join(f"{k} = {_toml(v)}\n" for k, v in keys.items())
    (_dir(job["id"]) / "config.toml").write_text(text, encoding="utf-8")


def _tail(job_id: str, lines: int = 60) -> list:
    try:
        with open(_dir(job_id) / "heretic.log", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 24000))
            text = f.read().decode(errors="replace")
    except OSError:
        return []
    out = []
    for raw in text.replace("\r", "\n").split("\n"):
        line = _ANSI.sub("", raw).rstrip()
        if line.strip():
            out.append(line[:400])
    return out[-lines:]


def _running(job_id: str = None) -> bool:
    p = _proc["popen"]
    return bool(p and p.poll() is None and (job_id is None or _proc["job"] == job_id))


def _public(job: dict, log: bool = False) -> dict:
    out = {k: job.get(k) for k in ("id", "model", "name", "trials", "quantization", "device", "state", "phase",
                                   "trial", "scores", "left", "error", "created", "updated",
                                   "pareto", "saved", "saved_trial")}
    out["running"] = _running(job["id"])
    if log:
        out["log"] = _tail(job["id"])
    return out


def jobs() -> list:
    rows = []
    if ROOT.is_dir():
        for d in ROOT.iterdir():
            try:
                rows.append(_public(json.loads((d / "job.json").read_text(encoding="utf-8"))))
            except (OSError, ValueError, AblError):
                continue
    return sorted(rows, key=lambda j: -(j.get("created") or 0))


def get(job_id: str) -> dict:
    return _public(_load(job_id), log=True)


def status() -> dict:
    heretic = binary()
    return {"installed": bool(heretic), "binary": heretic, "out_dir": out_dir(),
            "running": _proc["job"] if _running() else None, "jobs": jobs()}


# ── running it ──────────────────────────────────────────────────────────────

def _watch(job_id: str, popen, phase: str) -> None:
    """Follow Heretic's output for one run, keeping the job's record current."""
    log = open(_dir(job_id) / "heretic.log", "ab", buffering=0)
    finished = False
    cur = None          # the scores of the trial now running, once one has begun
    try:
        for raw in iter(popen.stdout.readline, b""):
            log.write(raw)
            line = _ANSI.sub("", raw.decode(errors="replace")).rstrip()
            job, changed = None, False
            if (m := _TRIAL.search(line)):
                job = _load(job_id)
                job.update(trial=int(m.group(1)), trials=int(m.group(2)))
                cur, changed = {}, True     # the last trial's scores stay shown until this one has its own
            elif (m := _LEFT.search(line)):
                job = _load(job_id)
                job["left"] = m.group(1).strip()
                changed = True
            elif (cur is not None and phase == "optimise" and line.startswith("  ")
                  and "=" not in line and (m := _SCORE.match(line))):
                cur[m.group(1).strip()] = m.group(2)[:60]
                job = _load(job_id)
                job["scores"] = dict(cur)
                changed = True
            if "Optimization finished!" in line and phase == "optimise":
                finished = True
                # Heretic would now ask which trial to use; that question is
                # asked in the dashboard instead
                try:
                    popen.send_signal(signal.SIGTERM)
                except OSError:
                    pass
            if job is not None and changed:
                job["updated"] = int(time.time())
                _save(job)
    finally:
        log.close()
        code = popen.wait()
        with _lock:
            if _proc["popen"] is popen:
                _proc.update(job=None, popen=None, phase=None)
        try:
            job = _load(job_id)
        except AblError:
            return
        stopped = job.pop("stop_asked", False)
        job["updated"] = int(time.time())
        job["left"] = None
        if phase == "optimise":
            pareto = _pareto(job)
            job["pareto"] = pareto
            if stopped:      # Heretic says "finished" after Ctrl+C too
                job.update(state="stopped", error=None)
            elif finished and pareto:
                job.update(state="optimised", error=None)
            else:
                job.update(state="failed", error=_why(job_id, code))
        else:
            target = job.get("saving") or {}
            ok = code == 0 and os.path.isfile(os.path.join(target.get("path") or "", "config.json"))
            if ok:
                job.update(state="saved", error=None, saved=target["path"], saved_trial=target.get("trial"))
            elif stopped:
                job.update(state="optimised", error=None)
            else:
                job.update(state="optimised", error="saving failed: " + _why(job_id, code))
            job.pop("saving", None)
        job["phase"] = None
        _save(job)


def _why(job_id: str, code) -> str:
    tail = [ln for ln in _tail(job_id, 12) if ln.strip()]
    last = next((ln for ln in reversed(tail) if re.search(r"error|exception|killed|memory|not found|cannot", ln, re.I)), None)
    return (last or (tail[-1] if tail else "")).strip()[:300] or f"Heretic exited with code {code}"


def _pareto(job: dict) -> list:
    """The trials no other beats on every score, as Heretic orders them:
    that order is what its trial_index counts in."""
    heretic = binary()
    ck = _checkpoint(job)
    if not heretic or not ck.is_file():
        return []
    try:
        r = subprocess.run([_python(heretic), "-I", str(HELPER), str(ck)],
                           capture_output=True, timeout=120, text=True)
        rows = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else []
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        rows = []
    return rows if isinstance(rows, list) else []


# What makes Heretic act on a trial without asking. It keeps these inside
# the study, and reads them from there when it continues one.
_UNATTENDED = ("trial_index", "model_action", "export_strategy")


def _study_set(job: dict, changes: dict) -> None:
    """Change settings kept in the job's study (see abl_trials.py)."""
    heretic = binary()
    if not heretic:
        raise AblError(409, "Heretic is not installed (Settings → Abliteration names its executable)")
    try:
        r = subprocess.run([_python(heretic), "-I", str(HELPER), str(_checkpoint(job)),
                            "--set", json.dumps(changes)], capture_output=True, timeout=120, text=True)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise AblError(500, f"could not prepare the study: {e}")
    if r.returncode != 0:
        raise AblError(500, "could not prepare the study: " + (r.stderr.strip().splitlines() or ["no reason given"])[-1][:200])


def _spawn(job: dict, phase: str) -> None:
    heretic = binary()
    if not heretic:
        raise AblError(409, "Heretic is not installed (Settings → Abliteration names its executable)")
    with _lock:
        if _running():
            raise AblError(409, "another abliteration is running; one at a time")
        d = _dir(job["id"])
        env = dict(os.environ)
        env.pop("HERETIC_CONFIG_FILE", None)
        env.update(PYTHONUNBUFFERED="1", NO_COLOR="1", TERM="dumb", COLUMNS="200",
                   HF_HUB_DISABLE_PROGRESS_BARS="1", TQDM_DISABLE="1")
        if job.get("device") == "cpu":     # the GPU is not there, as far as PyTorch can tell
            env.update(CUDA_VISIBLE_DEVICES="", HIP_VISIBLE_DEVICES="", ROCR_VISIBLE_DEVICES="")
        with open(d / "heretic.log", "ab") as log:
            log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {phase} ===\n".encode())
        popen = subprocess.Popen([heretic], cwd=str(d), env=env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 start_new_session=True)
        _proc.update(job=job["id"], popen=popen, phase=phase)
    job.update(state="running", phase=phase, error=None, updated=int(time.time()))
    job.pop("stop_asked", None)
    _save(job)
    threading.Thread(target=_watch, args=(job["id"], popen, phase), daemon=True).start()


def start(model: str, trials=100, quantization: str = "none", name: str = None,
          device: str = "gpu") -> dict:
    """Begin optimising. model is a folder of safetensors weights, or a
    Hugging Face repository id for Heretic to download."""
    model = str(model or "").strip()
    if not model:
        raise AblError(400, "choose a model")
    if os.path.isabs(model):
        if not os.path.isfile(os.path.join(model, "config.json")):
            raise AblError(400, "that folder is not a safetensors model (no config.json): Heretic works on "
                                "the original weights, not on a GGUF")
    elif not re.fullmatch(r"[\w.-]{1,96}/[\w.-]{1,96}", model):
        raise AblError(400, "name a model folder, or a Hugging Face repository as owner/name")
    if isinstance(trials, bool) or not isinstance(trials, int) or not TRIALS_MIN <= trials <= TRIALS_MAX:
        raise AblError(400, f"trials must be between {TRIALS_MIN} and {TRIALS_MAX}")
    if quantization not in ("none", "bnb_4bit"):
        raise AblError(400, "quantization is none or bnb_4bit")
    if device not in ("gpu", "cpu"):
        raise AblError(400, "device is gpu or cpu")
    if device == "cpu" and quantization != "none":
        raise AblError(400, "4-bit loading needs the GPU")
    base = os.path.basename(model.rstrip("/")) or "model"
    name = str(name or "").strip() or base + "-heretic"
    if not _NAME.match(name):
        raise AblError(400, "the new model's name may use letters, digits, dots, dashes and underscores")
    job = {"id": secrets.token_hex(5), "model": model, "name": name, "trials": trials,
           "quantization": quantization, "device": device, "state": "new", "created": int(time.time())}
    with _lock:                      # before anything is written: a refused start leaves no job behind
        if _running():
            raise AblError(409, "another abliteration is running; one at a time")
    _save(job)
    _write_config(job)
    try:
        _spawn(job, "optimise")
    except AblError:
        shutil.rmtree(_dir(job["id"]), ignore_errors=True)
        raise
    return _public(job, log=True)


def resume(job_id: str) -> dict:
    job = _load(job_id)
    if job.get("state") not in ("stopped", "failed"):
        raise AblError(409, "only a stopped or failed job can be resumed")
    with _lock:
        if _running():
            raise AblError(409, "another abliteration is running; one at a time")
    if _checkpoint(job).is_file():
        _study_set(job, {k: None for k in _UNATTENDED})     # a save may have left them set
        _write_config(job, {"checkpoint_action": "continue"})
    else:
        _write_config(job, None)
    _spawn(job, "optimise")
    return _public(job, log=True)


def save(job_id: str, trial) -> dict:
    """Write the model one Pareto trial makes into the models folder."""
    job = _load(job_id)
    if job.get("state") not in ("optimised", "saved"):
        raise AblError(409, "the job has not finished optimising")
    pareto = job.get("pareto") or []
    pos = next((i for i, row in enumerate(pareto) if row.get("index") == trial), None)
    if pos is None:
        raise AblError(400, "that is not one of this job's trials")
    root = out_dir()
    if not root or not os.path.isdir(root):
        raise AblError(409, "there is no models folder to save into (Settings → Models)")
    target = os.path.join(root, job["name"])
    if os.path.exists(target) and os.listdir(target):
        raise AblError(409, f"{target} already exists: delete it, or start a job under another name")
    with _lock:
        if _running():
            raise AblError(409, "another abliteration is running; one at a time")
    job["saving"] = {"path": target, "trial": trial}
    _study_set(job, {"trial_index": pos, "model_action": "save", "export_strategy": "merge"})
    _write_config(job, {"checkpoint_action": "continue", "save_directory": target})
    _spawn(job, "save")
    return _public(job, log=True)


def stop(job_id: str) -> dict:
    job = _load(job_id)
    with _lock:
        popen = _proc["popen"] if _proc["job"] == job_id else None
    if not popen or popen.poll() is not None:
        raise AblError(409, "that job is not running")
    job["stop_asked"] = True
    _save(job)
    try:                                   # Ctrl+C: Heretic keeps the finished trials
        os.killpg(popen.pid, signal.SIGINT)
    except OSError:
        pass

    def finish():
        try:
            popen.wait(timeout=45)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(popen.pid, signal.SIGKILL)
            except OSError:
                pass
    threading.Thread(target=finish, daemon=True).start()
    return _public(job)


def delete(job_id: str) -> None:
    """Forget a job and its study. A model it saved is a model like any
    other by then, and stays."""
    d = _dir(job_id)
    if _running(job_id):
        raise AblError(409, "stop the job first")
    if not d.is_dir():
        raise AblError(404, "no such job")
    shutil.rmtree(d, ignore_errors=True)


def recover() -> None:
    """After a restart of the deck nothing is running: say so in the records."""
    if not ROOT.is_dir():
        return
    for d in ROOT.iterdir():
        try:
            job = json.loads((d / "job.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if job.get("state") == "running":
            was = job.get("phase")
            job.update(state="optimised" if was == "save" else "stopped", phase=None,
                       error="the dashboard restarted while this was running" if was != "save"
                       else "saving was interrupted by a restart of the dashboard")
            job.pop("saving", None)
            try:
                _save(job)
            except (OSError, AblError):
                pass
