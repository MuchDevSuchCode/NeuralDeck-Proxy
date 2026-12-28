"""More built-in chat tools: maps, notes, memory and Paperless-ngx.

They run on the deck like the rest of tools.py, so they work the same
from the dashboard, the phone app and scheduled tasks, and everything
personal is kept per account:

  directions, find_places   OpenStreetMap: routes (drive, walk, bike) and
                            places near somewhere; "home" is the address in
                            the account's About me
  notes_search, notes_read, notes_list, notes_write
                            the account's notes vault: a folder of Markdown
                            files, which is also what an Obsidian vault is
  remember, recall, forget  facts worth keeping between chats
  paperless_search, paperless_read
                            documents in a Paperless-ngx archive

tools.py folds these in on first use, as it does the coding tools.
"""

import datetime as _dt
import json
import math
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
from pathlib import Path

import httpx

from . import config, connections, profiles
from .tools import ToolError, _account, _client, _fn, _generated, _num

_lock = threading.Lock()


def _name(user) -> str:
    return (user or {}).get("name") or ""


# ── maps ────────────────────────────────────────────────────────────────────
# Nominatim (geocoding) and the FOSSGIS OSRM servers (routing): the pair
# openstreetmap.org itself uses. Both are free and ask for light use: one
# geocoding request a second at most, and answers are remembered.

_GEO_GAP = 1.1
_geo_last = [0.0]
_geo_cache: dict = {}
_HOME = {"home", "my home", "my house", "my place", "my address", "house", "here"}
_MODES = {"drive": "car", "driving": "car", "car": "car", "walk": "foot", "walking": "foot", "foot": "foot",
          "bike": "bike", "cycling": "bike", "bicycle": "bike", "cycle": "bike"}
_LATLON = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def _geocoder() -> str:
    return (getattr(config, "MAPS_GEOCODER_URL", "") or "https://nominatim.openstreetmap.org").rstrip("/")


def _router() -> str:
    return (getattr(config, "MAPS_ROUTER_URL", "") or "https://routing.openstreetmap.de").rstrip("/")


def _nominatim(c: httpx.Client, params: dict) -> list:
    key = json.dumps(params, sort_keys=True)
    with _lock:
        hit = _geo_cache.get(key)
        if hit and time.time() - hit[0] < 6 * 3600:
            return hit[1]
        wait = _GEO_GAP - (time.time() - _geo_last[0])
        if wait > 0:
            time.sleep(wait)
        _geo_last[0] = time.time()
    for attempt in (0, 1, 2):
        r = c.get(_geocoder() + "/search", params={"format": "jsonv2", "addressdetails": 1, **params})
        if r.status_code not in (429, 502, 503, 504) or attempt == 2:
            break
        time.sleep(2.0 + attempt * 2)       # the public server sheds load now and then
        with _lock:
            _geo_last[0] = time.time()
    if r.status_code != 200:
        raise ToolError(f"the map search is busy (it answered {r.status_code}); try again in a moment")
    rows = r.json()
    with _lock:
        if len(_geo_cache) > 500:
            _geo_cache.clear()
        _geo_cache[key] = (time.time(), rows)
    return rows


def _home_address(user) -> str:
    saved = profiles.get(_name(user)) or {}
    return str(saved.get("meAddress") or "").strip()


def _place(c: httpx.Client, text, user, what: str) -> dict:
    """{"name", "lat", "lon"} for an address, a place name, "lat,lon" or "home"."""
    text = str(text or "").strip()
    if not text:
        raise ToolError(f"{what} is required: an address, a place name, or 'home'")
    m = _LATLON.match(text)
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if abs(lat) > 90 or abs(lon) > 180:
            raise ToolError(f"{what}: latitude is -90 to 90 and longitude -180 to 180")
        return {"name": f"{lat:.5f}, {lon:.5f}", "lat": lat, "lon": lon}
    label = None
    if text.lower() in _HOME:
        addr = _home_address(user)
        if not addr:
            raise ToolError("no home address is saved: the user can add one under Lumen Settings → About me, "
                            "or you can ask them for the address")
        text, label = addr.replace("\n", ", "), "home"
    rows = _nominatim(c, {"q": text[:300], "limit": 1})
    if not rows:
        raise ToolError(f"could not find '{text[:80]}' on the map; try a fuller address or add the city")
    r = rows[0]
    return {"name": label or r.get("display_name") or text, "lat": float(r["lat"]), "lon": float(r["lon"])}


def _dist(m: float) -> dict:
    return {"miles": round(m / 1609.344, 1 if m >= 1609 else 2), "km": round(m / 1000, 1 if m >= 1000 else 2)}


def _dur(s: float) -> str:
    s = int(round(s / 60.0)) * 60
    h, m = divmod(s // 60, 60)
    return (f"{h} h {m} min" if h else f"{m} min") if s >= 60 else "under a minute"


def _step_text(st: dict) -> str:
    mv = st.get("maneuver") or {}
    kind, mod, road = mv.get("type") or "", mv.get("modifier") or "", (st.get("name") or st.get("ref") or "").strip()
    onto = f" onto {road}" if road else ""
    if kind == "depart":
        return f"Head {_compass(mv.get('bearing_after'))}" + (f" on {road}" if road else "")
    if kind == "arrive":
        return "Arrive" + (f" (on the {mod})" if mod in ("left", "right") else "")
    if kind in ("roundabout", "rotary"):
        return f"At the roundabout take exit {mv.get('exit') or '?'}" + onto
    if kind in ("merge", "on ramp", "off ramp", "fork"):
        verb = {"merge": "Merge", "on ramp": "Take the ramp", "off ramp": "Take the exit", "fork": "Keep"}[kind]
        return f"{verb} {mod}".strip() + onto
    if kind in ("new name", "continue") or mod == "straight":
        return "Continue" + (f" on {road}" if road else " straight")
    if mod == "uturn":
        return "Make a U-turn" + onto
    return (f"Turn {mod}" if mod else "Continue") + onto


def _compass(deg) -> str:
    if not isinstance(deg, (int, float)):
        return "out"
    return ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"][int((deg + 22.5) % 360 // 45)]


def directions(args: dict, user=None) -> dict:
    mode = _MODES.get(str(args.get("mode") or "drive").strip().lower())
    if not mode:
        raise ToolError("mode is drive, walk or bike")
    stops = args.get("stops") or []
    if isinstance(stops, str):
        stops = [stops]
    if not isinstance(stops, list) or len(stops) > 8:
        raise ToolError("stops is a list of up to 8 places to pass on the way")
    with _client() as c:
        pts = [_place(c, args.get("origin") or "home", user, "origin")]
        pts += [_place(c, s, user, "a stop") for s in stops]
        pts.append(_place(c, args.get("destination"), user, "destination"))
        coords = ";".join(f"{p['lon']:.6f},{p['lat']:.6f}" for p in pts)
        r = c.get(f"{_router()}/routed-{mode}/route/v1/driving/{coords}",
                  params={"overview": "false", "steps": "true"})
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code != 200 or d.get("code") != "Ok" or not d.get("routes"):
        raise ToolError("no route found between those places" + (f" ({d.get('message')})" if d.get("message") else ""))
    route = d["routes"][0]
    out = {"mode": {"car": "drive", "foot": "walk", "bike": "bike"}[mode],
           "from": pts[0]["name"], "to": pts[-1]["name"],
           "distance": _dist(route["distance"]), "duration": _dur(route["duration"]),
           "duration_minutes": round(route["duration"] / 60),
           "note": "typical time without live traffic" if mode == "car" else None,
           "map": "https://www.openstreetmap.org/directions?engine=fossgis_osrm_" + mode + "&route="
                  + ";".join(f"{p['lat']:.5f},{p['lon']:.5f}" for p in (pts[0], pts[-1]))}
    if len(pts) > 2:
        out["via"] = [p["name"] for p in pts[1:-1]]
    if args.get("steps", True):
        steps = []
        for leg in route.get("legs") or []:
            for st in leg.get("steps") or []:
                text = _step_text(st)
                if steps and text.startswith("Continue") and steps[-1]["do"] == text:
                    steps[-1]["m"] += st.get("distance") or 0
                    continue
                steps.append({"do": text, "m": st.get("distance") or 0})
        out["steps"] = [s["do"] + (f", {_fmt(s['m'])}" if s["m"] >= 20 else "") for s in steps][:60]
    return {k: v for k, v in out.items() if v is not None}


def _fmt(m: float) -> str:
    return f"{m / 1609.344:.1f} mi" if m >= 320 else f"{int(round(m * 3.28084 / 50.0) * 50) or 50} ft"


def _hav(a_lat, a_lon, b_lat, b_lon) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lon - a_lon) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


# everyday words for a kind of place -> the word OpenStreetMap files it under
_KIND_WORDS = {
    "coffee": "cafe", "coffee shop": "cafe", "coffeeshop": "cafe", "gas": "fuel", "gas station": "fuel",
    "petrol": "fuel", "petrol station": "fuel", "grocery": "supermarket", "grocery store": "supermarket",
    "groceries": "supermarket", "food": "restaurant", "place to eat": "restaurant", "drugstore": "pharmacy",
    "chemist": "pharmacy", "er": "hospital", "emergency room": "hospital", "urgent care": "clinic",
    "doctor": "doctors", "vet": "veterinary", "gym": "fitness centre", "hardware": "hardware store",
    "atm": "atm", "cash machine": "atm", "ev charger": "charging station", "charger": "charging station",
    "liquor store": "alcohol", "bar": "bar", "pub": "pub", "park": "park", "movie theater": "cinema",
    "movies": "cinema", "post office": "post office", "daycare": "kindergarten", "car wash": "car wash",
    "mechanic": "car repair", "auto repair": "car repair", "dog park": "dog park", "takeout": "fast food",
    "fast food": "fast food", "burgers": "burger", "hotel": "hotel", "bakery": "bakery", "bank": "bank",
}


def _kinds(what: str) -> list:
    low = what.strip().lower()
    low = re.sub(r"^(a|an|the|nearest|closest|nearby|some)\s+", "", low)
    out = [what]
    for w in (low, low.rstrip("s")):
        if w in _KIND_WORDS and _KIND_WORDS[w] not in out:
            out.append(_KIND_WORDS[w])
    if low.endswith("s") and low[:-1] not in out and len(low) > 4:
        out.append(low[:-1])
    return out


def find_places(args: dict, user=None) -> dict:
    what = str(args.get("what") or "").strip()
    if not what:
        raise ToolError("what is required: a kind of place (pharmacy, coffee, playground) or a name")
    radius = _num(args.get("radius_miles"), "radius_miles", 0.2, 60, 5)
    limit = int(_num(args.get("limit"), "limit", 1, 20, 8))
    with _client() as c:
        near = _place(c, args.get("near") or "home", user, "near")
        dlat = radius * 1609.344 / 111320.0
        dlon = dlat / max(0.1, math.cos(math.radians(near["lat"])))
        box = f"{near['lon'] - dlon},{near['lat'] + dlat},{near['lon'] + dlon},{near['lat'] - dlat}"
        rows = []
        for q in _kinds(what):
            rows = _nominatim(c, {"q": q[:120], "viewbox": box, "bounded": 1, "limit": min(40, limit * 3)})
            if rows:
                break
    found = []
    for r in rows:
        lat, lon = float(r["lat"]), float(r["lon"])
        a = r.get("address") or {}
        street = " ".join(x for x in (a.get("house_number"), a.get("road")) if x)
        town = a.get("city") or a.get("town") or a.get("village") or a.get("suburb") or ""
        found.append({"name": r.get("name") or (r.get("display_name") or "").split(",")[0],
                      "kind": (r.get("type") or "").replace("_", " "),
                      "address": ", ".join(x for x in (street, town) if x) or r.get("display_name"),
                      "distance": _dist(_hav(near["lat"], near["lon"], lat, lon)),
                      "location": f"{lat:.5f},{lon:.5f}",
                      "_m": _hav(near["lat"], near["lon"], lat, lon)})
    found.sort(key=lambda p: p.pop("_m"))
    return {"near": near["name"], "within_miles": radius, "places": found[:limit],
            "note": None if found else "nothing by that name or kind in range; try a wider radius or another word",
            "source": "OpenStreetMap (no opening hours or ratings; distances are straight-line)"}


# ── notes ───────────────────────────────────────────────────────────────────
# A vault is a folder of Markdown files, one per account, under the notes
# directory. Opened (or synced) as an Obsidian vault it is the same notes.

NOTE_EXT = (".md", ".markdown", ".txt")
MAX_NOTE = 512 * 1024
MAX_NOTES = 20000
_SKIP_DIRS = {".obsidian", ".trash", ".git", ".history", "node_modules"}


def notes_root() -> Path:
    return Path(os.path.expanduser(str(getattr(config, "NOTES_DIR", "") or config.DATA_DIR / "notes")))


def vault(user, create: bool = True) -> Path:
    d = notes_root() / _account(user)
    if create:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def _note_files(root: Path) -> list:
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for f in files:
            if f.lower().endswith(NOTE_EXT) and not f.startswith("."):
                out.append(Path(base) / f)
                if len(out) >= MAX_NOTES:
                    return out
    return out


def _note_path(root: Path, path, must_exist: bool) -> Path:
    """The note a relative path names, inside the vault and nowhere else."""
    raw = str(path or "").strip().replace("\\", "/").strip("/")
    if not raw:
        raise ToolError("path is required, e.g. 'Recipes/Chili' or 'Ideas'")
    if raw.lower() in ("today", "daily", "daily note"):
        raw = "Daily/" + _dt.date.today().isoformat()
    if any(p in ("..", "") or p.startswith(".") for p in raw.split("/")) or len(raw) > 240:
        raise ToolError("a note path is folders and a name, without '..' or hidden parts")
    if not raw.lower().endswith(NOTE_EXT):
        raw += ".md"
    real_root = root.resolve()
    p = (root / raw).resolve()
    if real_root != p and real_root not in p.parents:
        raise ToolError("that path leaves the notes vault")
    if must_exist and not p.is_file():
        # Obsidian-style: a bare note name finds the note wherever it is filed
        stem = Path(raw).stem.lower()
        hits = [f for f in _note_files(root) if f.stem.lower() == stem]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ToolError("several notes have that name: " + ", ".join(str(h.relative_to(root)) for h in hits[:8]))
        raise ToolError(f"no note '{raw}'. notes_search or notes_list finds what exists.")
    return p


def _read_note(p: Path) -> str:
    try:
        if p.stat().st_size > MAX_NOTE:
            return p.read_bytes()[:MAX_NOTE].decode("utf-8", "replace") + "\n…[cut]"
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise ToolError(f"could not read the note: {e}")


def _when(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def notes_list(args: dict, user=None) -> dict:
    root = vault(user)
    folder = str(args.get("folder") or "").strip().strip("/")
    files = _note_files(root)
    if folder:
        files = [f for f in files if str(f.relative_to(root)).lower().startswith(folder.lower() + "/")]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    limit = int(_num(args.get("limit"), "limit", 1, 300, 60))
    folders = sorted({str(f.relative_to(root).parent) for f in files} - {"."})
    return {"count": len(files), "folders": folders[:100],
            "notes": [{"path": str(f.relative_to(root)), "modified": _when(f.stat().st_mtime)} for f in files[:limit]],
            "note": None if files else "the vault is empty; notes_write makes the first note"}


def notes_read(args: dict, user=None) -> dict:
    root = vault(user)
    p = _note_path(root, args.get("path"), True)
    text = _read_note(p)
    cap = int(_num(args.get("max_chars"), "max_chars", 500, 60000, 16000))
    return {"path": str(p.relative_to(root.resolve())) if root.resolve() in p.parents else p.name,
            "modified": _when(p.stat().st_mtime), "chars": len(text),
            "content": text[:cap] + ("\n…[cut; raise max_chars to read more]" if len(text) > cap else "")}


def notes_search(args: dict, user=None) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("query is required")
    words = [w for w in re.findall(r"[\w#'-]+", query.lower()) if len(w) > 1][:12] or [query.lower()]
    root = vault(user)
    limit = int(_num(args.get("limit"), "limit", 1, 30, 8))
    hits = []
    for f in _note_files(root):
        text = _read_note(f)
        low, title = text.lower(), str(f.relative_to(root)).lower()
        found = [w for w in words if w in low or w in title]
        if len(found) < max(1, math.ceil(len(words) * 0.6)):
            continue
        score = sum(min(low.count(w), 8) for w in found) + 6 * sum(w in title for w in words) + 10 * (query.lower() in low)
        at = min((low.find(w) for w in found if w in low), default=0)
        start = max(0, at - 120)
        snippet = re.sub(r"\s+", " ", text[start:start + 360]).strip()
        hits.append((len(found), score, f.stat().st_mtime,
                     {"path": str(f.relative_to(root)), "modified": _when(f.stat().st_mtime),
                      "snippet": ("…" if start else "") + snippet}))
    hits.sort(key=lambda h: h[:3], reverse=True)
    return {"query": query, "matches": len(hits), "notes": [h[3] for h in hits[:limit]],
            "note": None if hits else "no note matches; notes_list shows what the vault holds"}


def notes_write(args: dict, user=None) -> dict:
    root = vault(user)
    p = _note_path(root, args.get("path"), False)
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ToolError("content is required: the Markdown to write")
    if len(content.encode("utf-8")) > MAX_NOTE:
        raise ToolError(f"a note is at most {MAX_NOTE // 1024} KB")
    mode = str(args.get("mode") or "append").strip().lower()
    if mode not in ("append", "create", "replace"):
        raise ToolError("mode is append (default), create or replace")
    exists = p.is_file()
    if mode == "create" and exists:
        raise ToolError("that note exists already; use mode append or replace, or another path")
    kept = None
    if exists and mode == "replace":
        # nothing a model overwrites is lost: the old text is kept beside the vault's notes
        hist = root / ".history"
        hist.mkdir(exist_ok=True, mode=0o700)
        kept = hist / f"{p.stem}-{time.strftime('%Y%m%d-%H%M%S')}{p.suffix}"
        shutil.copy2(p, kept)
    if exists and mode == "append":
        old = _read_note(p)
        if len(old.encode("utf-8")) + len(content.encode("utf-8")) > MAX_NOTE:
            raise ToolError("that note is full; start a new one")
        text = old.rstrip("\n") + "\n\n" + content.strip("\n") + "\n"
    else:
        text = content.strip("\n") + "\n"
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".nd-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return {"path": str(p.relative_to(root.resolve())), "chars": len(text),
            "did": "created" if not exists else ("replaced" if mode == "replace" else "appended to"),
            "previous_version": (".history/" + kept.name) if kept else None}


# ── memory ──────────────────────────────────────────────────────────────────
# Facts an account's chats decided were worth keeping, one JSON file per
# account. The model saves and looks them up with tools; the chat also puts
# the newest ones in front of the model at the start of every conversation.

MEM_MAX = 400
MEM_CHARS = 400
_mem_lock = threading.Lock()


def _mem_file(name: str) -> Path:
    return config.DATA_DIR / "memory" / (_account({"name": name}) + ".json")


def memory_items(name: str) -> list:
    try:
        d = json.loads(_mem_file(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [m for m in (d.get("items") if isinstance(d, dict) else []) or []
            if isinstance(m, dict) and isinstance(m.get("text"), str) and m.get("id")]


def _mem_write(name: str, items: list) -> None:
    path = _mem_file(name)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".mem-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"items": items}, f, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", text.lower()).strip()


def memory_delete(name: str, mid=None) -> int:
    """Forget one memory by id, or with no id all of them; how many went."""
    with _mem_lock:
        items = memory_items(name)
        keep = [] if mid is None else [m for m in items if m["id"] != mid]
        if len(keep) != len(items):
            _mem_write(name, keep)
        return len(items) - len(keep)


def memory_prompt(name: str, limit: int = 40, chars: int = 2400) -> str:
    """The newest memories as a block for the system message; "" with none."""
    items = sorted(memory_items(name), key=lambda m: m.get("updated") or 0, reverse=True)
    lines, used = [], 0
    for m in items[:limit]:
        line = "- " + m["text"] + (f" (about: {m['about']})" if m.get("about") else "")
        if used + len(line) > chars:
            break
        lines.append(line)
        used += len(line)
    if not lines:
        return ""
    more = len(items) - len(lines)
    return ("What you remember about the user from earlier chats (saved with the remember tool; "
            "use it when it helps, and do not recite it unasked):\n" + "\n".join(lines)
            + (f"\n({more} older memories: the recall tool searches them.)" if more > 0 else ""))


def remember(args: dict, user=None) -> dict:
    text = re.sub(r"\s+", " ", str(args.get("fact") or "")).strip()
    if len(text) < 4:
        raise ToolError("fact is required: one self-contained sentence, e.g. 'Their daughter Mia is allergic to peanuts.'")
    if len(text) > MEM_CHARS:
        raise ToolError(f"a memory is one fact of at most {MEM_CHARS} characters; save several short ones instead")
    about = re.sub(r"\s+", " ", str(args.get("about") or "")).strip()[:60]
    replaces = str(args.get("replaces") or "").strip()
    name, now = _name(user), int(time.time())
    with _mem_lock:
        items = memory_items(name)
        old = next((m for m in items if m["id"] == replaces), None) if replaces else None
        if replaces and old is None:
            raise ToolError(f"no memory with id {replaces}; recall lists them with their ids")
        same = next((m for m in items if _norm(m["text"]) == _norm(text)), None)
        if old is not None:
            old.update(text=text, about=about or old.get("about") or "", updated=now)
            did, mid = "updated", old["id"]
        elif same is not None:
            same["updated"] = now
            did, mid = "already known", same["id"]
        else:
            if len(items) >= MEM_MAX:
                raise ToolError(f"memory is full ({MEM_MAX} facts); forget something first")
            mid = secrets.token_hex(3)
            items.append({"id": mid, "text": text, "about": about, "created": now, "updated": now})
            did = "saved"
        _mem_write(name, items)
    return {"did": did, "id": mid, "total": len(items)}


def _mem_view(m: dict) -> dict:
    out = {"id": m["id"], "fact": m["text"], "saved": time.strftime("%Y-%m-%d", time.localtime(m.get("updated") or 0))}
    if m.get("about"):
        out["about"] = m["about"]
    return out


def _mem_match(items: list, query: str) -> list:
    words = [w for w in _norm(query).split() if len(w) > 2] or _norm(query).split()
    scored = []
    for m in items:
        hay = _norm(m["text"] + " " + (m.get("about") or ""))
        n = sum(1 for w in words if w in hay)
        if n:
            scored.append((n, m.get("updated") or 0, m))
    scored.sort(key=lambda s: s[:2], reverse=True)
    return [s[2] for s in scored]


def recall(args: dict, user=None) -> dict:
    items = memory_items(_name(user))
    query = str(args.get("query") or "").strip()
    limit = int(_num(args.get("limit"), "limit", 1, 100, 25))
    if query:
        found = _mem_match(items, query)
    else:
        found = sorted(items, key=lambda m: m.get("updated") or 0, reverse=True)
    return {"total": len(items), "memories": [_mem_view(m) for m in found[:limit]],
            "note": None if found else ("nothing saved matches that" if items else "nothing has been saved yet")}


def forget(args: dict, user=None) -> dict:
    mid, name = str(args.get("id") or "").strip(), _name(user)
    if not mid:
        raise ToolError("id is required: recall lists the memories with their ids")
    if not memory_delete(name, mid):
        raise ToolError(f"no memory with id {mid}")
    return {"did": "forgotten", "id": mid, "total": len(memory_items(name))}


# ── Paperless-ngx ───────────────────────────────────────────────────────────
# The deck's owner sets where the archive is; each account uses its own
# Paperless token (or the shared one from Settings when it has none).

def paperless_base() -> str:
    return (getattr(config, "PAPERLESS_URL", "") or "").strip().rstrip("/")


def paperless_token(user) -> str:
    return connections.token(_name(user), "paperless") or (getattr(config, "PAPERLESS_TOKEN", "") or "").strip()


def _pl(c: httpx.Client, user, path: str, **params):
    base, tok = paperless_base(), paperless_token(user)
    if not base:
        raise ToolError("Paperless-ngx is not set up: its address goes under Settings → Tool Integrations")
    if not tok:
        raise ToolError("no Paperless token for this account: add one under Lumen Settings → Connections")
    r = c.get(base + path, params=params or None,
              headers={"Authorization": "Token " + tok, "Accept": "application/json"})
    if r.status_code in (401, 403):
        raise ToolError("Paperless refused the token; save a new one under Lumen Settings → Connections")
    if r.status_code == 404:
        raise ToolError("Paperless has no such document")
    if r.status_code != 200:
        raise ToolError(f"Paperless answered {r.status_code}")
    return r


_pl_names: dict = {}


def _pl_lookup(c: httpx.Client, user, kind: str) -> dict:
    """id -> name for tags, correspondents or document types, remembered ten minutes."""
    key = (paperless_base(), paperless_token(user)[-8:], kind)
    hit = _pl_names.get(key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    names, page = {}, 1
    while page and page <= 20:
        d = _pl(c, user, f"/api/{kind}/", page=page, page_size=250).json()
        for row in d.get("results") or []:
            names[row.get("id")] = row.get("name")
        page = page + 1 if d.get("next") else 0
    _pl_names[key] = (time.time(), names)
    return names


def _pl_doc(d: dict, tags: dict, corr: dict, types: dict) -> dict:
    out = {"id": d.get("id"), "title": d.get("title"), "date": str(d.get("created") or "")[:10],
           "correspondent": corr.get(d.get("correspondent")), "type": types.get(d.get("document_type")),
           "tags": [tags.get(t, str(t)) for t in d.get("tags") or []],
           "link": f"{paperless_base()}/documents/{d.get('id')}/details"}
    return {k: v for k, v in out.items() if v not in (None, [], "")}


def _pl_id(names: dict, wanted: str, kind: str):
    low = wanted.strip().lower()
    hit = [i for i, n in names.items() if (n or "").lower() == low] or \
          [i for i, n in names.items() if low in (n or "").lower()]
    if not hit:
        raise ToolError(f"Paperless has no {kind} like '{wanted}'. It has: " + ", ".join(sorted(filter(None, names.values()))[:40]))
    return hit[0]


def paperless_search(args: dict, user=None) -> dict:
    query = str(args.get("query") or "").strip()
    limit = int(_num(args.get("limit"), "limit", 1, 25, 8))
    params = {"page_size": limit, "ordering": "-created"}
    with _client() as c:
        tags, corr = _pl_lookup(c, user, "tags"), _pl_lookup(c, user, "correspondents")
        types = _pl_lookup(c, user, "document_types")
        if query:
            params["query"] = query[:300]
            params.pop("ordering")          # full-text search ranks by relevance
        if args.get("tag"):
            params["tags__id__all"] = _pl_id(tags, str(args["tag"]), "tag")
        if args.get("correspondent"):
            params["correspondent__id"] = _pl_id(corr, str(args["correspondent"]), "correspondent")
        if args.get("type"):
            params["document_type__id"] = _pl_id(types, str(args["type"]), "document type")
        for key, field in (("after", "created__date__gte"), ("before", "created__date__lte")):
            if args.get(key):
                if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(args[key])):
                    raise ToolError(f"{key} is a date, YYYY-MM-DD")
                params[field] = str(args[key])
        d = _pl(c, user, "/api/documents/", **params).json()
    docs = []
    for row in d.get("results") or []:
        doc = _pl_doc(row, tags, corr, types)
        hl = ((row.get("__search_hit__") or {}).get("highlights") or "")
        snippet = re.sub(r"<[^>]+>", "", hl) or (row.get("content") or "")[:240]
        doc["snippet"] = re.sub(r"\s+", " ", snippet).strip()[:300]
        docs.append(doc)
    return {"query": query or None, "total": d.get("count"), "documents": docs,
            "note": None if docs else "no document matches; try fewer words, or drop a filter"}


def paperless_read(args: dict, user=None) -> dict:
    try:
        did = int(args.get("id"))
    except (TypeError, ValueError):
        raise ToolError("id is required: the number paperless_search gave")
    cap = int(_num(args.get("max_chars"), "max_chars", 500, 60000, 12000))
    with _client() as c:
        row = _pl(c, user, f"/api/documents/{did}/").json()
        out = _pl_doc(row, _pl_lookup(c, user, "tags"), _pl_lookup(c, user, "correspondents"),
                      _pl_lookup(c, user, "document_types"))
        text = row.get("content") or ""
        out["chars"] = len(text)
        out["content"] = text[:cap] + ("\n…[cut; raise max_chars to read more]" if len(text) > cap else "")
        if args.get("download"):
            r = _pl(c, user, f"/api/documents/{did}/download/")
            if len(r.content) > 40 * 1024 * 1024:
                raise ToolError("that file is over 40 MB; open it in Paperless instead")
            ext = Path(row.get("original_file_name") or row.get("archived_file_name") or "x.pdf").suffix or ".pdf"
            path, url = _generated(user, ext if re.match(r"^\.[A-Za-z0-9]{1,8}$", ext) else ".pdf",
                                   re.sub(r"[^\w-]+", "-", str(row.get("title") or "document"))[:40])
            path.write_bytes(r.content)
            out["file_url"] = url
    return out


# ── Music Assistant ─────────────────────────────────────────────────────────
# A Music Assistant server plays the household's streaming services (YouTube
# Music, Spotify, radio, local files) on its speakers, TVs and casts. The
# deck talks to its JSON API with one token from Settings; the players are
# the household's, so these tools are not per account.

_MA_KINDS = {"track": "tracks", "song": "tracks", "album": "albums", "artist": "artists", "playlist": "playlists",
             "radio": "radio", "station": "radio", "podcast": "podcasts", "audiobook": "audiobooks"}
_MA_MODES = {"play": "play", "now": "play", "replace": "replace", "next": "next", "add": "add", "queue": "add"}


def ma_base() -> str:
    return (getattr(config, "MUSIC_ASSISTANT_URL", "") or "").strip().rstrip("/")


def _ma_token() -> str:
    return (getattr(config, "MUSIC_ASSISTANT_TOKEN", "") or "").strip()


def _ma(c: httpx.Client, command: str, **args):
    base, tok = ma_base(), _ma_token()
    if not base or not tok:
        raise ToolError("Music Assistant is not set up: its address and a token go under Settings → Tool Integrations")
    try:
        r = c.post(base + "/api", json={"message_id": "1", "command": command, "args": args},
                   headers={"Authorization": "Bearer " + tok})
    except httpx.HTTPError:
        raise ToolError("Music Assistant is not answering; is it running?")
    if r.status_code in (401, 403):
        raise ToolError("Music Assistant refused the deck's token; make a new one in its Settings → Profile")
    if r.status_code != 200:
        try:
            why = r.json().get("details") or r.json().get("error") or r.text
        except ValueError:
            why = r.text
        raise ToolError(f"Music Assistant: {str(why)[:300] or r.status_code}")
    try:
        return r.json()
    except ValueError:
        return None


def _ma_player_view(p: dict) -> dict:
    cm = p.get("current_media") or {}
    out = {"name": p.get("name"), "state": p.get("playback_state"), "volume": p.get("volume_level"),
           "muted": p.get("volume_muted") or None,
           "playing": " – ".join(x for x in (cm.get("artist"), cm.get("title")) if x) or None,
           "album": cm.get("album") or None}
    return {k: v for k, v in out.items() if v is not None}


def _ma_players(c: httpx.Client) -> list:
    return [p for p in _ma(c, "players/all") or [] if p.get("available") and p.get("enabled", True)]


def _ma_pick(players: list, wanted) -> dict:
    """The player a name means; with no name, the only one, or the one playing."""
    if not players:
        raise ToolError("Music Assistant has no players available: add one in its Settings → Players")
    names = ", ".join(p.get("name") or "?" for p in players)
    exact = [p for p in players if p.get("player_id") == str(wanted or "").strip()]
    if exact:
        return exact[0]
    w = re.sub(r"[^a-z0-9 ]+", " ", str(wanted or "").lower()).strip()
    if not w:
        if len(players) == 1:
            return players[0]
        busy = [p for p in players if p.get("playback_state") in ("playing", "paused")]
        if len(busy) == 1:
            return busy[0]
        raise ToolError("which player? There are: " + names)
    norm = lambda p: re.sub(r"[^a-z0-9 ]+", " ", (p.get("name") or "").lower()).strip()
    hit = [p for p in players if norm(p) == w] or [p for p in players if w in norm(p)] or \
          [p for p in players if all(x in norm(p) for x in w.split())]
    if len(hit) != 1:
        raise ToolError((f"no player like '{wanted}'" if not hit else f"'{wanted}' fits several players") + ". There are: " + names)
    return hit[0]


def _ma_item(it: dict, kind: str) -> dict:
    artists = ", ".join(a.get("name") or "" for a in it.get("artists") or [] if isinstance(a, dict))
    album = (it.get("album") or {}).get("name") if isinstance(it.get("album"), dict) else None
    out = {"type": kind, "name": it.get("name"), "artist": artists or None, "album": album,
           "year": it.get("year") or None, "from": it.get("provider"), "uri": it.get("uri")}
    if it.get("duration"):
        out["length"] = f"{int(it['duration']) // 60}:{int(it['duration']) % 60:02d}"
    return {k: v for k, v in out.items() if v}


def _ma_search(c: httpx.Client, query: str, kind, limit: int) -> list:
    args = {"search_query": query[:200], "limit": limit}
    key = None
    if kind:
        key = _MA_KINDS.get(str(kind).strip().lower().rstrip("s") if str(kind).lower() != "radios" else "radio")
        if not key:
            raise ToolError("type is one of: track, album, artist, playlist, radio, podcast, audiobook")
        args["media_types"] = [{"tracks": "track", "albums": "album", "artists": "artist", "playlists": "playlist",
                                "radio": "radio", "podcasts": "podcast", "audiobooks": "audiobook"}[key]]
    res = _ma(c, "music/search", **args) or {}
    out = []
    for group in ([key] if key else ["tracks", "albums", "artists", "playlists", "radio", "podcasts", "audiobooks"]):
        for it in (res.get(group) or [])[:limit]:
            if isinstance(it, dict) and it.get("uri"):
                out.append(_ma_item(it, group.rstrip("s") if group != "radio" else "radio"))
    return out


def music_players(args: dict) -> dict:
    with _client() as c:
        players = _ma_players(c)
    return {"players": [_ma_player_view(p) for p in players],
            "note": None if players else "no players are available; add one in Music Assistant → Settings → Players"}


def music_search(args: dict) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("query is required")
    limit = int(_num(args.get("limit"), "limit", 1, 15, 5))
    with _client() as c:
        found = _ma_search(c, query, args.get("type"), limit)
    return {"query": query, "results": found,
            "note": None if found else "nothing found; with no streaming service connected in Music Assistant only "
                                       "its own library is searched"}


def music_play(args: dict) -> dict:
    uri, query = str(args.get("uri") or "").strip(), str(args.get("query") or "").strip()
    if not uri and not query:
        raise ToolError("say what to play: a query (with an optional type), or a uri from music_search")
    mode = _MA_MODES.get(str(args.get("mode") or "play").strip().lower())
    if not mode:
        raise ToolError("mode is play (now, keeping the queue), replace (clear the queue), next, or add (to the end)")
    with _client() as c:
        player = _ma_pick(_ma_players(c), args.get("player"))
        picked = None
        if not uri:
            found = _ma_search(c, query, args.get("type"), 5)
            if not found:
                raise ToolError(f"nothing found for '{query}'; try other words, or music_search to see what there is")
            picked = found[0]
            uri = picked["uri"]
        extra = {}
        if args.get("radio"):
            extra["radio_mode"] = True
        if isinstance(args.get("shuffle"), bool):
            extra["shuffle"] = args["shuffle"]
        _ma(c, "player_queues/play_media", queue_id=player["player_id"], media=uri, option=mode, **extra)
        if args.get("volume") is not None:
            _ma(c, "players/cmd/volume_set", player_id=player["player_id"],
                volume_level=int(_num(args.get("volume"), "volume", 0, 100, 30)))
    return {"did": {"play": "playing", "replace": "playing", "next": "queued next", "add": "added to the queue"}[mode],
            "on": player.get("name"), "what": picked or {"uri": uri}, "radio": bool(args.get("radio")) or None}


def music_control(args: dict) -> dict:
    action = str(args.get("action") or "").strip().lower().replace(" ", "_")
    queue_cmds = {"pause": "pause", "resume": "play", "play": "play", "stop": "stop", "next": "next",
                  "skip": "next", "previous": "previous", "back": "previous"}
    with _client() as c:
        player = _ma_pick(_ma_players(c), args.get("player"))
        pid = player["player_id"]
        if action in queue_cmds:
            _ma(c, "player_queues/" + queue_cmds[action], queue_id=pid)
        elif action in ("volume", "set_volume"):
            if args.get("value") is None:
                raise ToolError("value is required for volume: 0 to 100")
            _ma(c, "players/cmd/volume_set", player_id=pid, volume_level=int(_num(args.get("value"), "value", 0, 100, 30)))
        elif action in ("volume_up", "louder"):
            _ma(c, "players/cmd/volume_up", player_id=pid)
        elif action in ("volume_down", "quieter"):
            _ma(c, "players/cmd/volume_down", player_id=pid)
        elif action in ("mute", "unmute"):
            _ma(c, "players/cmd/volume_mute", player_id=pid, muted=action == "mute")
        elif action in ("shuffle", "shuffle_on", "shuffle_off"):
            on = action != "shuffle_off" and args.get("value") not in (False, 0, "off", "false")
            _ma(c, "player_queues/shuffle", queue_id=pid, shuffle_enabled=bool(on))
        elif action in ("clear", "clear_queue"):
            _ma(c, "player_queues/clear", queue_id=pid)
        else:
            raise ToolError("action is one of: pause, resume, stop, next, previous, volume (with value 0-100), "
                            "volume_up, volume_down, mute, unmute, shuffle_on, shuffle_off, clear_queue")
        time.sleep(0.6)
        now = next((p for p in _ma_players(c) if p.get("player_id") == pid), player)
    return {"did": action, **_ma_player_view(now)}


# ── definitions ─────────────────────────────────────────────────────────────

_PLACE = "An address, a place name, 'latitude,longitude', or 'home' for the user's saved home address."

DEFINITIONS = [
    _fn("directions",
        "A route between two places on OpenStreetMap: distance, typical travel time and turn-by-turn steps, by car, "
        "on foot or by bike. Use it for 'how far', 'how long to get to', and directions. Times have no live traffic.",
        {"destination": {"type": "string", "description": _PLACE},
         "origin": {"type": "string", "description": _PLACE + " Default: home."},
         "mode": {"type": "string", "enum": ["drive", "walk", "bike"], "description": "Default drive."},
         "stops": {"type": "array", "items": {"type": "string"}, "description": "Places to pass on the way, in order."},
         "steps": {"type": "boolean", "description": "Include turn-by-turn steps (default true)."}},
        required=["destination"]),
    _fn("find_places",
        "Places of a kind (pharmacy, coffee, playground, hardware store) or with a name, near somewhere, nearest "
        "first, from OpenStreetMap. No opening hours or ratings: use web_search for those.",
        {"what": {"type": "string", "description": "A kind of place or a name."},
         "near": {"type": "string", "description": _PLACE + " Default: home."},
         "radius_miles": {"type": "number", "description": "How far to look, 0.2–60 (default 5)."},
         "limit": {"type": "integer", "description": "Places to return, 1–20 (default 8)."}},
        required=["what"]),
    _fn("notes_search",
        "Search the user's own notes (their Markdown vault) for words; returns matching notes with a snippet. "
        "Use it first for anything the user may have written down: plans, lists, recipes, ideas, meeting notes.",
        {"query": {"type": "string"},
         "limit": {"type": "integer", "description": "Notes to return, 1–30 (default 8)."}},
        required=["query"]),
    _fn("notes_read",
        "Read one of the user's notes in full.",
        {"path": {"type": "string", "description": "The note's path from notes_search or notes_list, or just its name. 'today' is today's daily note."},
         "max_chars": {"type": "integer", "description": "Characters to return (default 16000)."}},
        required=["path"]),
    _fn("notes_list",
        "List the user's notes, most recently changed first, with the vault's folders.",
        {"folder": {"type": "string", "description": "Only notes in this folder."},
         "limit": {"type": "integer", "description": "Notes to return (default 60)."}}),
    _fn("notes_write",
        "Write to the user's notes: add to a note (the default), start a new one, or replace one. Use it when the "
        "user asks to note, jot down, save or log something. Markdown; link notes with [[Note Name]].",
        {"path": {"type": "string", "description": "Folders and a name, e.g. 'Recipes/Chili'. 'today' is today's daily note."},
         "content": {"type": "string", "description": "The Markdown to write."},
         "mode": {"type": "string", "enum": ["append", "create", "replace"],
                  "description": "append adds to the end, making the note if needed (default); create fails if it exists; "
                                 "replace overwrites (the old text is kept in .history)."}},
        required=["path", "content"]),
    _fn("remember",
        "Save one lasting fact about the user for future chats: who is in their life, preferences, projects, "
        "decisions, things they ask you to remember. One short self-contained sentence per call. Never save "
        "passwords, keys or card numbers, and do not save passing remarks.",
        {"fact": {"type": "string", "description": "One sentence that will make sense on its own months from now."},
         "about": {"type": "string", "description": "Who or what it is about, e.g. 'Mia', 'work', 'diet'."},
         "replaces": {"type": "string", "description": "The id of an older memory this corrects or updates."}},
        required=["fact"]),
    _fn("recall",
        "Look up what was saved about the user in earlier chats. With a query, the memories that match; without, "
        "the most recent. Each comes with the id that remember (replaces) and forget take.",
        {"query": {"type": "string", "description": "Words to look for, e.g. a name or a topic."},
         "limit": {"type": "integer", "description": "Memories to return (default 25)."}}),
    _fn("forget",
        "Delete one saved memory, when the user asks you to forget something or a fact is no longer true.",
        {"id": {"type": "string", "description": "The memory's id, from recall."}},
        required=["id"]),
    _fn("paperless_search",
        "Search the household's scanned paperwork in Paperless-ngx (letters, bills, contracts, statements, manuals, "
        "certificates) by words in the text, with optional filters. Returns documents with a snippet and their id.",
        {"query": {"type": "string", "description": "Words to find in the documents. Omit to list the newest."},
         "tag": {"type": "string"}, "correspondent": {"type": "string", "description": "Who it is from."},
         "type": {"type": "string", "description": "Document type, e.g. invoice."},
         "after": {"type": "string", "description": "Dated on or after, YYYY-MM-DD."},
         "before": {"type": "string", "description": "Dated on or before, YYYY-MM-DD."},
         "limit": {"type": "integer", "description": "Documents to return, 1–25 (default 8)."}}),
    _fn("paperless_read",
        "Read one Paperless-ngx document's text and details by id.",
        {"id": {"type": "integer", "description": "The id from paperless_search."},
         "max_chars": {"type": "integer", "description": "Characters of text to return (default 12000)."},
         "download": {"type": "boolean", "description": "Also fetch the file itself and return a link to it."}},
        required=["id"]),
    _fn("music_play",
        "Play music on one of the home's speakers, TVs or casts through Music Assistant (YouTube Music and the other "
        "connected services). Give what to play in words and it plays the best match; this is real playback in the "
        "house, not the deck's own song generator.",
        {"query": {"type": "string", "description": "What to play: a song, album, artist, playlist or station, e.g. 'Kind of Blue Miles Davis'."},
         "type": {"type": "string", "enum": ["track", "album", "artist", "playlist", "radio", "podcast", "audiobook"],
                  "description": "What kind of thing the query names, when it matters."},
         "player": {"type": "string", "description": "Which player, by name (music_players lists them). Omit when there is only one, or one is already playing."},
         "mode": {"type": "string", "enum": ["play", "replace", "next", "add"],
                  "description": "play starts it now (default); replace also clears the queue; next and add queue it."},
         "radio": {"type": "boolean", "description": "Keep going with similar music afterwards."},
         "shuffle": {"type": "boolean"}, "volume": {"type": "integer", "description": "Also set the volume, 0–100."},
         "uri": {"type": "string", "description": "An exact item from music_search, instead of a query."}}),
    _fn("music_control",
        "Control what is playing on a Music Assistant player: pause, resume, stop, next, previous, volume, mute, shuffle.",
        {"action": {"type": "string", "enum": ["pause", "resume", "stop", "next", "previous", "volume", "volume_up",
                                               "volume_down", "mute", "unmute", "shuffle_on", "shuffle_off", "clear_queue"]},
         "player": {"type": "string", "description": "Which player, by name. Omit when there is only one, or one is playing."},
         "value": {"type": "integer", "description": "For volume: 0–100."}},
        required=["action"]),
    _fn("music_players",
        "The home's music players (speakers, TVs, casts) in Music Assistant, with what each is playing and its volume.",
        {}),
    _fn("music_search",
        "Search the connected music services and library in Music Assistant; returns items with the uri music_play takes. "
        "Use it when the user wants to choose; to just play something, call music_play with a query.",
        {"query": {"type": "string"},
         "type": {"type": "string", "enum": ["track", "album", "artist", "playlist", "radio", "podcast", "audiobook"]},
         "limit": {"type": "integer", "description": "Results per kind, 1–15 (default 5)."}},
        required=["query"]),
]

def claude_code(args: dict, user=None) -> dict:
    from . import claudecode
    try:
        return claudecode.ask(_name(user), args.get("prompt"), str(args.get("model") or ""))
    except RuntimeError as e:
        raise ToolError(str(e))


DEFINITIONS.append(_fn(
    "claude_code",
    "Ask Claude (Anthropic's model, through the user's own Claude Code sign-in and Claude plan) one question and get "
    "its answer. Use it when the user asks for Claude, or for a second opinion or a harder problem than you can settle "
    "yourself. Claude sees nothing of this conversation and has no tools here: put everything it needs (the question, "
    "the text or code, what kind of answer is wanted) in the prompt. It uses the user's plan allowance and can take a "
    "minute or more, so do not call it for things you can answer.",
    {"prompt": {"type": "string", "description": "The whole request, self-contained."},
     "model": {"type": "string", "description": "Optional: opus, sonnet, haiku or fable. Omit for the account's default."}},
    required=["prompt"]))

RUN = {"claude_code": claude_code,
       "directions": directions, "find_places": find_places, "notes_search": notes_search,
       "notes_read": notes_read, "notes_list": notes_list, "notes_write": notes_write,
       "remember": remember, "recall": recall, "forget": forget,
       "paperless_search": paperless_search, "paperless_read": paperless_read,
       "music_play": music_play, "music_control": music_control, "music_players": music_players,
       "music_search": music_search}
PER_USER = set(RUN) - {"music_play", "music_control", "music_players", "music_search"}
NEEDS = {
    "claude_code": "Claude Code installed on this machine, and your own sign-in to it (account menu → Account, under Claude Code)",
    **{n: "a Music Assistant server: its address and a token under Settings → Tool Integrations"
       for n in ("music_play", "music_control", "music_players", "music_search")},
    "paperless_search": "a Paperless-ngx address under Settings → Tool Integrations, and a token (there, or your own under Lumen Settings → Connections)",
    "paperless_read": "a Paperless-ngx address under Settings → Tool Integrations, and a token (there, or your own under Lumen Settings → Connections)",
}


def offered(name: str, user) -> bool:
    if name == "claude_code":
        from . import claudecode
        return bool(_name(user)) and claudecode.status(_name(user))["signed_in"]
    if name.startswith("music_"):
        return bool(ma_base() and _ma_token())
    if name.startswith("paperless_"):
        return bool(paperless_base() and paperless_token(user))
    return True
