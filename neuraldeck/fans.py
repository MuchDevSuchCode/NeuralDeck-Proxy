"""Fan speed and power mode on the Sixunited AXB35-02 board.

The board's embedded controller is reached through the community driver
ec_su_axb35 (github.com/cmetz/ec-su_axb35-linux), which shows three fans, a
temperature and the power mode under /sys/class/ec_su_axb35. Without the
driver this module only reports that it is missing; scripts/install-fan-driver.sh
installs it and lets the deck's user write the control files.

The driver keeps curves in its own memory and forgets them on reboot, so what
is set here is saved in fans.json and applied again when the deck starts.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import config

ROOT = Path(os.environ.get("NEURALDECK_FAN_SYSFS") or "/sys/class/ec_su_axb35")
FILE = config.DATA_DIR / "fans.json"

FANS = {"fan1": "CPU fan 1", "fan2": "CPU fan 2", "fan3": "System fan"}
MODES = ("auto", "fixed", "curve")
POWER_MODES = ("quiet", "balanced", "performance")
LEVELS = 5                # the controller knows six steps: 0 = off, 5 = full speed
MAX_TEMP = 97             # no curve may wait longer than the stock one to reach full speed
CPU_FANS = ("fan1", "fan2")

_lock = threading.Lock()


class FanError(Exception):
    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _int(path: Path) -> int | None:
    try:
        return int(_read(path) or "")
    except ValueError:
        return None


def _curve(path: Path) -> list[int] | None:
    try:
        vals = [int(x) for x in (_read(path) or "").split(",")]
    except ValueError:
        return None
    return vals if len(vals) == LEVELS else None


def _write(path: Path, value: str) -> None:
    try:
        path.write_text(value)
    except PermissionError:
        raise FanError(f"the deck may not write the fan controls: run sudo {INSTALLER}", 403)
    except OSError as e:
        raise FanError(f"the fan controller refused {value!r}: {e.strerror or e}", 502)


def available() -> bool:
    return (ROOT / "fan1" / "mode").exists()


def writable() -> bool:
    return available() and all(os.access(ROOT / f / n, os.W_OK) for f in FANS for n in ("mode", "level"))


INSTALLER = Path(__file__).resolve().parent.parent / "scripts" / "install-fan-driver.sh"


def supported() -> bool:
    """Is this one of the boards the driver is for? The BIOS version names it."""
    return (_read(Path("/sys/class/dmi/id/bios_version")) or "").startswith("AXB35")


def power_mode() -> str | None:
    mode = _read(ROOT / "apu" / "power_mode")
    return mode if mode in POWER_MODES else None


def status() -> dict:
    if not available():
        return {"available": False, "writable": False, "supported": supported(), "path": str(ROOT),
                "installer": str(INSTALLER) if INSTALLER.exists() else "scripts/install-fan-driver.sh",
                "why": "The fan driver (ec_su_axb35) is not loaded."}
    fans = []
    for fid, label in FANS.items():
        d = ROOT / fid
        if not d.exists():
            continue
        fans.append({"id": fid, "label": label, "rpm": _int(d / "rpm"), "mode": _read(d / "mode"),
                     "level": _int(d / "level"), "rampup": _curve(d / "rampup_curve"),
                     "rampdown": _curve(d / "rampdown_curve"), "min_level": 1 if fid in CPU_FANS else 0})
    t = ROOT / "temp1"
    return {"available": True, "writable": writable(), "supported": True, "path": str(ROOT), "fans": fans,
            "installer": str(INSTALLER) if INSTALLER.exists() else "scripts/install-fan-driver.sh",
            "temp": {"now": _int(t / "temp"), "min": _int(t / "min"), "max": _int(t / "max")},
            "power_mode": _read(ROOT / "apu" / "power_mode"), "power_modes": list(POWER_MODES),
            "levels": LEVELS, "max_temp": MAX_TEMP, "saved": FILE.exists()}


def _check_curve(name: str, vals) -> list[int]:
    if not isinstance(vals, list) or len(vals) != LEVELS or not all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
        raise FanError(f"{name} needs {LEVELS} whole numbers, one temperature per speed step")
    if any(v < 0 or v > MAX_TEMP for v in vals):
        raise FanError(f"{name}: temperatures must be between 0 and {MAX_TEMP} °C")
    if any(b < a for a, b in zip(vals, vals[1:])):
        raise FanError(f"{name}: each step must start at the same or a higher temperature than the one before")
    return vals


def set_fan(fid: str, mode=None, level=None, rampup=None, rampdown=None, save: bool = True) -> None:
    if fid not in FANS:
        raise FanError("no such fan", 404)
    if not available():
        raise FanError("the fan driver is not loaded", 503)
    d = ROOT / fid
    if mode is not None and mode not in MODES:
        raise FanError("mode must be auto, fixed or curve")
    if level is not None:
        low = 1 if fid in CPU_FANS else 0
        if not isinstance(level, int) or isinstance(level, bool) or not low <= level <= LEVELS:
            raise FanError(f"level must be a whole number from {low} to {LEVELS}"
                           + (" (a CPU fan cannot be held stopped)" if low else ""))
    up = _check_curve("ramp-up", rampup) if rampup is not None else None
    down = _check_curve("ramp-down", rampdown) if rampdown is not None else None
    if up is not None or down is not None:
        u = up if up is not None else _curve(d / "rampup_curve")
        w = down if down is not None else _curve(d / "rampdown_curve")
        if u and w and any(b > a for a, b in zip(u, w)):
            raise FanError("a step must slow down at the same or a lower temperature than it speeds up at")
    with _lock:
        if up is not None:
            _write(d / "rampup_curve", ",".join(map(str, up)))
        if down is not None:
            _write(d / "rampdown_curve", ",".join(map(str, down)))
        if mode is not None:
            _write(d / "mode", mode)
        # A level only holds in fixed mode; writing it elsewhere would fight the controller.
        if level is not None and (mode or _read(d / "mode")) == "fixed":
            _write(d / "level", str(level))
        if save:
            _save()


def set_power(mode: str, save: bool = True) -> None:
    if mode not in POWER_MODES:
        raise FanError("power mode must be quiet, balanced or performance")
    if not available():
        raise FanError("the fan driver is not loaded", 503)
    with _lock:
        _write(ROOT / "apu" / "power_mode", mode)
        if save:
            _save()


def _save() -> None:
    st = status()
    if not st.get("available"):
        return
    data = {"power_mode": st["power_mode"],
            "fans": {f["id"]: {k: f[k] for k in ("mode", "level", "rampup", "rampdown")} for f in st["fans"]}}
    tmp = FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2))
        tmp.replace(FILE)
    except OSError:
        pass


def reset() -> None:
    """Everything back to the controller's own automatic behaviour; forget the saved setup."""
    if not available():
        raise FanError("the fan driver is not loaded", 503)
    with _lock:
        for fid in FANS:
            if (ROOT / fid).exists():
                _write(ROOT / fid / "mode", "auto")
        FILE.unlink(missing_ok=True)


def restore() -> str | None:
    """Apply fans.json again (the driver forgets on reboot). Returns a note on failure."""
    if not FILE.exists() or not writable():
        return None
    try:
        data = json.loads(FILE.read_text())
        if data.get("power_mode") in POWER_MODES:
            set_power(data["power_mode"], save=False)
        for fid, f in (data.get("fans") or {}).items():
            if fid in FANS and isinstance(f, dict):
                set_fan(fid, f.get("mode"), f.get("level") if f.get("mode") == "fixed" else None,
                        f.get("rampup"), f.get("rampdown"), save=False)
    except (OSError, ValueError, FanError) as e:
        return f"saved fan setup not applied: {e}"
    return None
