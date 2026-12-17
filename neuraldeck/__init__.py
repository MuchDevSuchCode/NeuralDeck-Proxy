"""NeuralDeck — a local LLM dashboard, prompt lab, benchmark tool and
multimodal proxy for llama.cpp, on Windows or Linux."""

import os
import subprocess
import time

_HERE = os.path.dirname(os.path.abspath(__file__))


def build_info() -> dict:
    """The version of the code on disk right now: {"version", "commit"}.

    The version is the time of the newest commit, as 20261217-160205, so it
    goes up with every change and nobody has to remember to raise it. A copy
    without its git history (a zip download) has no commit to read, and takes
    the time its newest source file was written instead.
    """
    try:
        out = subprocess.run(
            ["git", "-C", _HERE, "log", "-1", "--format=%cd %h", "--date=format:%Y%m%d-%H%M%S"],
            capture_output=True, text=True, timeout=5)
        # only when this package is the repository's own, not a copy that
        # merely sits inside some other checkout
        top = subprocess.run(["git", "-C", _HERE, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5)
        if (out.returncode == 0 and top.returncode == 0
                and os.path.samefile(top.stdout.strip(), os.path.dirname(_HERE))):
            version, commit = out.stdout.split()
            return {"version": version, "commit": commit}
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    try:
        newest = max(os.path.getmtime(os.path.join(_HERE, n))
                     for n in os.listdir(_HERE) if n.endswith(".py"))
        return {"version": time.strftime("%Y%m%d-%H%M%S", time.localtime(newest)), "commit": None}
    except (OSError, ValueError):
        return {"version": "unknown", "commit": None}


# read once, when the program starts: this is the code that is running,
# whatever has been fetched into the checkout since
BUILD = build_info()
__version__ = BUILD["version"]
