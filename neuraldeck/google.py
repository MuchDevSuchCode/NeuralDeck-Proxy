"""Each account's own Google: Calendar, Drive, Docs, Sheets and Contacts.

The deck is a Google OAuth client the owner creates once (a Google Cloud
project, a "Web application" OAuth client whose redirect URI is the deck's
public https address + /api/google/callback), entered under Settings →
Tool Integrations. Each account then signs in to its own Google from the
Account dialog or Lumen Settings → Google; the refresh token lives in
``google_accounts.json`` in the data directory (mode 0600), and only the
account that connected it can use it, as with the mailbox (mail.py).

Reading is free; anything that creates, changes or deletes is a separate
tool that asks first (tools.CONFIRM).
"""

import base64
import hashlib
import html
import json
import re
import secrets
import threading
import time
import urllib.parse

import httpx

from . import config, users

FILE = config.DATA_DIR / "google_accounts.json"
_lock = threading.Lock()
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
CAL = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3"
SCOPES = [
    "openid", "email",
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/contacts.readonly",
    "https://www.googleapis.com/auth/contacts.other.readonly",
]
TIMEOUT = httpx.Timeout(30.0, connect=10.0)


class GoogleError(ValueError):
    pass


# ── the deck's OAuth client ────────────────────────────────────────────────

def client():
    """(client id, secret, redirect uri), or None when not set up."""
    cid = (getattr(config, "GOOGLE_CLIENT_ID", "") or "").strip()
    sec = (getattr(config, "GOOGLE_CLIENT_SECRET", "") or "").strip()
    red = (getattr(config, "GOOGLE_REDIRECT_URI", "") or "").strip()
    return (cid, sec, red) if cid and sec and red else None


# ── per-account storage ────────────────────────────────────────────────────

def get(name: str):
    with _lock:
        return next((dict(r) for r in users._read(FILE) if r.get("name") == name), None)


def public(row) -> dict:
    c = client()
    out = {"configured": bool(c), "redirect_uri": c[2] if c else None, "client_id": c[0] if c else None}
    if not row:
        return {**out, "set": False}
    return {**out, "set": True, "email": row.get("email"), "saved": row.get("saved"),
            "scopes": sorted(s.rsplit("/", 1)[-1] for s in (row.get("scope") or "").split() if "/" in s)}


def save(name: str, row) -> None:
    with _lock:
        rows = users._read(FILE)
        keep = [r for r in rows if r.get("name") != name]
        if row:
            keep.append({**row, "name": name, "saved": row.get("saved") or int(time.time())})
        elif len(keep) == len(rows):
            return
        users._write(FILE, keep)


def disconnect(name: str) -> None:
    """Forget the account's Google, and tell Google to drop the grant."""
    row = get(name)
    if row and row.get("refresh_token"):
        try:
            httpx.post(REVOKE, data={"token": row["refresh_token"]}, timeout=10)
        except httpx.HTTPError:
            pass
    save(name, None)


# ── signing in ─────────────────────────────────────────────────────────────

_pending: dict = {}   # state -> {"name", "back", "verifier", "t"}


def auth_url(name: str, back: str) -> str:
    c = client()
    if not c:
        raise GoogleError("Google is not set up on this deck (Settings → Tool Integrations)")
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["t"] > 900]:
        _pending.pop(k, None)
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    _pending[state] = {"name": name, "back": back, "verifier": verifier, "t": now}
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = {"client_id": c[0], "redirect_uri": c[2], "response_type": "code", "scope": " ".join(SCOPES),
         "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
         "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return AUTH + "?" + urllib.parse.urlencode(q)


def finish(state: str, code: str) -> tuple:
    """Trade the code Google sent back for tokens and save them: (account
    name, where to send the browser back to)."""
    p = _pending.pop(state or "", None)
    if not p or time.time() - p["t"] > 900:
        raise GoogleError("that sign-in link has expired; start again from the deck")
    cid, sec, red = client() or (None, None, None)
    if not cid:
        raise GoogleError("Google is not set up on this deck")
    r = httpx.post(TOKEN, timeout=TIMEOUT, data={
        "code": code, "client_id": cid, "client_secret": sec, "redirect_uri": red,
        "grant_type": "authorization_code", "code_verifier": p["verifier"]})
    if r.status_code != 200:
        raise GoogleError(f"Google refused the sign-in: {r.text[:300]}")
    t = r.json()
    if not t.get("refresh_token"):
        raise GoogleError("Google sent no refresh token; remove the deck under myaccount.google.com → "
                          "Security → Third-party access and connect again")
    email = _claims(t.get("id_token")).get("email")
    save(p["name"], {"email": email, "refresh_token": t["refresh_token"], "access_token": t.get("access_token"),
                     "expires": int(time.time()) + int(t.get("expires_in") or 3000) - 60,
                     "scope": t.get("scope", ""), "saved": int(time.time())})
    return p["name"], p["back"]


def _claims(id_token) -> dict:
    """The id token's claims. It came straight from Google's token endpoint
    over TLS, so its signature needs no checking here."""
    try:
        part = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}


def _access(name: str, row: dict) -> str:
    if row.get("access_token") and int(row.get("expires") or 0) > time.time():
        return row["access_token"]
    c = client()
    if not c:
        raise GoogleError("Google is not set up on this deck (Settings → Tool Integrations)")
    r = httpx.post(TOKEN, timeout=TIMEOUT, data={"client_id": c[0], "client_secret": c[1],
                                                 "refresh_token": row["refresh_token"], "grant_type": "refresh_token"})
    if r.status_code in (400, 401):
        raise GoogleError("Google no longer accepts this account's sign-in (it was revoked or expired); "
                          "connect Google again under Lumen Settings → Google")
    if r.status_code != 200:
        raise GoogleError(f"Google's token service answered {r.status_code}")
    t = r.json()
    row.update(access_token=t["access_token"], expires=int(time.time()) + int(t.get("expires_in") or 3000) - 60)
    save(name, row)
    return row["access_token"]


class Session:
    """The account's Google, ready for API calls."""

    def __init__(self, name: str):
        self.name = name
        self.row = get(name)
        if not self.row:
            raise GoogleError("no Google account is connected (Lumen Settings → Google)")
        self.c = httpx.Client(timeout=TIMEOUT)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.c.close()

    def call(self, method: str, url: str, raw: bool = False, **kw):
        kw.setdefault("headers", {})["Authorization"] = "Bearer " + _access(self.name, self.row)
        r = self.c.request(method, url, **kw)
        if r.status_code == 401:
            self.row["expires"] = 0
            kw["headers"]["Authorization"] = "Bearer " + _access(self.name, self.row)
            r = self.c.request(method, url, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json().get("error", {}).get("message") or r.text
            except ValueError:
                msg = r.text
            if r.status_code == 403 and "insufficient" in msg.lower():
                msg += " (connect Google again to grant the missing access)"
            if r.status_code == 403 and "has not been used in project" in msg:
                msg = ("this Google API is not enabled in the deck's Google Cloud project: " +
                       (re.search(r"https://console\S+", msg) or [""])[0])
            raise GoogleError(f"Google answered {r.status_code}: {msg[:300]}")
        if raw:
            return r
        return r.json() if r.content else {}


# ── calendar ────────────────────────────────────────────────────────────────

def _cal_id(s: Session, want: str):
    """A calendar id from a name or id; the primary one by default."""
    want = (want or "").strip()
    if not want or want.lower() == "primary":
        return "primary"
    cals = s.call("GET", CAL + "/users/me/calendarList").get("items") or []
    for c in cals:
        if want in (c.get("id"), c.get("summary"), c.get("summaryOverride")):
            return c["id"]
    for c in cals:
        if want.lower() in (c.get("summaryOverride") or c.get("summary") or "").lower():
            return c["id"]
    raise GoogleError(f"no calendar called {want}; the calendars are: " +
                      ", ".join(c.get("summaryOverride") or c.get("summary") or c["id"] for c in cals))


def _tz(s: Session) -> str:
    try:
        return s.call("GET", CAL + "/users/me/settings/timezone").get("value") or "UTC"
    except GoogleError:
        return "UTC"


def _event(e: dict, cal: str) -> dict:
    st, en = e.get("start") or {}, e.get("end") or {}
    out = {"id": e.get("id"), "calendar": cal, "title": e.get("summary") or "(no title)",
           "start": st.get("dateTime") or st.get("date"), "end": en.get("dateTime") or en.get("date"),
           "all_day": "date" in st}
    if out["all_day"] and en.get("date"):
        # Google's end date is the day after; say the last day the event covers
        import datetime as dt
        try:
            last = dt.date.fromisoformat(en["date"]) - dt.timedelta(days=1)
            out.pop("end")
            out["last_day"] = last.isoformat()
            out["days"] = (last - dt.date.fromisoformat(st["date"])).days + 1
        except ValueError:
            pass
    for k in ("location", "status", "htmlLink", "hangoutLink"):
        if e.get(k):
            out[k] = e[k]
    if e.get("description"):
        out["description"] = re.sub(r"<[^>]+>", " ", html.unescape(e["description"]))[:400]
    at = [a.get("email") for a in e.get("attendees") or [] if not a.get("self")]
    if at:
        out["attendees"] = at[:15]
    me = next((a.get("responseStatus") for a in e.get("attendees") or [] if a.get("self")), None)
    if me:
        out["my_response"] = me
    if (e.get("extendedProperties") or {}).get("private", {}).get("neuraldeck_flight"):
        out["flight"] = e["extendedProperties"]["private"]["neuraldeck_flight"]
    return out


def _day_bounds(day: str, tz: str, days: int = 1) -> tuple:
    import datetime as dt
    from zoneinfo import ZoneInfo
    z = ZoneInfo(tz)
    d = dt.date.fromisoformat(day)
    a = dt.datetime.combine(d, dt.time(), z)
    return a.isoformat(), (a + dt.timedelta(days=days)).isoformat()


def events(name: str, args: dict) -> dict:
    """Events between two times (or on a day, or the next few days), from
    every calendar the user shows, or one; optionally matching text."""
    import datetime as dt
    with Session(name) as s:
        tz = _tz(s)
        days = max(1, min(366, int(args.get("days") or 1)))
        if args.get("start"):
            lo = _when(args["start"], tz)
            hi = _when(args["end"], tz) if args.get("end") else None
            if not hi:
                hi = (dt.datetime.fromisoformat(lo) + dt.timedelta(days=days)).isoformat()
        else:
            from zoneinfo import ZoneInfo
            day = (args.get("date") or dt.datetime.now(ZoneInfo(tz)).date().isoformat()).strip()
            try:
                lo, hi = _day_bounds(day, tz, days)
            except ValueError:
                raise GoogleError("date is YYYY-MM-DD")
        if args.get("calendar"):
            cals = [(_cal_id(s, args["calendar"]), args["calendar"])]
        else:
            items = s.call("GET", CAL + "/users/me/calendarList").get("items") or []
            cals = [(c["id"], c.get("summaryOverride") or c.get("summary") or c["id"])
                    for c in items if c.get("selected") or c.get("primary")][:12] or [("primary", "primary")]
        out = []
        for cid, label in cals:
            q = {"timeMin": lo, "timeMax": hi, "singleEvents": "true", "orderBy": "startTime",
                 "maxResults": 100, "timeZone": tz}
            if args.get("query"):
                q["q"] = args["query"]
            try:
                got = s.call("GET", f"{CAL}/calendars/{urllib.parse.quote(cid)}/events", params=q)
            except GoogleError:
                continue
            out += [_event(e, label) for e in got.get("items") or [] if e.get("status") != "cancelled"]
        out.sort(key=lambda e: e["start"] or "")
        limit = max(1, min(100, int(args.get("limit") or 50)))
        return {"time_zone": tz, "from": lo, "to": hi, "count": len(out), "events": out[:limit],
                "calendars": [c[1] for c in cals]}


def _when(v: str, tz: str) -> str:
    """An RFC 3339 time from what the model wrote: 2026-11-09T14:00, with or
    without seconds or an offset; a bare time is read in the calendar's zone."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    v = (v or "").strip().replace(" ", "T")
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise GoogleError(f"times are YYYY-MM-DDTHH:MM (got {v!r})")
    if t.tzinfo is None:
        t = t.replace(tzinfo=ZoneInfo(tz))
    return t.isoformat()


def _event_body(args: dict, tz: str, old=None) -> dict:
    import datetime as dt
    b = {}
    if args.get("title"):
        b["summary"] = args["title"]
    for k in ("location", "description"):
        if args.get(k) is not None:
            b[k] = args[k]
    if args.get("start"):
        if args.get("all_day") or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(args["start"]).strip()):
            d0 = dt.date.fromisoformat(str(args["start"]).strip()[:10])
            d1 = dt.date.fromisoformat(str(args["end"]).strip()[:10]) + dt.timedelta(days=1) \
                if args.get("end") else d0 + dt.timedelta(days=1)
            b["start"], b["end"] = {"date": d0.isoformat()}, {"date": d1.isoformat()}
        else:
            st = _when(args["start"], tz)
            en = _when(args["end"], tz) if args.get("end") else \
                (dt.datetime.fromisoformat(st) + dt.timedelta(minutes=int(args.get("minutes") or 60))).isoformat()
            if en <= st:
                raise GoogleError("the end must be after the start")
            b["start"], b["end"] = {"dateTime": st, "timeZone": tz}, {"dateTime": en, "timeZone": tz}
    if args.get("attendees"):
        a = args["attendees"]
        a = a if isinstance(a, list) else re.split(r"[,;\s]+", str(a))
        b["attendees"] = [{"email": x.strip()} for x in a if "@" in str(x)]
    if args.get("reminder_minutes") is not None:
        b["reminders"] = {"useDefault": False,
                          "overrides": [{"method": "popup", "minutes": int(args["reminder_minutes"])}]}
    return b


def create_event(name: str, args: dict, private=None) -> dict:
    if not (args.get("title") and args.get("start")):
        raise GoogleError("title and start are required")
    with Session(name) as s:
        tz = _tz(s)
        cid = _cal_id(s, args.get("calendar"))
        body = _event_body(args, tz)
        if private:
            body["extendedProperties"] = {"private": private}
        notify = "all" if body.get("attendees") else "none"
        e = s.call("POST", f"{CAL}/calendars/{urllib.parse.quote(cid)}/events",
                   params={"sendUpdates": notify}, json=body)
        return {"created": _event(e, args.get("calendar") or "primary")}


def update_event(name: str, args: dict) -> dict:
    eid = (args.get("id") or "").strip()
    if not eid:
        raise GoogleError("id is required (from calendar_events)")
    with Session(name) as s:
        tz = _tz(s)
        cid = _cal_id(s, args.get("calendar"))
        body = _event_body(args, tz)
        if not body:
            raise GoogleError("nothing to change")
        e = s.call("PATCH", f"{CAL}/calendars/{urllib.parse.quote(cid)}/events/{urllib.parse.quote(eid)}",
                   params={"sendUpdates": "all" if body.get("attendees") else "none"}, json=body)
        return {"updated": _event(e, args.get("calendar") or "primary")}


def delete_event(name: str, args: dict) -> dict:
    eid = (args.get("id") or "").strip()
    if not eid:
        raise GoogleError("id is required (from calendar_events)")
    with Session(name) as s:
        cid = _cal_id(s, args.get("calendar"))
        s.call("DELETE", f"{CAL}/calendars/{urllib.parse.quote(cid)}/events/{urllib.parse.quote(eid)}", raw=True)
        return {"deleted": eid}


def flight_events(name: str, lo: str, hi: str) -> dict:
    """Flight keys (AA3715-2026-11-09) already on the primary calendar, as
    put there by add_trips_to_calendar or written by hand with the number
    in the title: key -> event id."""
    with Session(name) as s:
        tz = _tz(s)
        a, _ = _day_bounds(lo, tz)
        _, b = _day_bounds(hi, tz)
        got = s.call("GET", CAL + "/calendars/primary/events",
                     params={"timeMin": a, "timeMax": b, "singleEvents": "true", "maxResults": 250})
        out = {}
        for e in got.get("items") or []:
            if e.get("status") == "cancelled":
                continue
            key = ((e.get("extendedProperties") or {}).get("private") or {}).get("neuraldeck_flight")
            day = ((e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date") or "")[:10]
            if not key:
                m = re.search(r"\b([A-Z0-9]{2})\s?(\d{1,4})\b", e.get("summary") or "")
                key = f"{m.group(1)}{m.group(2)}-{day}" if m else None
            if key:
                out[key] = e.get("id")
        return out


# ── drive, docs and sheets ──────────────────────────────────────────────────

_KINDS = {"doc": "application/vnd.google-apps.document", "sheet": "application/vnd.google-apps.spreadsheet",
          "slides": "application/vnd.google-apps.presentation", "pdf": "application/pdf",
          "folder": "application/vnd.google-apps.folder",
          "word": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
          "excel": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


def _file_id(v: str) -> str:
    v = (v or "").strip()
    m = re.search(r"/d/([A-Za-z0-9_-]{10,})", v) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", v)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", v):
        return v
    raise GoogleError("give a file id or link from drive_search")


def drive_search(name: str, args: dict) -> dict:
    q = ["trashed = false"]
    text = (args.get("query") or "").strip().replace("\\", "\\\\").replace("'", "\\'")
    if text:
        q.append(f"(name contains '{text}' or fullText contains '{text}')")
    kind = (args.get("type") or "").strip().lower()
    if kind in _KINDS:
        q.append(f"mimeType = '{_KINDS[kind]}'")
    limit = max(1, min(50, int(args.get("limit") or 15)))
    with Session(name) as s:
        params = {"q": " and ".join(q), "pageSize": limit,
                  "fields": "files(id,name,mimeType,modifiedTime,webViewLink,owners(displayName),size)",
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if not text:   # fullText search has its own relevance order, and refuses orderBy
            params["orderBy"] = "modifiedTime desc"
        got = s.call("GET", DRIVE + "/files", params=params)
    files = [{"id": f["id"], "name": f["name"], "type": next((k for k, v in _KINDS.items() if v == f["mimeType"]),
                                                             f["mimeType"]),
              "modified": f.get("modifiedTime"), "link": f.get("webViewLink"),
              "owner": ((f.get("owners") or [{}])[0]).get("displayName")} for f in got.get("files") or []]
    return {"count": len(files), "files": files}


def drive_read(name: str, args: dict) -> dict:
    fid = _file_id(args.get("id") or args.get("url") or "")
    limit = max(500, min(60000, int(args.get("max_chars") or 15000)))
    with Session(name) as s:
        f = s.call("GET", f"{DRIVE}/files/{fid}", params={"fields": "id,name,mimeType,modifiedTime,webViewLink",
                                                           "supportsAllDrives": "true"})
        mt = f["mimeType"]
        if mt == _KINDS["sheet"]:
            meta = s.call("GET", f"https://sheets.googleapis.com/v4/spreadsheets/{fid}",
                          params={"fields": "sheets.properties(title,gridProperties)"})
            parts = []
            for sh in (meta.get("sheets") or [])[:10]:
                t = sh["properties"]["title"]
                vals = s.call("GET", f"https://sheets.googleapis.com/v4/spreadsheets/{fid}/values/"
                                     + urllib.parse.quote("'" + t.replace("'", "''") + "'")).get("values") or []
                parts.append(f"## {t}\n" + "\n".join("\t".join(map(str, r)) for r in vals[:500]))
            text = "\n\n".join(parts)
        elif mt.startswith("application/vnd.google-apps."):
            exp = "text/plain" if mt in (_KINDS["doc"], _KINDS["slides"]) else None
            if not exp:
                raise GoogleError(f"{f['name']} is a {mt.rsplit('.', 1)[-1]}, which has no text to read")
            text = s.call("GET", f"{DRIVE}/files/{fid}/export", params={"mimeType": exp}, raw=True).text
        elif mt.startswith("text/") or mt in ("application/json", "application/xml"):
            text = s.call("GET", f"{DRIVE}/files/{fid}", params={"alt": "media"}, raw=True).text
        elif mt == "application/pdf":
            import subprocess
            import tempfile
            data = s.call("GET", f"{DRIVE}/files/{fid}", params={"alt": "media"}, raw=True).content
            with tempfile.NamedTemporaryFile(suffix=".pdf") as tmp:
                tmp.write(data)
                tmp.flush()
                try:
                    text = subprocess.run(["pdftotext", "-layout", "-q", tmp.name, "-"], capture_output=True,
                                          text=True, timeout=120).stdout
                except OSError:
                    raise GoogleError("reading PDFs needs pdftotext (poppler-utils) on the deck")
        elif mt.endswith("wordprocessingml.document") or mt.endswith("spreadsheetml.sheet"):
            import io
            data = s.call("GET", f"{DRIVE}/files/{fid}", params={"alt": "media"}, raw=True).content
            try:
                if mt.endswith("document"):
                    import docx
                    d = docx.Document(io.BytesIO(data))
                    text = "\n".join(p.text for p in d.paragraphs)
                    for t in d.tables:
                        text += "\n\n" + "\n".join("\t".join(c.text for c in r.cells) for r in t.rows)
                else:
                    import openpyxl
                    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
                    text = "\n\n".join(f"## {ws.title}\n" + "\n".join(
                        "\t".join("" if v is None else str(v) for v in r) for r in list(ws.iter_rows(values_only=True))[:500])
                        for ws in wb.worksheets[:10])
            except ImportError as e:
                raise GoogleError(f"reading {f['name']} needs the {e.name} package on the deck")
            except Exception as e:
                raise GoogleError(f"could not read {f['name']}: {e}")
        else:
            raise GoogleError(f"{f['name']} is {mt}, which drive_read cannot turn into text")
    cut = len(text) > limit
    return {"id": fid, "name": f["name"], "modified": f.get("modifiedTime"), "link": f.get("webViewLink"),
            "truncated": cut, "text": text[:limit] + ("\n…[cut]" if cut else "")}


def doc_create(name: str, args: dict) -> dict:
    """A new Google Doc from markdown (headings, lists, bold, tables)."""
    title = (args.get("title") or "").strip() or "Untitled"
    content = args.get("content") or ""
    try:
        import markdown
        body = markdown.markdown(content, extensions=["tables", "sane_lists"])
    except ImportError:
        body = "<pre>" + html.escape(content) + "</pre>"
    page = f"<html><head><meta charset='utf-8'><title>{html.escape(title)}</title></head><body>{body}</body></html>"
    boundary = "nd" + secrets.token_hex(12)
    meta = {"name": title, "mimeType": _KINDS["doc"]}
    payload = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
               f"--{boundary}\r\nContent-Type: text/html; charset=UTF-8\r\n\r\n{page}\r\n--{boundary}--").encode()
    with Session(name) as s:
        f = s.call("POST", "https://www.googleapis.com/upload/drive/v3/files",
                   params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
                   headers={"Content-Type": f"multipart/related; boundary={boundary}"}, content=payload)
    return {"created": f.get("name"), "id": f.get("id"), "link": f.get("webViewLink"),
            "markdown": f"[{f.get('name')}]({f.get('webViewLink')})"}


def doc_append(name: str, args: dict) -> dict:
    fid = _file_id(args.get("id") or args.get("url") or "")
    text = args.get("text") or ""
    if not text.strip():
        raise GoogleError("text is required")
    with Session(name) as s:
        s.call("POST", f"https://docs.googleapis.com/v1/documents/{fid}:batchUpdate", json={"requests": [
            {"insertText": {"endOfSegmentLocation": {}, "text": "\n" + text.rstrip("\n") + "\n"}}]})
    return {"appended_to": fid, "characters": len(text),
            "link": f"https://docs.google.com/document/d/{fid}/edit"}


def sheet_append(name: str, args: dict) -> dict:
    fid = _file_id(args.get("id") or args.get("url") or "")
    rows = args.get("rows")
    if isinstance(rows, str):
        try:
            rows = json.loads(rows)
        except ValueError:
            rows = [[c.strip() for c in ln.split(",")] for ln in rows.splitlines() if ln.strip()]
    if rows and not isinstance(rows[0], list):
        rows = [rows]
    if not rows:
        raise GoogleError("rows is a list of rows, each a list of cell values")
    sheet = (args.get("sheet") or "").strip()
    rng = ("'" + sheet.replace("'", "''") + "'!A1") if sheet else "A1"
    with Session(name) as s:
        got = s.call("POST", f"https://sheets.googleapis.com/v4/spreadsheets/{fid}/values/"
                             f"{urllib.parse.quote(rng)}:append",
                     params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                     json={"values": rows})
    return {"appended_rows": len(rows), "range": (got.get("updates") or {}).get("updatedRange"),
            "link": f"https://docs.google.com/spreadsheets/d/{fid}/edit"}


# ── contacts ────────────────────────────────────────────────────────────────

def _person(p: dict, source: str) -> dict:
    out = {"name": ((p.get("names") or [{}])[0]).get("displayName"),
           "emails": [e.get("value") for e in p.get("emailAddresses") or []],
           "phones": [ph.get("value") for ph in p.get("phoneNumbers") or []], "source": source}
    org = (p.get("organizations") or [{}])[0]
    if org.get("name") or org.get("title"):
        out["organization"] = " · ".join(x for x in (org.get("title"), org.get("name")) if x)
    b = (p.get("birthdays") or [{}])[0].get("date")
    if b:
        out["birthday"] = "-".join(f"{b[k]:02d}" for k in ("year", "month", "day") if b.get(k))
    addr = (p.get("addresses") or [{}])[0].get("formattedValue")
    if addr:
        out["address"] = addr.replace("\n", ", ")
    return {k: v for k, v in out.items() if v}


def contacts_search(name: str, args: dict) -> dict:
    q = (args.get("query") or "").strip()
    if not q:
        raise GoogleError("query is required: a name, email or phone")
    limit = max(1, min(30, int(args.get("limit") or 10)))
    fields = "names,emailAddresses,phoneNumbers,organizations,birthdays,addresses"
    base = "https://people.googleapis.com/v1"
    with Session(name) as s:
        # Google asks for an empty "warm-up" search before results are fresh
        s.call("GET", base + "/people:searchContacts", params={"query": "", "readMask": "names"})
        got = s.call("GET", base + "/people:searchContacts", params={"query": q, "readMask": fields,
                                                                     "pageSize": limit})
        out = [_person(r["person"], "contacts") for r in got.get("results") or []]
        if len(out) < limit:
            try:
                s.call("GET", base + "/otherContacts:search", params={"query": "", "readMask": "names"})
                other = s.call("GET", base + "/otherContacts:search",
                               params={"query": q, "readMask": "names,emailAddresses,phoneNumbers",
                                       "pageSize": limit - len(out)})
                seen = {e for p in out for e in p.get("emails", [])}
                out += [p for p in (_person(r["person"], "people you have emailed")
                                    for r in other.get("results") or []) if not seen & set(p.get("emails", []))]
            except GoogleError:
                pass
    res = {"count": len(out), "contacts": out}
    if not out:
        res["note"] = f"no contact matches {q!r}; it may be spelled differently, or not saved"
    elif not any(p.get("emails") for p in out):
        res["note"] = ("found, but no email address is saved for " + ("this contact" if len(out) == 1 else "these contacts")
                       + "; tell the user that (with the phone number if there is one) rather than searching on")
    return res


# ── receipts filed to Drive ─────────────────────────────────────────────────

def _folder(s: Session, title: str) -> str:
    """The Drive folder receipts go in, made on first use. The deck can only
    see folders it made itself (drive.file), so it marks its own."""
    title = (title or "Receipts").strip()
    esc = title.replace("\\", "\\\\").replace("'", "\\'")
    got = s.call("GET", DRIVE + "/files", params={
        "q": f"name = '{esc}' and mimeType = '{_KINDS['folder']}' and trashed = false and "
             "appProperties has { key='neuraldeck' and value='receipts' }", "fields": "files(id)"})
    if got.get("files"):
        return got["files"][0]["id"]
    f = s.call("POST", DRIVE + "/files", params={"fields": "id"}, json={
        "name": title, "mimeType": _KINDS["folder"], "appProperties": {"neuraldeck": "receipts"}})
    return f["id"]


def _upload(s: Session, meta: dict, mime: str, data: bytes) -> dict:
    boundary = "nd" + secrets.token_hex(12)
    payload = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
               f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--".encode()
    return s.call("POST", "https://www.googleapis.com/upload/drive/v3/files",
                  params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
                  headers={"Content-Type": f"multipart/related; boundary={boundary}"}, content=payload)


def save_receipt(name: str, r: dict, folder: str = "") -> dict:
    """File one receipt email (from mail.receipt_parts) in the Receipts
    folder: the message as a Google Doc, and its PDF or image attachments
    as they are. A receipt already filed is not filed twice."""
    key = hashlib.sha1(r["message_id"].encode()).hexdigest()[:24]
    day = (r.get("date") or "")[:10]
    label = re.sub(r"[\\/:*?\"<>|]+", " ", f"{day} {r['merchant']}" + (f" {r['total']}" if r.get("total") else "")).strip()
    with Session(name) as s:
        dup = s.call("GET", DRIVE + "/files", params={
            "q": f"trashed = false and appProperties has {{ key='neuraldeck_receipt' and value='{key}' }}",
            "fields": "files(id,name,webViewLink)"}).get("files") or []
        if dup:
            return {"already_saved": True, "files": [{"name": f["name"], "link": f.get("webViewLink")} for f in dup]}
        fid = _folder(s, folder)
        props = {"neuraldeck_receipt": key}
        saved = []
        page = r.get("html") or ("<pre>" + html.escape(r.get("text") or "") + "</pre>")
        head = (f"<p><b>{html.escape(r.get('subject') or '')}</b><br>{html.escape(r['merchant'])} · "
                f"{html.escape(r.get('date') or '')}</p><hr>")
        page = f"<html><head><meta charset='utf-8'></head><body>{head}{page}</body></html>"
        f = _upload(s, {"name": label, "mimeType": _KINDS["doc"], "parents": [fid], "appProperties": props},
                    "text/html; charset=UTF-8", page.encode("utf-8"))
        saved.append({"name": f["name"], "link": f.get("webViewLink"), "kind": "email"})
        for a in r.get("files") or []:
            f = _upload(s, {"name": f"{label} - {a['name']}", "parents": [fid], "appProperties": props},
                        a["mime"], a["data"])
            saved.append({"name": f["name"], "link": f.get("webViewLink"), "kind": "attachment"})
        folder_link = f"https://drive.google.com/drive/folders/{fid}"
    return {"saved": saved, "folder": folder or "Receipts", "folder_link": folder_link}
