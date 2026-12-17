"""Who used how many tokens: a daily tally per caller and model.

The proxy counts what each answered request read and wrote, from the usage
figures the model server reports, and adds it to usage.json: one total per
day, caller and model. No prompt or answer is kept, only counts. A caller
is a proxy token (by its name), an account using the dashboard, or
"no token" while the proxy is open.

Only the proxy writes the file; the dashboard reads it.
"""
from __future__ import annotations

import json
import re
import threading
import time
from contextvars import ContextVar

from . import config

FILE = config.DATA_DIR / "usage.json"
KEEP_DAYS = 400
FLUSH_EVERY = 10.0

caller: ContextVar = ContextVar("neuraldeck_caller", default="no token")

_lock = threading.Lock()
_state = {"days": None, "dirty": False, "flushed": 0.0, "timer": False}
# since this process started, for /neuraldeck/metrics: (caller, model) -> [requests, in, out]
_totals: dict = {}

_FIGURE = re.compile(rb'"(prompt_tokens|completion_tokens|input_tokens|output_tokens|'
                     rb'cache_read_input_tokens|cache_creation_input_tokens|'
                     rb'prompt_n|predicted_n|cache_n)"\s*:\s*(\d+)')


def caller_label(row: dict, as_user: str = "") -> str:
    """How a verified token is named in the tally."""
    if row.get("internal"):
        return f"{as_user} (dashboard)" if as_user else "dashboard"
    if row.get("user"):
        return f"{row['user']} (account token)"
    return row.get("name") or row.get("prefix") or row.get("id") or "unnamed token"


def _load() -> dict:
    if _state["days"] is None:
        try:
            raw = json.loads(FILE.read_text(encoding="utf-8"))
            _state["days"] = raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            _state["days"] = {}
    return _state["days"]


def _later() -> None:
    with _lock:
        _state["timer"] = False
        _flush(force=True)


def _flush(force: bool = False) -> None:
    if not _state["dirty"]:
        return
    if not force and time.monotonic() - _state["flushed"] < FLUSH_EVERY:
        # written at most every few seconds; the last of a burst still lands
        if not _state["timer"]:
            _state["timer"] = True
            t = threading.Timer(FLUSH_EVERY, _later)
            t.daemon = True
            t.start()
        return
    days = _state["days"]
    for old in sorted(days)[:-KEEP_DAYS]:
        del days[old]
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(days), encoding="utf-8")
        tmp.replace(FILE)
        _state.update(dirty=False, flushed=time.monotonic())
    except OSError:
        pass


def flush() -> None:
    with _lock:
        _flush(force=True)


def record(who: str, model: str, prompt: int, completion: int) -> None:
    who, model = (who or "no token")[:120], (model or "unknown")[:200]
    day = time.strftime("%Y-%m-%d")
    with _lock:
        row = _load().setdefault(day, {}).setdefault(who, {}).setdefault(model, [0, 0, 0])
        row[0] += 1
        row[1] += prompt
        row[2] += completion
        tot = _totals.setdefault((who, model), [0, 0, 0])
        tot[0] += 1
        tot[1] += prompt
        tot[2] += completion
        _state["dirty"] = True
        _flush()


class Meter:
    """Reads the token figures out of one response as it goes by.

    feed() takes the body in whatever pieces it arrives; done() writes the
    tally once. The figures are the last ones seen, since a stream repeats
    them as it grows. OpenAI's usage block and Anthropic's are preferred;
    llama-server's timings (which every stream ends with) are the fallback.
    """

    def __init__(self, model: str):
        self.who = caller.get()
        self.model = model
        self.seen: dict = {}
        self._tail = b""
        self._done = False

    def feed(self, chunk) -> None:
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8", "replace")
        data = self._tail + chunk
        for m in _FIGURE.finditer(data):
            self.seen[m.group(1)] = int(m.group(2))
        self._tail = data[-48:]

    def done(self, ok: bool = True) -> None:
        if self._done:
            return
        self._done = True
        s = self.seen
        if not ok and not s:
            return
        prompt = s.get(b"prompt_tokens")
        if prompt is None and b"input_tokens" in s:
            # Anthropic counts what came from the cache apart from the rest
            prompt = (s[b"input_tokens"] + s.get(b"cache_read_input_tokens", 0)
                      + s.get(b"cache_creation_input_tokens", 0))
        if prompt is None:
            prompt = s.get(b"prompt_n", 0) + s.get(b"cache_n", 0)
        completion = s.get(b"completion_tokens", s.get(b"output_tokens", s.get(b"predicted_n", 0)))
        record(self.who, self.model, prompt, completion)


def summary(days: int = 30) -> dict:
    """Totals for the last `days` days, for the dashboard: by day, by
    caller, by model, and every (caller, model) pair."""
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - (max(1, days) - 1) * 86400))
    by_day, by_caller, by_model, pairs = {}, {}, {}, {}

    def add(table, key, row):
        t = table.setdefault(key, [0, 0, 0])
        for i in range(3):
            t[i] += row[i]

    for day, callers in raw.items() if isinstance(raw, dict) else []:
        if day < since or not isinstance(callers, dict):
            continue
        for who, by in callers.items():
            for model, row in (by or {}).items():
                if not (isinstance(row, list) and len(row) == 3):
                    continue
                add(by_day, day, row)
                add(by_caller, who, row)
                add(by_model, model, row)
                add(pairs, (who, model), row)
    rows = lambda table: [{"name": k, "requests": v[0], "prompt": v[1], "completion": v[2]}
                          for k, v in sorted(table.items(), key=lambda kv: -(kv[1][1] + kv[1][2]))]
    total = [sum(v[i] for v in by_day.values()) for i in range(3)]
    return {"days": days, "since": since,
            "total": {"requests": total[0], "prompt": total[1], "completion": total[2]},
            "by_day": [{"day": d, "requests": v[0], "prompt": v[1], "completion": v[2]}
                       for d, v in sorted(by_day.items())],
            "by_caller": rows(by_caller), "by_model": rows(by_model),
            "pairs": [{"caller": k[0], "model": k[1], "requests": v[0], "prompt": v[1], "completion": v[2]}
                      for k, v in sorted(pairs.items(), key=lambda kv: -(kv[1][1] + kv[1][2]))]}


def prometheus() -> str:
    """This process's counters in Prometheus text format."""
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    out = []
    with _lock:
        items = sorted(_totals.items())
    for n, (name, help_) in enumerate((
            ("neuraldeck_requests_total", "Requests answered through the proxy."),
            ("neuraldeck_prompt_tokens_total", "Prompt tokens read."),
            ("neuraldeck_completion_tokens_total", "Tokens generated."))):
        out += [f"# HELP {name} {help_}", f"# TYPE {name} counter"]
        out += [f'{name}{{caller="{esc(k[0])}",model="{esc(k[1])}"}} {v[n]}' for k, v in items]
    return "\n".join(out) + "\n"
