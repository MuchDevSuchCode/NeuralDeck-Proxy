#!/usr/bin/env python3
"""Coding benchmark: what a model's speed feels like during real coding work.

A standard benchmark (llama-bench, one short prompt) measures a single
number at an empty context. Coding is different: prompts carry whole files,
answers repeat code that is already in the prompt, and follow-up turns reuse
a long context. This runs six such tasks, built from this repo's own source
(pinned to one commit, so runs stay comparable), against a llama-server:

  new       write a module from a short spec         (short prompt, long answer)
  tests     write pytest tests for a ~1.5k-token file
  fix       find and fix a bug planted in that file  (short answer)
  edit      add a rule to a ~2.5k-token file, return the whole file
            (mostly copying: where n-gram drafts help)
  repo-qa   answer with code over three files, ~20k tokens of context
  follow-up a second turn on that context (prompt cache reuse)

It reports, per task, the context size, how much of it was cached, prompt
reading speed, time to first token, generation speed, draft acceptance and
wall time, then the session totals: the time all six took and the effective
rate (generated tokens per second of waiting, prompt reading included).

  python bench/code_bench.py                       # server on :8081
  python bench/code_bench.py --port 8082 --runs 2 --save /tmp/a.json
  python bench/code_bench.py --compare /tmp/a.json /tmp/b.json
  python bench/code_bench.py --port 8790 --stream  # a non-llama.cpp server

The model's own sampling is used (the server's settings) with a fixed seed;
--greedy uses temperature 0 instead. Thinking follows the server's
--reasoning setting; generations are capped at --max-tokens.
"""
import argparse
import json
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PIN = "c0568ee"          # the source the tasks are built from


def src(path: str) -> str:
    """A repo file as of PIN, so the prompts don't change as the code does."""
    try:
        return subprocess.run(["git", "-C", str(REPO), "show", f"{PIN}:{path}"],
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return (REPO / path).read_text(encoding="utf-8")


def fence(path: str, text: str) -> str:
    return f"File `{path}`:\n```python\n{text}\n```\n"


SYSTEM = ("You are an expert Python engineer working in the user's repository. "
          "Answer with working code; keep explanations short.")


def tasks():
    gguf = src("neuraldeck/gguf.py")
    buggy = gguf.replace("if n > MAX_STR:", "if n >= MAX_STR - n:", 1) \
                .replace("f.seek(_SIZES[atype] * n, 1)", "f.seek(_SIZES[atype], 1)", 1)
    prefs = src("neuraldeck/modelprefs.py")
    repo = "".join(fence(p, src(p)) for p in (
        "neuraldeck/launcher.py", "neuraldeck/models.py", "neuraldeck/modelprefs.py"))
    q1 = ("When the dashboard launches a model, walk through how the llama.cpp "
          "backend gets chosen, from the recommendation to the launch-time check, "
          "naming the functions involved. Then write the code for a new check that "
          "refuses to launch a model whose GGUF file is still being downloaded "
          "(its size is growing), and show where it goes.")
    q2 = ("Good. Now write the docstring-level documentation and a pytest test "
          "for that new check, using a temporary file that grows between two "
          "size reads.")
    return [
        ("new", [{"role": "user", "content":
            "Write a Python module `ttlcache.py` with a thread-safe LRU cache "
            "whose entries expire after a per-entry TTL. Include: a class with "
            "get/set/delete/clear/__len__/__contains__, a decorator that "
            "memoizes a function with it, type hints, docstrings, and a short "
            "usage example under `if __name__ == '__main__':`."}]),
        ("tests", [{"role": "user", "content": fence("neuraldeck/gguf.py", gguf) +
            "\nWrite a pytest test module for this file. Build small GGUF files "
            "in tmp_path with struct (header, a few KV pairs of different types, "
            "an array), and test info(), has_mtp(), supports_thinking(), the "
            "cache, and that a corrupt file returns the defaults."}]),
        ("fix", [{"role": "user", "content": fence("neuraldeck/gguf.py", buggy) +
            "\nThis reader returns wrong results or fails on some GGUF files. "
            "Find the bugs and give a minimal fix for each as a unified diff."}]),
        ("edit", [{"role": "user", "content": fence("neuraldeck/modelprefs.py", prefs) +
            "\nAdd a FASTEST rule recommending the backend labeled `upstream` "
            "for models whose arch is `qwen4exp`, with a reason string, and a "
            "DRAFT_N entry of 3 for them. Reply with the complete updated file "
            "and nothing else."}]),
        ("repo-qa", [{"role": "user", "content": repo + "\n" + q1}]),
        ("follow-up", [{"role": "user", "content": repo + "\n" + q1},
                       {"role": "assistant", "content": None},   # filled at run time
                       {"role": "user", "content": q2}]),
    ]


def ask(url, model, messages, max_tokens, greedy, seed, session, stream=False):
    # the session tag leads the prompt, so each run reads its files afresh
    # (as a new coding session would) while a follow-up reuses its own turn
    body = {"messages": [{"role": "system", "content": f"[session {session}] {SYSTEM}"}] + messages,
            "max_tokens": max_tokens, "seed": seed, "cache_prompt": True,
            "timings_per_token": False}
    if model:
        body["model"] = model
    if greedy:
        body["temperature"] = 0
    if stream:
        return ask_stream(url, body)
    req = urllib.request.Request(url + "/v1/chat/completions",
                                 json.dumps(body).encode(),
                                 {"content-type": "application/json"})
    t0 = time.monotonic()
    r = json.load(urllib.request.urlopen(req, timeout=1800))
    wall = time.monotonic() - t0
    t = r.get("timings") or {}
    msg = r["choices"][0]["message"]
    return {
        "ctx": t.get("prompt_n", 0) + t.get("cache_n", 0),
        "cached": t.get("cache_n", 0),
        "pp": t.get("prompt_per_second"),
        "ttft": (t.get("prompt_ms") or 0) / 1000,
        "gen": t.get("predicted_n") or r.get("usage", {}).get("completion_tokens", 0),
        "tg": t.get("predicted_per_second"),
        "accept": (t["draft_n_accepted"] / t["draft_n"]) if t.get("draft_n") else None,
        "wall": wall,
        "finish": r["choices"][0].get("finish_reason"),
        "text": msg.get("content") or "",
    }


def ask_stream(url, body):
    """Timed from the client, the same way for any server: the first token
    ends prompt reading, the rest is writing. For servers that don't report
    llama.cpp's timings (and to compare one that does on equal terms)."""
    # llama.cpp-only fields (it caches prompts by default) that other servers refuse
    body = {k: v for k, v in body.items() if k not in ("cache_prompt", "timings_per_token")}
    body.update(stream=True, stream_options={"include_usage": True})
    req = urllib.request.Request(url + "/v1/chat/completions",
                                 json.dumps(body).encode(),
                                 {"content-type": "application/json"})
    t0 = time.monotonic()
    first = last = None
    text, usage, timings, finish = [], {}, {}, None
    with urllib.request.urlopen(req, timeout=1800) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            ev = json.loads(data)
            usage = ev.get("usage") or usage
            timings = ev.get("timings") or timings
            for ch in ev.get("choices") or []:
                d = ch.get("delta") or {}
                piece = d.get("content") or d.get("reasoning_content") or d.get("reasoning")
                if piece:
                    last = time.monotonic()
                    first = first or last
                    if d.get("content"):
                        text.append(d["content"])
                finish = ch.get("finish_reason") or finish
    wall = time.monotonic() - t0
    gen = usage.get("completion_tokens") or 0
    prompt = usage.get("prompt_tokens") or 0
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    if cached is None:
        cached = timings.get("cache_n", 0)
    ttft = (first - t0) if first else wall
    write = (last - first) if first and last and last > first else None
    return {
        "ctx": prompt if not timings else timings.get("prompt_n", 0) + timings.get("cache_n", 0),
        "cached": cached,
        "pp": (prompt - cached) / ttft if ttft and prompt > cached else None,
        "ttft": ttft,
        "gen": gen,
        "tg": (gen - 1) / write if write and gen > 1 else None,
        "accept": (timings["draft_n_accepted"] / timings["draft_n"]) if timings.get("draft_n") else None,
        "wall": wall,
        "finish": finish,
        "text": "".join(text),
    }


def wait_idle(url):
    """Don't measure while someone else's request is running."""
    for _ in range(3600):
        try:
            slots = json.load(urllib.request.urlopen(url + "/slots", timeout=5))
            if not any(s.get("is_processing") for s in slots):
                return
        except Exception:
            return                      # no /slots (proxy, older build): go on
        time.sleep(1)


def run(args):
    url = args.url or f"http://127.0.0.1:{args.port}"
    try:
        props = json.load(urllib.request.urlopen(url + "/props", timeout=10))
        name = props.get("model_alias") or Path(props.get("model_path", "?")).name
    except Exception:
        name = args.model or "?"
    print(f"code benchmark: {name} at {url}, {args.runs} run(s), "
          f"max {args.max_tokens} tokens, {'greedy' if args.greedy else 'model sampling'}")
    results = {}
    for n in range(args.runs):
        answer = None
        session = f"{time.time_ns():x}"
        for label, messages in tasks():
            if args.only and label not in args.only:
                continue
            if label == "follow-up":
                if answer is None:
                    continue
                messages[1]["content"] = answer
            wait_idle(url)
            r = ask(url, args.model, messages, args.max_tokens, args.greedy, 42 + n, session,
                    args.stream)
            if label == "repo-qa":
                answer = r["text"]
            r.pop("text")
            results.setdefault(label, []).append(r)
            print(f"  run {n + 1} {label:9} {line(r)}", flush=True)
    return name, results


def line(r):
    acc = f"{r['accept']*100:3.0f}%" if r["accept"] is not None else "  - "
    pp = f"{r['pp']:6.0f}" if r["pp"] else "     -"
    tg = f"{r['tg']:5.1f}" if r["tg"] else "    -"
    return (f"ctx {int(r['ctx']):6d} (cached {int(r['cached']):6d})  read {pp} tok/s  "
            f"first token {r['ttft']:5.1f}s  write {tg} tok/s  {int(r['gen']):5d} tok  "
            f"accept {acc}  {r['wall']:6.1f}s{'' if r['finish'] == 'stop' else '  (hit cap)'}")


def median_of(runs):
    keys = ("ctx", "cached", "pp", "ttft", "gen", "tg", "accept", "wall")
    out = {}
    for k in keys:
        vals = [r[k] for r in runs if r[k] is not None]
        out[k] = statistics.median(vals) if vals else None
    out["finish"] = runs[-1]["finish"]
    return out


def summary(name, results):
    med = {k: median_of(v) for k, v in results.items()}
    print(f"\n{name}: median per task")
    for k, r in med.items():
        print(f"  {k:9} {line(r)}")
    gen = int(sum(r["gen"] for r in med.values()))
    wall = sum(r["wall"] for r in med.values())
    write = sum(r["gen"] / r["tg"] for r in med.values() if r["tg"])
    print(f"\n  session: {wall:.0f}s for {gen} generated tokens"
          f"  ->  {gen / wall:.1f} tok/s effective (prompt reading included),"
          + (f" {gen / write:.1f} tok/s while writing" if write else ""))
    return {"model": name, "tasks": med,
            "session": {"wall": wall, "gen": gen, "effective": gen / wall,
                        "writing": gen / write if write else None}}


def compare(paths):
    data = [json.loads(Path(p).read_text()) for p in paths]
    labels = [d.get("label") or Path(p).stem for d, p in zip(data, paths)]
    w = max(12, *(len(l) for l in labels)) + 2
    print(f"{'':10}" + "".join(f"{l:>{w}}" for l in labels))
    tasks_ = list(dict.fromkeys(k for d in data for k in d["tasks"]))
    for metric, unit in (("tg", "write tok/s"), ("pp", "read tok/s"), ("wall", "seconds")):
        print(f"\n{unit}")
        for t in tasks_:
            vals = [d["tasks"].get(t, {}).get(metric) for d in data]
            print(f"  {t:8}" + "".join(f"{v:>{w}.1f}" if v else f"{'-':>{w}}" for v in vals))
    print("\nsession")
    for metric, unit in (("wall", "seconds"), ("effective", "effective"),
                         ("writing", "writing")):
        vals = [d["session"].get(metric) for d in data]
        print(f"  {unit:8}" + "".join(f"{v:>{w}.1f}" if v else f"{'-':>{w}}" for v in vals))
    print("\n  effective = generated tokens per second of waiting, prompt reading "
          "included; writing = tok/s while generating")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--url", help="server base URL (overrides --port)")
    ap.add_argument("--model", help="model name, when the URL serves several")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--max-tokens", type=int, default=3000)
    ap.add_argument("--greedy", action="store_true", help="temperature 0")
    ap.add_argument("--stream", action="store_true",
                    help="time from the client over a stream (servers without llama.cpp's timings)")
    ap.add_argument("--only", nargs="+", help="run only these tasks")
    ap.add_argument("--save", help="write the medians to this JSON file")
    ap.add_argument("--label", help="name for this run in --compare")
    ap.add_argument("--compare", nargs="+", metavar="JSON", help="compare saved runs")
    args = ap.parse_args()
    if args.compare:
        return compare(args.compare)
    name, results = run(args)
    out = summary(name, results)
    if args.save:
        out["label"] = args.label or name
        Path(args.save).write_text(json.dumps(out, indent=1))
        print(f"  saved to {args.save}")


if __name__ == "__main__":
    sys.exit(main())
