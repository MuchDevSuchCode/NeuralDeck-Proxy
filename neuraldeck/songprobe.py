"""Measure a song: what it sounds like, and whether it looks machine-made.

Run on its own, by the analysis environment's python (numpy; DeSuno and
Demucs when they are installed), never imported by the deck:

    python songprobe.py profile SONG [--desuno DIR]
    python songprobe.py stems SONG OUTDIR [--desuno DIR] [--model htdemucs_6s] [--controls]
    python songprobe.py check [--desuno DIR]

Each prints one JSON object. `profile` is the musical fingerprint the
Music tab compares songs by (tempo, key, tonal balance, timbre, dynamics,
stereo width, energy arc) plus DeSuno's verdict and findings; `stems`
separates the song with Demucs and measures every part.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

import numpy as np

SR = 44100
NOTES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Krumhansl-Kessler key profiles
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
BANDS = [("sub", 20, 60), ("bass", 60, 250), ("low_mid", 250, 500), ("mid", 500, 2000),
         ("presence", 2000, 4000), ("high", 4000, 8000), ("air", 8000, 16000)]


def _ffmpeg() -> str:
    return os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"


def decode(path: str, sr: int, channels: int, max_seconds: float = 900.0) -> np.ndarray:
    """float32 samples, shape (frames, channels)."""
    cmd = [_ffmpeg(), "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-t", str(max_seconds),
           "-ac", str(channels), "-ar", str(sr), "-f", "f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    except FileNotFoundError:
        raise SystemExit("ffmpeg is not installed")
    except subprocess.CalledProcessError as e:
        raise SystemExit("could not decode this file: " + e.stderr.decode("utf-8", "replace")[-300:])
    x = np.frombuffer(raw, dtype=np.float32)
    x = x[: (len(x) // channels) * channels].reshape(-1, channels)
    if len(x) < sr:
        raise SystemExit("the file holds less than a second of audio")
    return x


def stft_power(x: np.ndarray, n_fft: int, hop: int) -> np.ndarray:
    """Power spectrogram, frames x bins, float32."""
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    win = np.hanning(n_fft).astype(np.float32)
    n = 1 + (len(x) - n_fft) // hop
    out = np.empty((n, n_fft // 2 + 1), dtype=np.float32)
    step = 512
    for i in range(0, n, step):
        idx = (np.arange(i, min(n, i + step)) * hop)[:, None] + np.arange(n_fft)[None, :]
        out[i:i + step] = np.abs(np.fft.rfft(x[idx] * win, axis=1)) ** 2
    return out


def db(v) -> float:
    return float(10.0 * np.log10(max(float(v), 1e-20)))


def tempo(mid: np.ndarray) -> dict:
    """Tempo from the autocorrelation of an onset envelope at 100 frames/s."""
    hop = SR // 100
    p = stft_power(mid, 1024, hop)
    env = np.log1p(100.0 * np.sqrt(p))
    flux = np.maximum(0.0, np.diff(env, axis=0)).sum(axis=1)
    flux = flux - np.convolve(flux, np.ones(100) / 100.0, mode="same")   # local mean out
    flux = np.maximum(0.0, flux)
    if flux.std() < 1e-9:
        return {"bpm": None, "strength": 0.0, "onset_rate": 0.0}
    f = flux - flux.mean()
    n = 1 << int(np.ceil(np.log2(2 * len(f))))
    ac = np.fft.irfft(np.abs(np.fft.rfft(f, n)) ** 2)[: len(f)]
    ac = ac / (ac[0] + 1e-12)
    best, score = None, -1.0
    for bpm10 in range(600, 2001):          # 60.0 to 200.0 BPM in tenths
        bpm = bpm10 / 10.0
        lag = 6000.0 / bpm                  # frames per beat
        s = 0.0
        for k, w in ((1, 1.0), (2, 0.5), (4, 0.25)):     # the beat and its bars
            j = lag * k
            if j + 1 >= len(ac):
                break
            i0 = int(j)
            s += w * (ac[i0] * (1 - (j - i0)) + ac[i0 + 1] * (j - i0))
        s *= np.exp(-0.5 * (np.log2(bpm / 115.0) / 0.9) ** 2)   # mild pull to common tempi
        if s > score:
            best, score = bpm, s
    thr = flux.mean() + 1.5 * flux.std()
    peaks = (flux[1:-1] > thr) & (flux[1:-1] >= flux[:-2]) & (flux[1:-1] > flux[2:])
    return {"bpm": round(best, 1), "strength": round(float(min(1.0, score / 1.75)), 3),
            "onset_rate": round(float(peaks.sum() / (len(flux) / 100.0)), 2)}


def key_of(path: str) -> dict:
    """Key from a chroma profile, against the Krumhansl-Kessler key profiles."""
    sr = 11025
    x = decode(path, sr, 1)[:, 0]
    p = stft_power(x, 4096, 2048)
    freqs = np.fft.rfftfreq(4096, 1.0 / sr)
    use = (freqs >= 65.0) & (freqs <= 2500.0)
    pc = np.round(12.0 * np.log2(freqs[use] / 440.0) + 9.0).astype(int) % 12   # 0 = C
    mag = np.sqrt(p[:, use])
    chroma = np.zeros((len(mag), 12), dtype=np.float64)
    for c in range(12):
        chroma[:, c] = mag[:, pc == c].sum(axis=1)
    level = chroma.sum(axis=1)
    keep = level > 0.05 * level.max()
    chroma = chroma[keep] / (level[keep][:, None] + 1e-12)
    prof = chroma.mean(axis=0)
    prof = prof / (prof.sum() + 1e-12)
    scores = []
    for tonic in range(12):
        for mode, tpl in (("major", MAJOR), ("minor", MINOR)):
            scores.append((float(np.corrcoef(prof, np.roll(tpl, tonic))[0, 1]), tonic, mode))
    scores.sort(reverse=True)
    top, second = scores[0], scores[1]
    return {"key": f"{NOTES[top[1]]} {top[2]}", "tonic": top[1], "mode": top[2],
            "confidence": round(max(0.0, top[0] - second[0]) * 10.0, 2), "fit": round(top[0], 3),
            "chroma": [round(float(v), 4) for v in prof]}


def profile(path: str) -> dict:
    x = decode(path, SR, 2)
    left, right = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
    mid, side = (left + right) / 2.0, (left - right) / 2.0
    dur = len(x) / SR
    p = stft_power(mid.astype(np.float32), 4096, 2048)
    freqs = np.fft.rfftfreq(4096, 1.0 / SR)
    frame_e = p.sum(axis=1)
    active = frame_e > frame_e.max() * 1e-5          # within 50 dB of the loudest frame
    if not active.any():
        raise SystemExit("the file is silent")
    mean_spec = p[active].mean(axis=0)
    total = mean_spec[(freqs >= 20) & (freqs <= 16000)].sum() + 1e-20
    bands = {n: round(db(mean_spec[(freqs >= lo) & (freqs < hi)].sum() / total), 2) for n, lo, hi in BANDS}
    centroid = float((freqs * mean_spec).sum() / (mean_spec.sum() + 1e-20))
    # timbre: the shape of the spectrum over 24 log-spaced bands, and how much it moves
    edges = np.geomspace(40.0, 16000.0, 25)
    mel = np.stack([p[:, (freqs >= edges[i]) & (freqs < edges[i + 1])].sum(axis=1) for i in range(24)], axis=1)
    mel_db = 10.0 * np.log10(mel[active] + 1e-12)
    shape = mel_db.mean(axis=0)
    shape = shape - shape.mean()
    motion = mel_db.std(axis=0)
    # loudness (plain RMS figures; DeSuno's EBU R128 values replace them when it runs)
    ms = float((mid ** 2).mean())
    peak = float(np.abs(x).max())
    block = SR * 3
    nb = max(1, len(mid) // block)
    blocks = np.array([db((mid[i * block:(i + 1) * block] ** 2).mean()) for i in range(nb)])
    loud_blocks = blocks[blocks > blocks.max() - 40] if nb > 1 else blocks
    seg = np.array_split(mid, 32)
    arc = np.array([db((s ** 2).mean()) for s in seg])
    arc = np.maximum(arc - arc.max(), -60.0)
    m2, s2 = float((mid ** 2).mean()), float((side ** 2).mean())
    denom = float(np.sqrt((left ** 2).mean() * (right ** 2).mean()))
    out = {
        "duration": round(dur, 2),
        "lufs": round(db(ms) - 0.691, 2),
        "lra": round(float(np.percentile(loud_blocks, 95) - np.percentile(loud_blocks, 10)), 2),
        "crest": round(20.0 * np.log10(max(peak, 1e-9)) - db(ms), 2),
        "width_db": round(db(s2 / (m2 + 1e-20)), 2),
        "stereo_corr": round(float((left * right).mean() / denom), 3) if denom > 0 else 1.0,
        "centroid_hz": round(centroid, 1),
        "bands": bands,
        "timbre": [round(float(v), 2) for v in shape],
        "motion": [round(float(v), 2) for v in motion],
        "arc": [round(float(v), 1) for v in arc],
    }
    out.update(tempo(mid.astype(np.float32)))
    out.update(key_of(path))
    return out


def _add_desuno(root: str) -> bool:
    if root and os.path.isdir(os.path.join(root, "desuno")):
        if root not in sys.path:
            sys.path.insert(0, root)
        return True
    return False


def desuno_report(path: str) -> dict:
    from desuno.analyzer import analyze_file
    d = analyze_file(path).to_dict()
    feats = d.get("features") or {}
    cont = d.get("container") or {}
    return {
        "version": d.get("version"), "verdict": d.get("verdict"), "p_ai": d.get("p_ai"),
        "bits": d.get("evidence_bits"), "by_category": d.get("per_category_bits"),
        "findings": [{k: f.get(k) for k in ("id", "title", "observation", "why", "category",
                                            "direction", "effective_bits", "strength")}
                     for f in d.get("findings") or []],
        "container": {k: cont.get(k) for k in ("format", "codec", "sample_rate", "channels",
                                                "bit_rate", "duration", "lossless", "tags")},
        "errors": d.get("errors") or {},
        "features": {k: feats[k] for k in ("dyn.lufs", "dyn.lra", "dyn.crest", "dyn.tp", "st.side_mid_db",
                                           "st.corr", "spec.ceiling", "tmp.bpm", "tmp.tempo_strength",
                                           "tmp.tempo_drift_pct") if k in feats},
    }


def cmd_profile(a) -> dict:
    out = {"profile": profile(a.song), "desuno": None}
    if _add_desuno(a.desuno):
        try:
            rep = desuno_report(a.song)
            out["desuno"] = rep
            f, pr = rep["features"], out["profile"]
            for mine, theirs in (("lufs", "dyn.lufs"), ("lra", "dyn.lra"), ("crest", "dyn.crest"),
                                 ("width_db", "st.side_mid_db"), ("stereo_corr", "st.corr")):
                if isinstance(f.get(theirs), (int, float)) and np.isfinite(f[theirs]):
                    pr[mine] = round(float(f[theirs]), 3)      # EBU R128 beats plain RMS
            if isinstance(f.get("spec.ceiling"), (int, float)):
                pr["ceiling_hz"] = round(float(f["spec.ceiling"]))
        except Exception as e:  # noqa: BLE001  the fingerprint still stands without a verdict
            out["desuno_error"] = f"{type(e).__name__}: {e}"[:300]
    return out


def cmd_stems(a) -> dict:
    if not _add_desuno(a.desuno):
        raise SystemExit("stem inspection needs DeSuno: set its folder under Settings → Music")
    from desuno import stems as sm
    try:
        import demucs  # noqa: F401
    except Exception:
        raise SystemExit("Demucs is not installed in the analysis environment (pip install demucs)")
    # a marker says the separation finished: stems left by a run that was cut short are made again
    marker = os.path.join(a.out, ".separated")
    if not os.path.isfile(marker):
        shutil.rmtree(a.out, ignore_errors=True)
        os.makedirs(a.out, exist_ok=True)
        r = subprocess.run([sys.executable, "-m", "demucs", "-n", a.model, "--mp3", "--mp3-bitrate", "192",
                            "-o", a.out, a.song], capture_output=True, text=True, errors="replace")
        if r.returncode != 0 or not sm.find_stems(a.out):
            raise SystemExit("Demucs failed: " + (r.stderr or r.stdout)[-600:])
        open(marker, "w").close()
    target = sm.inspect_dir(a.out)
    controls = []
    if a.controls:
        controls = [sm.inspect_dir(d) for d in sm.bundled_control_dirs(a.model, log=lambda *_: None)]
    sm.interpret(target, controls)
    lin = {n: 10.0 ** (r.rms_db / 10.0) * max(r.duration, 1e-6) for n, r in target.items()}
    total = sum(lin.values()) or 1e-20
    stems = {}
    for name, r in target.items():
        stems[name] = {
            "file": os.path.relpath(r.path, a.out), "rms_db": round(r.rms_db, 2),
            "share_db": round(db(lin[name] / total), 2), "active": round(r.active_frac, 3),
            "metrics": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.metrics.items()
                        if isinstance(v, (int, float, str, bool))},
            "notes": [[lvl, text] for lvl, text in r.notes],
            "detector": r.detector,
        }
    return {"stems": stems, "separator": a.model, "controls": len(controls),
            "report": sm.render(target, controls, None)}


def cmd_check(a) -> dict:
    out = {"python": sys.version.split()[0], "ffmpeg": bool(shutil.which("ffmpeg")),
           "desuno": False, "demucs": False}
    if _add_desuno(a.desuno):
        try:
            import desuno.analyzer  # noqa: F401
            out["desuno"] = True
        except Exception as e:  # noqa: BLE001
            out["desuno_error"] = str(e)[:200]
    try:
        import importlib.util
        out["demucs"] = importlib.util.find_spec("demucs") is not None
    except Exception:  # noqa: BLE001
        pass
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("profile", "stems", "check"):
        sp = sub.add_parser(name)
        sp.add_argument("--desuno", default="")
        if name != "check":
            sp.add_argument("song")
        if name == "stems":
            sp.add_argument("out")
            sp.add_argument("--model", default="htdemucs_6s")
            sp.add_argument("--controls", action="store_true")
    a = ap.parse_args()
    res = {"profile": cmd_profile, "stems": cmd_stems, "check": cmd_check}[a.cmd](a)
    json.dump(res, sys.stdout, allow_nan=False, default=float)


if __name__ == "__main__":
    main()
