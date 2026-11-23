"""Per-model launch settings: the backend, slots, context, speculation and
thinking a model last launched with successfully.

Saved by the launcher once a launch is up (with the backend it actually
ran on, after any switch to one that knows the model's architecture), and
used as the defaults the next time: the Models view fills its launch
controls from them when the model is picked, and a launch through the API
or the agent tool that leaves a setting out takes it from here.

model_prefs.json in the data directory, keyed by model name.
"""
from __future__ import annotations

import json
import os
import threading
import time

from . import config

FILE = config.DATA_DIR / "model_prefs.json"
KEYS = ("backend", "slots", "ctx", "spec", "thinking")
_lock = threading.Lock()


def _read() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, FILE)


def all_prefs() -> dict:
    with _lock:
        return _read()


def get(name: str) -> dict:
    return all_prefs().get(name or "", {})


def save(name: str, prefs: dict) -> dict:
    row = {k: prefs[k] for k in KEYS if prefs.get(k) not in (None, "")}
    row["saved"] = round(time.time())
    with _lock:
        d = _read()
        d[name] = row
        _write(d)
    return row


def forget(name: str) -> bool:
    with _lock:
        d = _read()
        if name not in d:
            return False
        del d[name]
        _write(d)
    return True


def resolve(name: str, given: dict) -> dict:
    """Every launch setting: what was given, else the model's saved one,
    else the deck default. A saved backend that is no longer configured is
    ignored."""
    p = get(name)
    if p.get("backend") not in config.BACKENDS:
        p = {k: v for k, v in p.items() if k != "backend"}
    defaults = {"backend": config.DEFAULT_BACKEND, "slots": 1,
                "ctx": config.CTX_DEFAULT, "spec": "auto", "thinking": "off"}
    return {k: given[k] if given.get(k) not in (None, "") else p.get(k, defaults[k])
            for k in KEYS}
