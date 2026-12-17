"""Benchmark history.

Three things write runs into one JSONL file:

  * the Prompt Lab, for every prompt you send      (kind "lab")
  * the Benchmarks tab's standard prompt            (kind "std")
  * the traffic collector below, for every request any client makes,
    including remote ones the dashboard never saw  (kind "traffic")

The collector tails each instance's log and reads the print_timing blocks,
which is the only place per-request numbers exist for a request the
dashboard did not itself issue. vLLM logs no per-request timings, so its
instances are measured only by the Prompt Lab and the standard prompt,
which compute their numbers client-side.

Every record carries "backend" (the label) and "backend_kind" (llama.cpp
or vllm). A number that could not be measured is left out of the record,
never written as 0, so medians only ever see real values.
"""

import json
import math
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

from . import config, fans, procs

# The task id is on the print_timing header line; on newer builds it is
# repeated on every value line, on older ones the values follow bare. Track
# the open task per log and read values whichever way they arrive.
RE_PT_TASK = re.compile(r"print_timing: id\s+(\d+) \| task (-?\d+)")
RE_PT_PROMPT = re.compile(
    r"prompt eval time =\s*([\d.]+) ms /\s*(\d+) tokens"
    r".*?([\d.]+) tokens per second")
RE_PT_EVAL = re.compile(
    r"(?<!prompt )eval time =\s*([\d.]+) ms /\s*(\d+) tokens"
    r".*?([\d.]+) tokens per second")
RE_PT_DRAFT = re.compile(
    r"draft acceptance(?: rate)? =\s*[\d.]+ "
    r"\(\s*(\d+) accepted /\s*(\d+) generated")

_tail: dict = {}      # log path -> {"off": bytes consumed, "rem": partial line}
_pending: dict = {}   # (path, task) -> partial record
# Runs the browser posted itself, so the collector does not record them
# twice from the log a moment later.
_client_posts: deque = deque(maxlen=30)
# The sampler thread and API requests (also in threads) both write the file;
# one lock serializes appends, rewrites and the client-post list.
_lock = threading.RLock()
# Records kept. The file is compacted back to this many once it holds twice
# as many, so it cannot grow forever and a read never has to parse years.
MAX_RECORDS = 5000
_lines = {"n": None}   # records in the file, counted lazily


def _new_id() -> str:
    return f"{int(time.time() * 1000)}-{os.urandom(3).hex()}"


def _parse(lines) -> list:
    recs = []
    for line in lines:
        try:
            recs.append(json.loads(line))
        except ValueError:
            pass
    return recs


def read(limit: int = None) -> list:
    """The newest `limit` records (all of them with no limit). With a limit
    only a tail of the file is read — records are a few hundred bytes."""
    with _lock:
        try:
            with open(config.BENCH_FILE, "rb") as f:
                if limit:
                    want = max(1, limit) * 2048
                    f.seek(0, 2)
                    size = f.tell()
                    f.seek(max(0, size - want))
                    data = f.read()
                    if size > want:              # drop the partial first line
                        data = data.split(b"\n", 1)[-1]
                else:
                    data = f.read()
        except OSError:
            return []
    recs = _parse(data.decode("utf-8", errors="replace").splitlines())
    return recs[-limit:] if limit else recs


def _rewrite(recs: list) -> None:
    """Replace the file atomically: a crash mid-write leaves the old one."""
    path = config.BENCH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r) + "\n" for r in recs)
    os.replace(tmp, path)
    _lines["n"] = len(recs)


def append(rec: dict) -> None:
    # The board's power mode (quiet / balanced / performance) caps what the
    # processor may draw, so it belongs with the speed it produced. Absent
    # where the fan driver is not loaded.
    if "power_mode" not in rec:
        mode = fans.power_mode()
        if mode:
            rec["power_mode"] = mode
    with _lock:
        try:
            config.BENCH_FILE.parent.mkdir(parents=True, exist_ok=True)
            if _lines["n"] is None:
                try:
                    with open(config.BENCH_FILE, "rb") as f:
                        _lines["n"] = sum(1 for _ in f)
                except FileNotFoundError:
                    _lines["n"] = 0
            with open(config.BENCH_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
            _lines["n"] += 1
            if _lines["n"] > 2 * MAX_RECORDS:
                _rewrite(read()[-MAX_RECORDS:])
        except OSError:
            pass


def _num(v):
    """A finite number from a JSON value (numeric strings too), else None."""
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def add_client_run(body: dict, instances: list) -> dict:
    """Record a run the dashboard measured in the browser."""
    model = str(body.get("model") or "")[:120]
    rec = {"id": _new_id(), "ts": round(time.time(), 1),
           "kind": "std" if body.get("kind") == "std" else "lab",
           "model": model}
    inst = next((i for i in instances if i.get("alias") == model), None)
    rec["backend"] = inst.get("backend") if inst else None
    rec["backend_kind"] = inst.get("kind") if inst else None
    if inst is None and isinstance(body.get("backend"), str):
        rec["backend"] = body["backend"][:80]      # the page knew better
    if rec["backend_kind"] is None \
            and body.get("backend_kind") in ("llama.cpp", "vllm"):
        rec["backend_kind"] = body["backend_kind"]
    rec["spec"] = inst.get("spec") if inst else None
    # A run without llama `timings` (vLLM) is measured by the page from the
    # stream and its usage block, under the OpenAI names; either spelling
    # lands in the same fields. Nulls are simply not recorded.
    aliases = {"prompt_n": ("prompt_n", "prompt_tokens"),
               "predicted_n": ("predicted_n", "completion_tokens")}
    for k in ("prompt_n", "predicted_n", "draft_n", "draft_acc", "max_tokens",
              "ttft_ms"):
        for src in aliases.get(k, (k,)):
            if (v := _num(body.get(src))) is not None:
                rec[k] = int(v)
                break
    for k in ("prompt_tps", "decode_tps", "wall_s", "temp"):
        if (v := _num(body.get(k))) is not None:
            rec[k] = round(v, 2)
    append(rec)
    with _lock:
        _client_posts.append((time.time(), model, rec.get("predicted_n", -1)))
    return rec


def delete(rec_id: str) -> bool:
    with _lock:
        recs = read()
        kept = [r for r in recs if r.get("id") != rec_id]
        if len(kept) == len(recs):
            return False
        _rewrite(kept)
        return True


def clear() -> None:
    with _lock:
        _rewrite([])


def collect_traffic(instances: list) -> None:
    """Read what is new in each instance's log and bank finished requests."""
    now = time.time()
    for inst in instances or []:
        alias = inst.get("alias")
        # vLLM writes no print_timing blocks; there is nothing to collect
        if not alias or inst.get("kind") == "vllm":
            continue
        path = str(config.LOG_DIR / f"{alias}.log")
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        st = _tail.get(path)
        if st is None or st["off"] > size:
            # First sighting, or the log was truncated: start at the end.
            # This collector records live traffic; it does not replay history.
            _tail[path] = {"off": size, "rem": "", "task": None}
            continue
        if size == st["off"]:
            continue
        try:
            with open(path, "rb") as f:
                f.seek(st["off"])
                data = f.read(min(size - st["off"], 1 << 20))
        except OSError:
            continue
        st["off"] += len(data)
        lines = (st["rem"] + data.decode(errors="replace")).split("\n")
        st["rem"] = lines.pop()
        task = st.get("task")
        for ln in lines:
            if (m := RE_PT_TASK.search(ln)):
                task = st["task"] = m.group(2)
            if task is None:
                continue
            key = (path, task)
            if (m := RE_PT_PROMPT.search(ln)):
                p = _pending.setdefault(key, _blank(alias, inst, now))
                p.update(prompt_ms=float(m.group(1)), prompt_n=int(m.group(2)),
                         prompt_tps=float(m.group(3)))
            elif (m := RE_PT_EVAL.search(ln)):
                p = _pending.setdefault(key, _blank(alias, inst, now))
                p.update(eval_ms=float(m.group(1)), predicted_n=int(m.group(2)),
                         decode_tps=float(m.group(3)))
            elif (m := RE_PT_DRAFT.search(ln)):
                p = _pending.get(key)
                if p is None:
                    continue       # draft line for a run already banked
                p.update(draft_acc=int(m.group(1)), draft_n=int(m.group(2)))
            else:
                continue
            if "prompt_ms" in p and "eval_ms" in p:
                # Linger a moment so the draft line lands, and so a Prompt
                # Lab post can claim the run first.
                p.setdefault("done_at", now + 3.0)
    _flush_pending(now)


def _blank(alias, inst, now) -> dict:
    return {"model": alias, "backend": inst.get("backend"),
            "backend_kind": inst.get("kind") or "llama.cpp",
            "spec": inst.get("spec"), "seen": now}


def _flush_pending(now: float) -> None:
    for key in list(_pending):
        p = _pending[key]
        if "done_at" not in p:
            if now - p.get("seen", now) > 900:
                _pending.pop(key, None)
            continue
        if now < p["done_at"]:
            continue
        _pending.pop(key, None)
        pn = p.get("predicted_n", 0)
        if pn < 1:
            continue
        with _lock:
            posts = list(_client_posts)
        if any(m == p["model"] and abs(n - pn) <= 2 and now - t < 15
               for t, m, n in posts):
            continue  # the browser already recorded this one
        rec = {"id": _new_id(), "ts": round(now, 1), "kind": "traffic",
               "model": p["model"], "backend": p.get("backend"),
               "backend_kind": p.get("backend_kind"),
               "spec": p.get("spec"), "prompt_n": p.get("prompt_n"),
               "predicted_n": pn,
               "prompt_tps": round(p.get("prompt_tps", 0), 2),
               "decode_tps": round(p.get("decode_tps", 0), 2),
               "wall_s": round((p.get("prompt_ms", 0) + p.get("eval_ms", 0)) / 1000, 2)}
        for k in ("draft_n", "draft_acc"):
            if k in p:
                rec[k] = p[k]
        append(rec)


# ── baselines ────────────────────────────────────────────────────────────
# One group of runs per model (a backend, speculation setting and power
# mode) can be marked as the baseline; the Benchmarks tab then shows every
# other group of that model as a difference from it.

BASELINE_FILE = config.BENCH_FILE.with_name("bench_baselines.json")


def baselines() -> dict:
    try:
        raw = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def set_baseline(model: str, group) -> dict:
    """Mark {"backend", "spec", "power"} as the model's baseline; None clears it."""
    if not isinstance(model, str) or not model:
        raise ValueError("model is required")
    with _lock:
        data = baselines()
        if group is None:
            data.pop(model, None)
        else:
            data[model[:300]] = {k: (str(group.get(k))[:120] if group.get(k) not in (None, "") else None)
                                 for k in ("backend", "spec", "power")}
        tmp = BASELINE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(BASELINE_FILE)
    return data
