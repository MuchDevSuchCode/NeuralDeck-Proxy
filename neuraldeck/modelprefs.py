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
import re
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


# ── recommended settings, for a model with nothing saved ─────────────────
#
# Best performance first: a build that can load the model (and, for the
# few that need it, the one that runs it fastest), its draft head on, the
# publisher's sampling, and a long context for coding models.

# Sampling for families whose GGUFs don't carry it (the publisher's own,
# from the GGUF header, always wins over these).
FAMILY_SAMPLING = (
    (lambda m: m.get("arch") == "gpt-oss", {"temp": 1.0, "top_p": 1.0},
     "OpenAI's recommended sampling for gpt-oss"),
    (lambda m: "mistral-nemo" in m["name"].lower(), {"temp": 0.3},
     "Mistral's recommended temperature for Nemo"),
    (lambda m: m.get("arch") == "qwen3vl" and "instruct" in m["name"].lower(),
     {"temp": 0.7, "top_p": 0.8, "top_k": 20}, "Qwen3-VL Instruct's recommended sampling"),
)
# Models one particular build runs measurably faster, when it is configured
# under that label: (match, backend label, reason).
FASTEST = (
    (lambda m: m.get("arch") == "qwen35", "rdna",
     "RDNA-tuned build: reads prompts ~20% faster on this architecture "
     "(measured: Ornith 9B 427 vs 350 tok/s, Qwen3.8-27B 119 vs 101)"),
)
# Models a newer build runs that older ones can't, or runs measurably faster.
NEWEST = (
    (lambda m: m.get("arch") == "muse-glimmer",
     "newest build: runs its DFlash draft, 2-3x faster (measured)"),
    (lambda m: m.get("arch") == "inkling2_loop",
     "newest build: looped Inkling 2 models are new in llama.cpp"),
    (lambda m: m.get("arch") == "nemotron_h_moe",
     "newest build: Nemotron-H support is recent (3.5 Super fails to load on older builds)"),
    (lambda m: "ornith" in m["name"].lower(),
     "newest build: reads prompts ~65% faster than atomic (measured)"),
)
# Tensor types only some builds have (PrismML's ternary Bonsai quants).
FORK_QUANT = re.compile(r"(?:^|[-_.])(PTQ1_0|PQ2_0)(?=[-_.]|$)", re.IGNORECASE)
# Coding models get a long context: whole files, diffs and tool output.
CODER = re.compile(r"cod(?:e|er|ing)\b|coder|devstral|codestral|ornith|qwopus", re.IGNORECASE)
CODER_CTX = 131072
# Block drafts (DFlash, DSpark) are run 16 tokens long, their trained size;
# these models accept short drafts so much better that a short one wins.
DRAFT_N = (
    (lambda m: m.get("arch") == "inkling2_loop", 4,
     "Inkling 2's DSpark draft: 4-token drafts (measured, greedy: code 28 -> "
     "39 tok/s, short answers 29 -> 34, prose 28 -> 26; 8 or 16 are slower)"),
)


# MTP heads: the build's default draft length (3) and the head alone suit
# most models. These were measured faster with bench/code_bench.py.
MTP_TUNING = (
    (lambda m: m.get("arch") == "qwen4exp", 2, True,
     "Qwen4: 2-token MTP drafts plus n-gram drafts (code benchmark: writing "
     "48 -> 57 tok/s; returning an edited file 56 -> 139 tok/s; session "
     "292 -> 254 s)"),
)


# Crucible, where it can serve the model, measured with bench/code_bench.py
# against the fastest llama.cpp setup for the same model.
CRUCIBLE_WHY = ("Qwen4 measured ~2x faster than llama.cpp for coding "
                "(code benchmark: session 248 -> 137 s; prompt reading 500 -> "
                "1,850 tok/s; writing 57 -> 97 tok/s)")


def draft_n_max(model: dict) -> int:
    return next((n for match, n, _ in DRAFT_N if match(model)), 16)


def _mtp_rule(model: dict):
    return next((r for r in MTP_TUNING if r[0](model)), None)


def mtp_n_max(model: dict):
    """The MTP draft length a model runs best with, or None (build default)."""
    r = _mtp_rule(model)
    return r[1] if r else None


def mtp_with_ngram(model: dict) -> bool:
    """Whether to add n-gram drafting beside the model's MTP head."""
    r = _mtp_rule(model)
    return bool(r and r[2])


def recommended_sampling(model: dict) -> dict:
    out = {}
    for match, vals, _ in FAMILY_SAMPLING:
        if match(model):
            out.update(vals)
    out.update(model.get("sampling") or {})
    return out


def recommend(model: dict) -> dict:
    """The settings a model launches best with, and why."""
    from . import launcher                       # imports this module
    why = []
    hf = model.get("format") == "hf"
    usable = [(label, path) for label, path in config.BACKENDS.items()
              if (config.backend_kind(path) != "llama.cpp") == hf and os.path.isfile(path)]
    if hf:
        # vLLM can't load ExLlama's formats; Crucible serves only the
        # families it has a built engine for
        usable = [(l, p) for l, p in usable
                  if (config.backend_kind(p) == "vllm" and not launcher.hf_exl(model))
                  or (config.backend_kind(p) == "crucible" and launcher.crucible_loads(p, model))]
        cru = [(l, p) for l, p in usable if config.backend_kind(p) == "crucible"]
        if cru:
            usable = cru + [lp for lp in usable if lp not in cru]
            why.append(f"{cru[0][0]}: {CRUCIBLE_WHY}")
    else:
        usable = [(l, p) for l, p in usable
                  if launcher.model_loads(p, model) is not False]
        q = FORK_QUANT.search(os.path.basename(model.get("path") or "")) \
            or FORK_QUANT.search(model["name"])
        if q:
            have = [(l, p) for l, p in usable
                    if launcher.quant_supported(p, q.group(1)) is True]
            if have:
                usable = have
                why.append(f"{have[0][0]}: the build that has {q.group(1)} tensors")
    backend = None
    names = [l for l, _ in usable]
    fast = next(((b, r) for m, b, r in FASTEST if not hf and m(model) and b in names), None)
    if fast:
        backend = fast[0]
        why.append(f"{backend}: {fast[1]}")
    newest = next((r for m, r in NEWEST if not hf and m(model)), None)
    if newest and usable and backend is None:
        best = max(usable, key=lambda lp: launcher.build_number(lp[1]) or -1)
        backend = best[0]
        why.append(f"{backend}: {newest}")
    if backend is None and usable:
        names = [l for l, _ in usable]
        backend = names[0] if hf else (
            config.DEFAULT_BACKEND if config.DEFAULT_BACKEND in names else names[0])
        if backend != config.DEFAULT_BACKEND and not why:
            why.append(f"{backend}: " + ("safetensors models need a vLLM or Crucible backend" if hf
                                         else "the default build can't load this model"))
    if backend is None:
        backend = config.DEFAULT_BACKEND
        if not hf and not usable:
            why.append("no backend here can load it (its architecture or "
                       "tokenizer is too new): add a newer llama.cpp build")
        if hf and not usable:
            why.append("no backend here can load it: " + (
                "EXL3/EXL2 weights need a Crucible backend that runs this model"
                if launcher.hf_exl(model) else "add a vLLM backend"))

    ctx = config.CTX_DEFAULT
    if CODER.search(model["name"]) and not model.get("embed"):
        ctx = max(ctx, CODER_CTX)
        why.append(f"context {ctx:,}: a coding model, room for files and tool output")
    top = model.get("ctx_train")
    if top and ctx > top:
        ctx = top
        why.append(f"context {ctx:,}: the most this model was trained for")

    spec = "auto"
    if model.get("draft_path"):
        kind = model.get("draft_kind") or "mtp"
        why.append(f"spec auto: its {'MTP head' if kind == 'mtp' else kind + ' draft'} "
                   "speeds up decoding")
        dn = next((r for m, n, r in DRAFT_N if m(model)), None)
        if dn and kind != "mtp":
            why.append(dn)
        mt = _mtp_rule(model)
        if mt and kind == "mtp":
            why.append(mt[3])
    elif CODER.search(model["name"]) and not hf:
        spec = "ngram"
        why.append("spec ngram: no draft head, and code repeats enough for "
                   "context drafting to pay")
    samp = recommended_sampling(model)
    if samp:
        src = "the publisher's" if model.get("sampling") else "the family's"
        why.append(f"sampling: {src} " + ", ".join(f"{k} {v}" for k, v in samp.items()))
    return {"backend": backend, "slots": 1, "ctx": ctx, "spec": spec,
            "thinking": "off", "sampling": samp, "why": why,
            # the builds that can load it at all (the launch dialog offers only these)
            "usable": [l for l, _ in usable]}


def resolve(name: str, given: dict, model: dict = None) -> dict:
    """Every launch setting: what was given, else the model's saved one,
    else its recommended one, else the deck default. A saved backend that
    is no longer configured is ignored."""
    p = get(name)
    if p.get("backend") not in config.BACKENDS:
        p = {k: v for k, v in p.items() if k != "backend"}
    if model is None:
        from . import models
        model = models.by_name(name)
    rec = recommend(model) if model else {}
    defaults = {"backend": config.DEFAULT_BACKEND, "slots": 1,
                "ctx": config.CTX_DEFAULT, "spec": "auto", "thinking": "off"}
    return {k: given[k] if given.get(k) not in (None, "")
            else p.get(k, rec.get(k, defaults[k])) for k in KEYS}
