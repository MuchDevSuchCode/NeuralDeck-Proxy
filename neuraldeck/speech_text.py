"""Text made ready for a TTS engine, shared by the proxy's speech relay
and the deck's speak tool."""

import re

# 72°F, 72 °F, 72℉, and a bare 72F (two or three digits, no space, so
# "Room 5F" and "Vitamin C" are left alone)
_TEMP_RE = re.compile(r"(\d)\s*(?:[°º]\s*([FC])\b|(℉|℃))|(?<![\w.])(-?\d{2,3})([FC])\b")
_DEG_RE = re.compile(r"(\d)\s*[°º]")


def speakable(text: str) -> str:
    """Temperatures as words, so the TTS says "72 degrees Fahrenheit"
    rather than "72 F" or nothing at all for the degree sign."""
    def temp(m):
        n = m.group(1) or m.group(4)
        u = m.group(2) or m.group(5) or ("F" if m.group(3) == "℉" else "C")
        return f"{n} degrees {'Fahrenheit' if u == 'F' else 'Celsius'}"
    return _DEG_RE.sub(r"\1 degrees", _TEMP_RE.sub(temp, text))
