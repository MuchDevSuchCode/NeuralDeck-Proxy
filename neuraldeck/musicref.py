"""Song analysis for the Music tab: reference songs, fingerprints, likeness.

A reference is a song an account uploads (or picks from its library) to
match. Every analysed song, reference or made here, gets a fingerprint
from songprobe.py (tempo, key, tonal balance, timbre, dynamics, stereo,
energy arc) and, with DeSuno installed, its AI-music verdict and findings;
a deep pass separates it into stems with Demucs. `likeness` scores two
fingerprints against each other and says what to change.

The heavy work runs in the analysis environment's python, one job at a
time, so the deck never imports numpy or torch.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
import psutil

from . import config

PROBE = str(Path(__file__).with_name("songprobe.py"))
AUDIO_EXT = (".mp3", ".wav", ".flac", ".m4a", ".ogg", ".oga", ".opus", ".aac", ".aiff", ".aif", ".wma", ".mp4", ".webm")
MAX_UPLOAD = 200 * 1024 * 1024
MAX_REFS = 60                    # per account
STEMS = ("vocals", "drums", "bass", "guitar", "piano", "other")
STEMS_MIN_FREE_GB = 3.0          # Demucs on the CPU peaks near 2 GB, beside whatever models are loaded
_ID = re.compile(r"^[0-9a-f]{16}$")
_ACCT = re.compile(r"[^A-Za-z0-9._-]")

_lock = threading.Lock()
_jobs: dict = {}                 # item dir -> {"state", "step", "error", "since"}
_queue: "queue.Queue" = queue.Queue()
_worker_started = False
_caps: dict = {"at": 0.0, "value": None}


# ── where things live ────────────────────────────────────────────────────

def root() -> Path:
    return Path(config.MUSIC_OUT) / "analysis"


def _acct(name: str) -> str:
    return _ACCT.sub("_", name or "") or "default"


def ref_dir(acct: str, rid: str) -> Path:
    if not _ID.match(rid or ""):
        raise KeyError(rid)
    return root() / "refs" / _acct(acct) / rid


def song_dir(sid: str) -> Path:
    if not re.match(r"^[0-9a-f]{8,64}$", sid or ""):
        raise KeyError(sid)
    return root() / "songs" / sid


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data), "utf-8")
    os.replace(tmp, path)


# ── what the analysis environment can do ─────────────────────────────────

def capabilities(fresh: bool = False) -> dict:
    """{"ready", "desuno", "stems", "whisper", "why"}; asked of the environment, kept a minute."""
    now = time.time()
    if not fresh and _caps["value"] is not None and now - _caps["at"] < 60:
        return _caps["value"]
    out = {"ready": False, "desuno": False, "stems": False, "why": ""}
    py = config.MUSIC_ANALYSIS_PYTHON
    if not py:
        out["why"] = "no analysis python: set one under Settings → Music"
    else:
        try:
            r = subprocess.run([py, PROBE, "check", "--desuno", config.MUSIC_DESUNO or ""],
                               capture_output=True, text=True, timeout=60)
            j = json.loads(r.stdout) if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError):
            j = None
        if not j:
            out["why"] = "the analysis python cannot run (it needs numpy)"
        elif not j.get("ffmpeg"):
            out["why"] = "ffmpeg is not installed"
        else:
            out.update(ready=True, desuno=bool(j.get("desuno")),
                       stems=bool(j.get("desuno") and j.get("demucs")))
    _caps.update(at=now, value=out)
    return out


# ── jobs: one analysis at a time ─────────────────────────────────────────

def _ensure_worker() -> None:
    global _worker_started
    with _lock:
        if not _worker_started:
            threading.Thread(target=_work, name="music-analysis", daemon=True).start()
            _worker_started = True


def job(item: Path):
    return _jobs.get(str(item))


def _set_job(item: Path, **kw) -> None:
    with _lock:
        j = _jobs.setdefault(str(item), {})
        j.update(kw)


def enqueue(item: Path, audio: Path, steps: list, cleanup: bool = False) -> None:
    """Queue `steps` ("profile", "stems", "transcript") for the song at `audio`."""
    j = job(item)
    if j and j.get("state") in ("queued", "running"):
        return
    _set_job(item, state="queued", step=steps[0], error="", since=time.time())
    _queue.put((item, audio, list(steps), cleanup))
    _ensure_worker()


def _probe(args: list, timeout: float) -> dict:
    cmd = [config.MUSIC_ANALYSIS_PYTHON, PROBE] + args + ["--desuno", config.MUSIC_DESUNO or ""]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except subprocess.TimeoutExpired:
        raise RuntimeError("the analysis took too long and was stopped")
    except OSError as e:
        raise RuntimeError(f"could not start the analysis python: {e}")
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip().splitlines()
        raise RuntimeError(msg[-1][:400] if msg else "the analysis failed")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("the analysis returned nothing readable")


def _transcribe(src: Path) -> str:
    """What is sung, by the deck's whisper service; "" when it is not running."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return ""
    wav = subprocess.run([ff, "-v", "error", "-nostdin", "-i", str(src), "-t", "420", "-ac", "1",
                          "-ar", "16000", "-f", "wav", "-"], capture_output=True).stdout
    if len(wav) < 16000:
        return ""
    try:
        r = httpx.post(config.WHISPER_ENDPOINT, files={"file": ("song.wav", wav, "audio/wav")},
                       data={"response_format": "json"},
                       timeout=httpx.Timeout(config.WHISPER_TIMEOUT, connect=3.0))
        if r.status_code != 200:
            return ""
        return str(r.json().get("text") or "").strip()[:6000]
    except (httpx.HTTPError, ValueError):
        return ""


def _real_words(text: str) -> str:
    """The transcript without a speech recogniser's habits over music: a line
    said again and again is kept once, and what is left of "Music playing"
    or "Thank you." on a track with no singing is nothing."""
    out = []
    for ln in (ln.strip() for ln in text.splitlines()):
        if ln and (not out or ln.lower() != out[-1].lower()):
            out.append(ln)
    kept = [ln for ln in out if sum(1 for o in out if o.lower() == ln.lower()) <= 6]
    words = re.findall(r"[^\W\d_]+", " ".join(kept).lower())
    return "\n".join(kept) if len(set(words)) >= 15 else ""


def _work() -> None:
    while True:
        item, audio, steps, cleanup = _queue.get()
        try:
            an = _read(item / "analysis.json", {}) or {}
            for step in steps:
                _set_job(item, state="running", step=step, since=time.time())
                if step == "profile":
                    res = _probe(["profile", str(audio)], 600)
                    an.update(profile=res.get("profile"), desuno=res.get("desuno"),
                              desuno_error=res.get("desuno_error") or "")
                elif step == "stems":
                    # a song still has its fingerprint when its stems cannot be made
                    try:
                        free = psutil.virtual_memory().available / 2**30
                        if free < STEMS_MIN_FREE_GB:
                            raise RuntimeError(f"only {free:.1f} GB of memory is free and separating stems "
                                               f"needs about {STEMS_MIN_FREE_GB:.0f}: stop a model and try again")
                        res = _probe(["stems", str(audio), str(item / "stems"), "--controls"], 3600)
                        an.update(stems=res.get("stems"), stems_report=res.get("report") or "",
                                  separator=res.get("separator"), controls=res.get("controls"),
                                  stems_error="")
                    except RuntimeError as e:
                        an["stems_error"] = str(e)[:400]
                elif step == "transcript":
                    voc = (an.get("stems") or {}).get("vocals") or {}
                    src = item / "stems" / voc["file"] if voc.get("file") and voc.get("active", 0) > 0.05 else None
                    if an.get("stems") and src is None:
                        an["transcript"] = ""           # the stems say nobody sings
                    else:
                        an["transcript"] = _real_words(_transcribe(src or audio))
                an["updated"] = time.time()
                _write(item / "analysis.json", an)
            _set_job(item, state="done", error="")
        except Exception as e:  # noqa: BLE001  a failed job must not stop the worker
            _set_job(item, state="failed", error=str(e)[:400])
        finally:
            if cleanup:
                try:
                    audio.unlink()
                except OSError:
                    pass
            _queue.task_done()


def analysis(item: Path) -> dict:
    """The stored analysis and the state of any job on it."""
    an = _read(item / "analysis.json", {}) or {}
    j = job(item) or {}
    out = {"profile": an.get("profile"), "desuno": an.get("desuno"), "stems": an.get("stems"),
           "stems_report": an.get("stems_report") or "", "controls": an.get("controls"),
           "transcript": an.get("transcript"), "desuno_error": an.get("desuno_error") or "",
           "stems_error": an.get("stems_error") or "",
           "job": {"state": j.get("state") or "", "step": j.get("step") or "", "error": j.get("error") or "",
                   "seconds": round(time.time() - j["since"]) if j.get("state") in ("queued", "running") else 0}}
    return out


def stem_file(item: Path, name: str):
    if name not in STEMS:
        return None
    rel = (((_read(item / "analysis.json", {}) or {}).get("stems") or {}).get(name) or {}).get("file")
    if not rel:
        return None
    path = (item / "stems" / rel).resolve()
    return path if path.is_file() and (item / "stems").resolve() in path.parents else None


# ── references ───────────────────────────────────────────────────────────

def add_ref(acct: str, name: str, tmp: Path, source: str = "") -> dict:
    """File `tmp` (already on disk) as a reference of `acct`; the same bytes again are the same reference."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext not in AUDIO_EXT:
        tmp.unlink(missing_ok=True)
        raise ValueError("that is not an audio file the deck knows (mp3, wav, flac, m4a, ogg, opus…)")
    h = hashlib.sha256()
    with open(tmp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    rid = h.hexdigest()[:16]
    d = ref_dir(acct, rid)
    if (d / "meta.json").is_file():
        tmp.unlink(missing_ok=True)
        return _read(d / "meta.json")
    if len(list_refs(acct)) >= MAX_REFS:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"{MAX_REFS} references is the limit: delete one first")
    d.mkdir(parents=True, exist_ok=True)
    shutil.move(str(tmp), d / ("audio" + ext))
    clean = re.sub(r"[\x00-\x1f]", "", os.path.basename(name))[:160] or "song" + ext
    meta = {"id": rid, "name": clean, "ext": ext, "size": (d / ("audio" + ext)).stat().st_size,
            "added": time.time(), "source": source}
    _write(d / "meta.json", meta)
    return meta


def ref_audio(acct: str, rid: str):
    d = ref_dir(acct, rid)
    meta = _read(d / "meta.json")
    if not meta:
        return None
    path = d / ("audio" + meta["ext"])
    return path if path.is_file() else None


def ref_view(acct: str, rid: str):
    d = ref_dir(acct, rid)
    meta = _read(d / "meta.json")
    if not meta:
        return None
    an = analysis(d)
    pr = an.get("profile") or {}
    return {**meta, "duration": pr.get("duration"), "bpm": pr.get("bpm"), "key": pr.get("key"),
            "analysis": an}


def list_refs(acct: str) -> list:
    base = root() / "refs" / _acct(acct)
    out = []
    if base.is_dir():
        for d in base.iterdir():
            if _ID.match(d.name):
                v = ref_view(acct, d.name)
                if v:
                    v = dict(v)
                    an = v.pop("analysis")
                    v["job"] = an["job"]
                    v["analysed"] = bool(an.get("profile"))
                    v["verdict"] = (an.get("desuno") or {}).get("verdict")
                    out.append(v)
    return sorted(out, key=lambda v: -v.get("added", 0))


def delete_ref(acct: str, rid: str) -> bool:
    d = ref_dir(acct, rid)
    if not d.is_dir():
        return False
    shutil.rmtree(d, ignore_errors=True)
    with _lock:
        _jobs.pop(str(d), None)
        links = _read(root() / "links.json", {}) or {}
        gone = [s for s, v in links.items() if v.get("ref") == rid and v.get("acct") == _acct(acct)]
        for s in gone:
            del links[s]
        if gone:
            _write(root() / "links.json", links)
    return True


# which reference a song was made to match
def link(sid: str, acct: str, rid: str) -> None:
    with _lock:
        links = _read(root() / "links.json", {}) or {}
        links[sid] = {"ref": rid, "acct": _acct(acct)}
        _write(root() / "links.json", links)


def linked(sid: str, acct: str):
    v = (_read(root() / "links.json", {}) or {}).get(sid)
    return v["ref"] if v and v.get("acct") == _acct(acct) else None


def links_of(acct: str) -> dict:
    a = _acct(acct)
    return {s: v["ref"] for s, v in (_read(root() / "links.json", {}) or {}).items() if v.get("acct") == a}


# ── likeness ─────────────────────────────────────────────────────────────

def _near(a, b, span: float) -> float:
    """1 when equal, 0 when `span` or more apart."""
    if a is None or b is None:
        return 0.5
    return max(0.0, 1.0 - abs(float(a) - float(b)) / span)


def _corr(a: list, b: list) -> float:
    n = min(len(a or []), len(b or []))
    if n < 3:
        return 0.0
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    if va <= 1e-12 or vb <= 1e-12:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


_BAND_WORDS = {"sub": "sub-bass", "bass": "bass", "low_mid": "low mids", "mid": "mids",
               "presence": "presence (2-4 kHz)", "high": "highs", "air": "air (above 8 kHz)"}


def likeness(song: dict, ref: dict, song_stems: dict = None, ref_stems: dict = None) -> dict:
    """How closely `song` matches `ref` (two songprobe profiles), 0-100, with
    a score per aspect and what to change to get closer."""
    parts, hints = [], []

    def add(key, label, score, weight, detail):
        parts.append({"key": key, "label": label, "score": round(max(0.0, min(1.0, score)) * 100),
                      "weight": weight, "detail": detail})

    # tempo: half and double time count as near misses
    sb, rb = song.get("bpm"), ref.get("bpm")
    steady = min(song.get("strength") or 0, ref.get("strength") or 0) >= 0.15
    if sb and rb and steady:              # a song with no clear beat has no tempo to match
        direct = _near(math.log2(sb / rb), 0.0, 0.2)
        folded = max(_near(math.log2(sb / rb / 2), 0.0, 0.2), _near(math.log2(sb * 2 / rb), 0.0, 0.2)) * 0.7
        add("tempo", "Tempo", max(direct, folded), 15, f"{sb:g} BPM, reference {rb:g}")
        if direct < 0.8 and folded < 0.6:
            hints.append(f"tempo: set {rb:.0f} BPM ({'slower' if sb > rb else 'faster'} than this take's {sb:.0f})")
    # key
    if song.get("tonic") is not None and ref.get("tonic") is not None:
        st, sm, rt, rm = song["tonic"], song.get("mode"), ref["tonic"], ref.get("mode")
        if st == rt and sm == rm:
            k = 1.0
        elif (sm == "minor" and rm == "major" and (st + 3) % 12 == rt) or \
             (sm == "major" and rm == "minor" and (rt + 3) % 12 == st):
            k = 0.8                                     # relative major/minor: the same notes
        elif sm == rm and (st - rt) % 12 in (5, 7):
            k = 0.6                                     # a fifth apart
        elif st == rt:
            k = 0.5                                     # parallel major/minor
        else:
            k = 0.15
        k = max(k, 0.5 * max(0.0, _corr(song.get("chroma"), ref.get("chroma"))))
        add("key", "Key", k, 10, f"{song.get('key')}, reference {ref.get('key')}")
        if k < 0.8:
            hints.append(f"key: set {ref.get('key')}")
    # tonal balance
    sbands, rbands = song.get("bands") or {}, ref.get("bands") or {}
    common = [b for b in _BAND_WORDS if b in sbands and b in rbands]
    if common:
        # a band 30 dB under the rest is silent either way
        diffs = {b: max(-30.0, sbands[b]) - max(-30.0, rbands[b]) for b in common}
        mad = sum(abs(v) for v in diffs.values()) / len(common)
        add("balance", "Tonal balance", 1.0 - mad / 8.0, 15,
            f"average {mad:.1f} dB apart across {len(common)} bands")
        for b, v in sorted(diffs.items(), key=lambda kv: -abs(kv[1]))[:2]:
            if abs(v) >= 3.0:
                hints.append(f"tone: {'less' if v > 0 else 'more'} {_BAND_WORDS[b]} "
                             f"({abs(v):.0f} dB {'above' if v > 0 else 'below'} the reference)")
    # timbre: the spectrum's shape, and how much it moves
    if song.get("timbre") and ref.get("timbre"):
        shape = max(0.0, _corr(song["timbre"], ref["timbre"]))
        n = min(len(song.get("motion") or []), len(ref.get("motion") or []))
        move = (1.0 - min(1.0, sum(abs(a - b) for a, b in zip(song["motion"][:n], ref["motion"][:n])) / n / 6.0)
                if n else 0.5)
        add("timbre", "Timbre", (max(0.0, shape - 0.5) * 2.0) * 0.7 + move * 0.3, 20,
            f"spectral shape correlation {shape:.2f}")
    # loudness and dynamics
    dyn = (_near(song.get("lufs"), ref.get("lufs"), 8.0) + _near(song.get("lra"), ref.get("lra"), 8.0)
           + _near(song.get("crest"), ref.get("crest"), 8.0)) / 3.0
    add("dynamics", "Loudness and dynamics", dyn, 10,
        f"{song.get('lufs', 0):.1f} LUFS / range {song.get('lra', 0):.1f}, "
        f"reference {ref.get('lufs', 0):.1f} / {ref.get('lra', 0):.1f}")
    if song.get("lra") is not None and ref.get("lra") is not None and abs(song["lra"] - ref["lra"]) >= 3.5:
        hints.append("dynamics: " + ("more contrast between quiet and loud sections"
                                     if song["lra"] < ref["lra"] else "a steadier, more compressed level"))
    if song.get("crest") is not None and ref.get("crest") is not None and abs(song["crest"] - ref["crest"]) >= 4:
        hints.append("production: " + ("punchier, less limited" if song["crest"] < ref["crest"]
                                       else "denser, louder master"))
    # stereo
    add("stereo", "Stereo width", (_near(song.get("width_db"), ref.get("width_db"), 8.0)
                                   + _near(song.get("stereo_corr"), ref.get("stereo_corr"), 0.6)) / 2.0, 5,
        f"side/mid {song.get('width_db', 0):.1f} dB, reference {ref.get('width_db', 0):.1f}")
    if song.get("width_db") is not None and ref.get("width_db") is not None \
            and abs(song["width_db"] - ref["width_db"]) >= 4:
        hints.append("stereo: " + ("wider stereo image" if song["width_db"] < ref["width_db"]
                                   else "narrower, more centred mix"))
    # the song's shape over time
    if song.get("arc") and ref.get("arc"):
        c = _corr(song["arc"], ref["arc"])
        spread = _near(max(song["arc"]) - min(song["arc"]), max(ref["arc"]) - min(ref["arc"]), 20.0)
        add("arc", "Energy over time", max(0.0, c) * 0.6 + spread * 0.4, 10,
            f"energy curve correlation {c:.2f}")
    # how busy it is
    so, ro = song.get("onset_rate"), ref.get("onset_rate")
    if so and ro:
        add("rhythm", "Rhythmic density", _near(math.log2(so / ro), 0.0, 1.0), 5,
            f"{so:.1f} onsets/s, reference {ro:.1f}")
        if abs(math.log2(so / ro)) >= 0.5:
            hints.append("rhythm: " + ("sparser, fewer notes and hits" if so > ro else "busier, more rhythmic activity"))
    # length
    sd, rd = song.get("duration"), ref.get("duration")
    if sd and rd:
        add("length", "Length", _near(sd / rd, 1.0, 0.4), 5, f"{sd:.0f} s, reference {rd:.0f} s")
        if abs(sd / rd - 1.0) >= 0.15:
            hints.append(f"length: set {round(rd)} seconds")
    # the arrangement, when both were separated into stems
    if song_stems and ref_stems:
        names = [n for n in STEMS if n in song_stems and n in ref_stems]
        if names:
            floor = -30.0                                   # below this a part is not there
            tot, worst = 0.0, []
            for n in names:
                a = max(floor, song_stems[n].get("share_db", floor))
                b = max(floor, ref_stems[n].get("share_db", floor))
                tot += abs(a - b)
                worst.append((abs(a - b), n, a, b))
            score = 1.0 - (tot / len(names)) / 10.0
            sv, rv = song_stems.get("vocals") or {}, ref_stems.get("vocals") or {}
            sf, rf = (sv.get("metrics") or {}).get("f0_median_hz"), (rv.get("metrics") or {}).get("f0_median_hz")
            detail = f"parts differ by {tot / len(names):.1f} dB on average"
            if sf and rf:
                semis = abs(12.0 * math.log2(sf / rf))
                score = score * 0.75 + _near(semis, 0.0, 12.0) * 0.25
                detail += f"; voice {sf:.0f} Hz, reference {rf:.0f} Hz"
                if semis >= 5:
                    hints.append("voice: " + ("a lower-pitched singer" if sf > rf else "a higher-pitched singer"))
            add("mix", "Arrangement (stems)", score, 15, detail)
            for d, n, a, b in sorted(worst, reverse=True)[:2]:
                if d >= 6.0:
                    if b <= floor + 0.5:
                        hints.append(f"arrangement: no {n}" if n != "other" else "arrangement: fewer extra layers")
                    elif a <= floor + 0.5:
                        hints.append(f"arrangement: add {n}" if n != "other" else "arrangement: add synths/pads/strings")
                    else:
                        hints.append(f"arrangement: {'quieter' if a > b else 'more prominent'} {n}")
    total_w = sum(p["weight"] for p in parts) or 1
    score = sum(p["score"] * p["weight"] for p in parts) / total_w
    return {"score": round(score), "parts": parts, "hints": hints[:8]}


# ── putting a reference into words ───────────────────────────────────────

def _register(f0: float) -> str:
    if f0 < 140:
        return "low male vocal (bass/baritone range)"
    if f0 < 185:
        return "male vocal (tenor range)"
    if f0 < 250:
        return "mid-range vocal (high tenor or low alto)"
    return "female vocal (alto/soprano range)" if f0 < 420 else "very high vocal"


def describe(an: dict) -> dict:
    """What the measurements say, as words: {"facts": [...], "bpm", "key", "duration", "instrumental"}."""
    p = an.get("profile") or {}
    facts = []
    bpm = p.get("bpm") if (p.get("strength") or 0) >= 0.15 else None
    if bpm:
        pace = "slow" if bpm < 80 else "mid-tempo" if bpm < 112 else "upbeat" if bpm < 140 else "fast"
        facts.append(f"tempo {round(bpm)} BPM ({pace}), {'steady, strong beat' if (p.get('strength') or 0) > 0.5 else 'loose or soft pulse'}")
    key = p.get("key") if (p.get("confidence") or 0) >= 0.3 else None
    if p.get("key"):
        facts.append(f"key {p['key']}" + ("" if key else " (uncertain)"))
    if p.get("duration"):
        facts.append(f"length {round(p['duration'])} s")
    b = p.get("bands") or {}
    if b:
        low, high = b.get("sub", -99), b.get("air", -99)
        tone = []
        if b.get("bass", -99) + 0 > -4 or low > -9:
            tone.append("bass-heavy" if low > -9 else "warm, full low end")
        if high > -22:
            tone.append("bright, airy top end")
        elif high < -32:
            tone.append("dark, rolled-off highs")
        if b.get("presence", -99) > -11:
            tone.append("forward, present mids")
        facts.append("tone: " + (", ".join(tone) or "balanced") +
                     f" (spectral centroid {round(p.get('centroid_hz', 0))} Hz)")
    if p.get("lufs") is not None:
        lufs, lra, crest = p["lufs"], p.get("lra") or 0, p.get("crest") or 0
        loud = "loud, dense modern master" if lufs > -10 else "moderately loud" if lufs > -15 else "quiet, open master"
        dyn = "very dynamic" if lra > 10 else "some dynamic contrast" if lra > 5 else "flat, even level"
        facts.append(f"loudness {lufs:.0f} LUFS ({loud}), {dyn}, " +
                     ("punchy transients" if crest > 14 else "compressed, limited" if crest < 9 else "moderate punch"))
    if p.get("width_db") is not None:
        w = p["width_db"]
        facts.append("stereo: " + ("very wide" if w > -5 else "wide" if w > -9 else "moderate width" if w > -15 else "narrow, near mono"))
    arc = p.get("arc") or []
    if len(arc) >= 8:
        q = len(arc) // 4
        first, mid, last = sum(arc[:q]) / q, sum(arc[q:-q]) / (len(arc) - 2 * q), sum(arc[-q:]) / q
        shape = []
        if mid - first > 4:
            shape.append("quiet intro that builds")
        if mid - last > 4:
            shape.append("drops away at the end")
        if max(arc) - min(arc[1:-1] or arc) < 5:
            shape.append("steady energy throughout")
        elif not shape:
            shape.append("clear loud and quiet sections")
        facts.append("arc: " + ", ".join(shape))
    if p.get("onset_rate"):
        o = p["onset_rate"]
        facts.append("rhythm: " + ("sparse" if o < 2.5 else "moderately busy" if o < 5 else "dense, busy"))
    instrumental = None
    st = an.get("stems")
    if st:
        present = sorted(((v.get("share_db", -99), n) for n, v in st.items() if v.get("active", 0) > 0.08
                          and v.get("share_db", -99) > -22), reverse=True)
        if present:
            names = {"other": "other instruments (not identified)"}
            facts.append("parts by share of the mix, loudest first: " + ", ".join(
                f"{names.get(n, n)} ({s:+.0f} dB)" for s, n in present))
            if present[0][0] > -1.5:
                facts.append(f"the recording is almost entirely {present[0][1]}; everything else is faint")
        absent = [n for n in STEMS if n not in [x[1] for x in present] and n != "other"]
        if absent:
            facts.append("absent or barely there: " + ", ".join(absent))
        voc = st.get("vocals") or {}
        instrumental = not (voc.get("active", 0) > 0.08 and voc.get("share_db", -99) > -22)
        f0 = (voc.get("metrics") or {}).get("f0_median_hz")
        if not instrumental and f0:
            m = voc["metrics"]
            facts.append(f"voice: {_register(f0)}, median {f0:.0f} Hz, range {m.get('f0_p5_hz', 0):.0f}-"
                         f"{m.get('f0_p95_hz', 0):.0f} Hz")
        elif instrumental:
            facts.append("voice: none (instrumental)")
        dr = (st.get("drums") or {}).get("metrics") or {}
        if dr.get("grid_dev_ms_median") is not None and (st.get("drums") or {}).get("active", 0) > 0.08:
            facts.append("drums: " + ("tight, grid-locked" if dr["grid_dev_ms_median"] < 15 else "loose, played feel"))
    if an.get("transcript") is not None and instrumental is None:
        instrumental = len(an["transcript"]) < 40
    if not st:
        facts.append("the parts were not separated: which instruments play is unknown")
    tags = ((an.get("desuno") or {}).get("container") or {}).get("tags") or {}
    return {"facts": facts, "bpm": round(bpm) if bpm else None, "key": key,
            "duration": round(p["duration"]) if p.get("duration") else None,
            "instrumental": instrumental,
            "tags": {k: str(tags[k])[:120] for k in ("artist", "album", "genre", "date")
                     if tags.get(k)}}


def plain_style(d: dict) -> str:
    """A style line from the measurements alone, for when no chat model is running."""
    bits = [f.split(": ", 1)[-1] if f.startswith(("tone", "stereo", "arc", "voice", "drums")) else f
            for f in d["facts"] if not f.startswith(("length", "key", "absent", "loudness"))]
    if d.get("tags", {}).get("genre"):
        bits.insert(0, d["tags"]["genre"])
    if d.get("instrumental"):
        bits.append("instrumental")
    return ", ".join(bits)[:500]
