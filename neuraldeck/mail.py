"""Each account's own mailbox, read over IMAP for the chat's email tools.

An account connects its mailbox on the Account dialog: the address, an app
password, and the IMAP/SMTP servers (filled in for Gmail, Outlook, iCloud,
Yahoo and Fastmail). The settings live in ``mail_accounts.json`` in the
data directory (mode 0600), apart from the accounts file, and only the
account that saved them can use them: the tools run as the signed-in
account, so nobody else's chat can read the mailbox. Reading is read-only
(folders are opened with EXAMINE and bodies fetched with BODY.PEEK, so
nothing is marked read); sending goes through the same mailbox's SMTP and
is a separate tool that asks first.
"""

import email
import email.header
import email.utils
import html
import imaplib
import re
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage

from . import config, users

FILE = config.DATA_DIR / "mail_accounts.json"
_lock = threading.Lock()

# domain -> (imap host, imap port, smtp host, smtp port)
PRESETS = {
    "gmail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "googlemail.com": ("imap.gmail.com", 993, "smtp.gmail.com", 465),
    "outlook.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "hotmail.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "live.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "msn.com": ("outlook.office365.com", 993, "smtp.office365.com", 587),
    "icloud.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "me.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "mac.com": ("imap.mail.me.com", 993, "smtp.mail.me.com", 587),
    "yahoo.com": ("imap.mail.yahoo.com", 993, "smtp.mail.yahoo.com", 465),
    "fastmail.com": ("imap.fastmail.com", 993, "smtp.fastmail.com", 465),
}
ADDR_RE = re.compile(r"^[^@\s]+@([^@\s]+\.[^@\s]+)$")


class MailError(ValueError):
    pass


# ── settings ────────────────────────────────────────────────────────────────

def get(name: str):
    """The account's mailbox settings, or None."""
    with _lock:
        return next((dict(r) for r in users._read(FILE) if r.get("name") == name), None)


def public(row) -> dict:
    """What the account sees of its settings: everything but the password."""
    if not row:
        return {"set": False}
    return {"set": True, **{k: row.get(k) for k in
                            ("address", "imap_host", "imap_port", "smtp_host", "smtp_port", "saved")}}


def preset(address: str):
    m = ADDR_RE.match(address or "")
    return PRESETS.get(m.group(1).lower()) if m else None


def normalize(body: dict, old=None) -> dict:
    """Settings from the Account form, with the servers filled in from the
    address when the user left them blank, and the old password kept when
    none was typed."""
    address = (body.get("address") or "").strip()
    if not ADDR_RE.match(address):
        raise MailError("give the mailbox's email address")
    password = body.get("password") or (old or {}).get("password") or ""
    if not password:
        raise MailError("give the mailbox's app password")
    p = preset(address) or (None, 993, None, 587)
    imap_host = (body.get("imap_host") or "").strip() or p[0]
    smtp_host = (body.get("smtp_host") or "").strip() or p[2]
    if not imap_host:
        raise MailError("give the IMAP server (this address's provider is not one the deck knows)")
    try:
        imap_port = int(body.get("imap_port") or p[1])
        smtp_port = int(body.get("smtp_port") or p[3])
    except (TypeError, ValueError):
        raise MailError("ports are numbers")
    return {"address": address, "password": password, "imap_host": imap_host, "imap_port": imap_port,
            "smtp_host": smtp_host, "smtp_port": smtp_port}


def save(name: str, row) -> None:
    """Save (or with row None, forget) the account's mailbox."""
    with _lock:
        rows = users._read(FILE)
        keep = [r for r in rows if r.get("name") != name]
        if row:
            keep.append({**row, "name": name, "saved": int(time.time())})
        elif len(keep) == len(rows):
            return
        users._write(FILE, keep)


# ── IMAP ────────────────────────────────────────────────────────────────────

def _connect(row, tries: int = 2) -> imaplib.IMAP4:
    try:
        return _connect1(row)
    except MailError as e:
        # Gmail now and then lets a sign-in hang when several arrive at once
        if tries > 1 and "timed out" in str(e):
            time.sleep(2)
            return _connect(row, tries - 1)
        raise


def _connect1(row) -> imaplib.IMAP4:
    try:
        if int(row["imap_port"]) == 143:
            m = imaplib.IMAP4(row["imap_host"], 143, timeout=30)
            m.starttls(ssl.create_default_context())
        else:
            m = imaplib.IMAP4_SSL(row["imap_host"], int(row["imap_port"]),
                                  ssl_context=ssl.create_default_context(), timeout=30)
        m.login(row["address"], row["password"])
        return m
    except imaplib.IMAP4.error as e:
        raise MailError(f"the mail server refused the sign-in: {_s(e)}")
    except (OSError, ssl.SSLError) as e:
        raise MailError(f"could not reach {row['imap_host']}: {e}")


def _s(e) -> str:
    a = e.args[0] if getattr(e, "args", None) else e
    return a.decode(errors="replace") if isinstance(a, bytes) else str(a)


def check(row) -> int:
    """Sign in and count the inbox: proof the settings work."""
    m = _connect(row)
    try:
        typ, data = m.select("INBOX", readonly=True)
        return int(data[0]) if typ == "OK" and data and data[0] else 0
    finally:
        _logout(m)


def _logout(m) -> None:
    try:
        m.logout()
    except Exception:
        pass


def _gmail(m) -> bool:
    try:
        typ, caps = m.capability()
        return typ == "OK" and b"X-GM-EXT-1" in b" ".join(caps)
    except Exception:
        return False


def _all_mail(m):
    """Gmail's All Mail folder, whatever the account's language calls it."""
    typ, rows = m.list()
    for r in rows or []:
        line = r.decode(errors="replace") if isinstance(r, bytes) else str(r)
        if "\\All" in line:
            return _folder_name(line)
    return None


def _folder_name(line: str) -> str:
    m = re.search(r'\) "(?:[^"]*|NIL)" (.+)$', line) or re.search(r"\) \S+ (.+)$", line)
    name = m.group(1).strip() if m else line
    return name[1:-1] if name.startswith('"') and name.endswith('"') else name


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def folders(row) -> list:
    m = _connect(row)
    try:
        typ, rows = m.list()
        out = []
        for r in rows or []:
            line = r.decode(errors="replace") if isinstance(r, bytes) else str(r)
            if "\\Noselect" not in line:
                out.append(_folder_name(line))
        return out
    finally:
        _logout(m)


def _hdr(v) -> str:
    if not v:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(v))).strip()
    except Exception:
        return str(v).strip()


def _date(msg) -> str:
    try:
        d = email.utils.parsedate_to_datetime(msg.get("Date"))
        return d.isoformat(timespec="minutes")
    except Exception:
        return _hdr(msg.get("Date"))


def _html_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", h)
    h = re.sub(r"(?i)</t[dh]>", "\t", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t ​‌͏]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def _body(msg) -> tuple:
    """(plain text of the message, its attachments' names)."""
    plain, htm, files = [], [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.is_multipart():
            continue
        disp = (part.get("Content-Disposition") or "").lower()
        fn = part.get_filename()
        if fn or "attachment" in disp:
            files.append(_hdr(fn) or "(unnamed)")
            continue
        ctype = part.get_content_type()
        if ctype not in ("text/plain", "text/html"):
            continue
        try:
            raw = part.get_payload(decode=True) or b""
            text = raw.decode(part.get_content_charset() or "utf-8", errors="replace")
        except (LookupError, AssertionError):
            text = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
        (plain if ctype == "text/plain" else htm).append(text)
    # the HTML part is usually the fuller one (itineraries, receipts); plain when that is all there is
    text = _html_text("\n".join(htm)) if htm else "\n".join(plain)
    if plain and len("\n".join(plain).strip()) > len(text) * 0.6:
        text = "\n".join(plain)
    return re.sub(r"\n{3,}", "\n\n", text).strip(), files


def _q(v: str) -> str:
    """An IMAP quoted string; inner double quotes stay double quotes, which
    is what Gmail's search needs for a phrase."""
    v = re.sub(r"[\r\n]+", " ", str(v)).replace("\\", "")
    return '"' + v.replace('"', '\\"') + '"'


def _imap_date(v: str):
    v = v.replace("/", "-")[:10]
    try:
        return time.strftime("%d-%b-%Y", time.strptime(v, "%Y-%m-%d"))
    except ValueError:
        return None


def _term(tok: str) -> list:
    """One Gmail-style search word as IMAP criteria, for servers that are not Gmail."""
    key, _, val = tok.partition(":")
    key, val = key.lower(), val.strip('"')
    if val:
        if key in ("from", "to", "cc", "subject"):
            return [key.upper(), _q(val)]
        if key in ("after", "since", "before"):
            d = _imap_date(val)
            if d:
                return ["BEFORE" if key == "before" else "SINCE", d]
        if key in ("newer_than", "older_than"):
            m = re.fullmatch(r"(\d+)([dmy])", val.lower())
            if m:
                days = int(m.group(1)) * {"d": 1, "m": 30, "y": 365}[m.group(2)]
                d = time.strftime("%d-%b-%Y", time.localtime(time.time() - days * 86400))
                return ["SINCE" if key == "newer_than" else "BEFORE", d]
        if key == "is" and val.lower() in ("unread", "read", "starred"):
            return [{"unread": "UNSEEN", "read": "SEEN", "starred": "FLAGGED"}[val.lower()]]
        if key == "has" and val.lower() == "attachment":
            return []
    return ["TEXT", _q(tok.strip('"'))]


def _imap_query(q: str) -> list:
    """Gmail-style text ("flight OR itinerary from:united.com newer_than:30d")
    as IMAP SEARCH criteria: words are ANDed, OR joins its neighbours."""
    toks = re.findall(r'\S+:"[^"]*"|"[^"]+"|\S+', q)
    groups, i = [], 0
    while i < len(toks):
        if toks[i] == "OR":
            i += 1
            continue
        g = [toks[i]]
        while i + 2 < len(toks) and toks[i + 1] == "OR":
            g.append(toks[i + 2])
            i += 2
        groups.append(g)
        i += 1
    crit = []
    for g in groups:
        keys = [k for k in (_term(t) for t in g) if k]
        if not keys:
            continue
        expr = "(" + " ".join(keys[-1]) + ")"
        for k in reversed(keys[:-1]):
            expr = f"(OR ({' '.join(k)}) {expr})"
        crit.append(expr if len(keys) > 1 else " ".join(keys[0]))
    return crit


def _criteria(args: dict, gmail: bool) -> list:
    q = (args.get("query") or "").strip()
    if gmail and q:
        crit = ["X-GM-RAW", _q(q)]
    else:
        crit = _imap_query(q) if q else []
    if args.get("from"):
        crit += ["FROM", '"' + str(args["from"]).replace('"', "'") + '"']
    if args.get("subject"):
        crit += ["SUBJECT", '"' + str(args["subject"]).replace('"', "'") + '"']
    for key, word in (("since", "SINCE"), ("before", "BEFORE")):
        if args.get(key):
            try:
                t = time.strptime(str(args[key])[:10], "%Y-%m-%d")
            except ValueError:
                raise MailError(f"{key} is a date, YYYY-MM-DD")
            crit += [word, time.strftime("%d-%b-%Y", t)]
    if args.get("unread_only"):
        crit.append("UNSEEN")
    return crit or ["ALL"]


def search(row, args: dict) -> dict:
    limit = max(1, min(50, int(args.get("limit") or 15)))
    m = _connect(row)
    try:
        gmail = _gmail(m)
        folder = (args.get("folder") or "").strip() or (_all_mail(m) if gmail else None) or "INBOX"
        typ, _ = m.select(_quote(folder), readonly=True)
        if typ != "OK":
            raise MailError(f"no folder called {folder}")
        typ, data = m.uid("SEARCH", None, *_criteria(args, gmail))
        if typ != "OK":
            raise MailError("the mail server rejected the search")
        uids = (data[0] or b"").split()
        total = len(uids)
        uids = uids[-limit:][::-1]          # newest first
        out = []
        if uids:
            typ, rows = m.uid("FETCH", b",".join(uids),
                              "(UID FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS (DATE FROM TO SUBJECT MIME-VERSION "
                              "CONTENT-TYPE CONTENT-TRANSFER-ENCODING)] BODY.PEEK[TEXT]<0.8000>)")
            got = {}
            cur = None
            for item in rows or []:
                if not isinstance(item, tuple):
                    continue
                meta = item[0].decode(errors="replace")
                um = re.search(r"UID (\d+)", meta)
                if um:
                    cur = um.group(1)
                rec = got.setdefault(cur, {"flags": meta})
                if "HEADER" in meta:
                    rec["hdr"] = item[1]
                else:
                    rec["text"] = item[1]
            for u in uids:
                rec = got.get(u.decode())
                if not rec:
                    continue
                hdr = (rec.get("hdr") or b"").rstrip(b"\r\n") + b"\r\n\r\n"
                h = email.message_from_bytes(hdr + (rec.get("text") or b""))
                body, _ = _body(h)
                snip = re.sub(r"\s+", " ", body)
                if not h.get("Date"):
                    im = re.search(r'INTERNALDATE "([^"]+)"', rec.get("flags", ""))
                    if im:
                        h["Date"] = im.group(1)
                out.append({"id": u.decode(), "date": _date(h), "from": _hdr(h.get("From")),
                            "to": _hdr(h.get("To")), "subject": _hdr(h.get("Subject")),
                            "unread": "\\Seen" not in rec.get("flags", ""), "snippet": snip[:240]})
        return {"folder": folder, "matches": total, "shown": len(out), "messages": out,
                **({"note": "query uses Gmail search syntax"} if gmail else {})}
    finally:
        _logout(m)


def read(row, args: dict) -> dict:
    uid = str(args.get("id") or "").strip()
    if not uid.isdigit():
        raise MailError("id is a message id from email_search")
    limit = max(500, min(40000, int(args.get("max_chars") or 10000)))
    m = _connect(row)
    try:
        folder = (args.get("folder") or "").strip() or (_all_mail(m) if _gmail(m) else None) or "INBOX"
        typ, _ = m.select(_quote(folder), readonly=True)
        if typ != "OK":
            raise MailError(f"no folder called {folder}")
        typ, rows = m.uid("FETCH", uid, "(BODY.PEEK[])")
        raw = next((it[1] for it in rows or [] if isinstance(it, tuple)), None)
        if typ != "OK" or raw is None:
            raise MailError(f"no message {uid} in {folder}")
        msg = email.message_from_bytes(raw)
        body, files = _body(msg)
        cut = len(body) > limit
        return {"id": uid, "folder": folder, "date": _date(msg), "from": _hdr(msg.get("From")),
                "to": _hdr(msg.get("To")), "cc": _hdr(msg.get("Cc")), "subject": _hdr(msg.get("Subject")),
                "attachments": files, "truncated": cut,
                "body": body[:limit] + ("\n…[cut]" if cut else "")}
    finally:
        _logout(m)


# ── SMTP ────────────────────────────────────────────────────────────────────

def send(row, to: list, subject: str, body: str) -> None:
    if not row.get("smtp_host"):
        raise MailError("this mailbox has no SMTP server set")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = row["address"], ", ".join(to), subject
    msg["Date"] = email.utils.formatdate(localtime=True)
    msg["Message-ID"] = email.utils.make_msgid()
    msg.set_content(body)
    port = int(row.get("smtp_port") or 587)
    try:
        if port == 465:
            srv = smtplib.SMTP_SSL(row["smtp_host"], port, timeout=30, context=ssl.create_default_context())
        else:
            srv = smtplib.SMTP(row["smtp_host"], port, timeout=30)
            srv.ehlo()
            srv.starttls(context=ssl.create_default_context())
            srv.ehlo()
        with srv:
            srv.login(row["address"], row["password"])
            srv.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"sending failed: {e}")


# ── trips: flights found across the travel mail ─────────────────────────────

TRIP_QUERY = ('flight OR itinerary OR "check in" OR boarding OR reservation OR "confirmation code" '
              'OR "record locator" OR "e-ticket" OR eticket OR trip')
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun",
                                            "jul", "aug", "sep", "oct", "nov", "dec"))}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATE_RES = [   # (pattern, which groups are (month, day, year))
    (re.compile(_MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I), ("m", "d", "y")),
    (re.compile(r"(\d{1,2})\s*" + _MON + r"\s*(\d{4}|\d{2})?\b", re.I), ("d", "m", "y")),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), ("y", "mn", "d")),
    (re.compile(r"\b(\d{4})(\d{2})(\d{2})T\d{4}"), ("y", "mn", "d")),
    (re.compile(_MON + r"\s+(\d{1,2})\b(?!:)", re.I), ("m", "d")),
]
# the airline a "Flight 1234" belongs to, from who sent the mail
_SENDER_AIRLINE = {"aa.com": "AA", "united.com": "UA", "delta.com": "DL", "southwest.com": "WN",
                   "alaskaair.com": "AS", "jetblue.com": "B6", "spirit.com": "NK", "flyfrontier.com": "F9",
                   "allegiantair.com": "G4", "hawaiianairlines.com": "HA", "suncountry.com": "SY",
                   "aircanada.com": "AC", "westjet.com": "WS", "britishairways.com": "BA", "ba.com": "BA"}
_CONF_RE = re.compile(r"(?:confirmation(?:\s+(?:code|number|#))?|record\s+locator|booking\s+(?:reference|code)|"
                      r"\bPNR|reservation\s+code)\s*[:#]?\s*([A-Z0-9]{6})\b", re.I)


_TRAVEL_RE = re.compile(r"\b(flight|depart|arriv|terminal|gate|seat|boarding|check[- ]?in|itinerary|"
                        r"record locator|confirmation|airport|airlines?|layover|economy|first class|cabin)", re.I)


def _dates_in(text: str, year_hint: int) -> list:
    """(position, YYYY-MM-DD) for every date written in the text."""
    out = []
    for rx, order in _DATE_RES:
        for m in rx.finditer(text):
            g = dict(zip(order, m.groups()))
            try:
                mon = int(g["mn"]) if "mn" in g else _MONTHS[g["m"][:3].lower()]
                day = int(g["d"])
                y = g.get("y")
                year = int(y) + (2000 if y and len(y) == 2 else 0) if y else year_hint
                out.append((m.start(), f"{year:04d}-{mon:02d}-{day:02d}"))
            except (KeyError, ValueError, TypeError):
                continue
    return out


def _ics_text(raw: bytes) -> str:
    """A calendar attachment's events as plain lines."""
    t = raw.decode("utf-8", errors="replace").replace("\r\n ", "").replace("\n ", "")
    lines = []
    for ev in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", t, re.S):
        f = {}
        for ln in ev.splitlines():
            k, _, v = ln.partition(":")
            k = k.split(";")[0].upper()
            if k in ("SUMMARY", "DTSTART", "DTEND", "LOCATION", "DESCRIPTION"):
                f[k] = v.replace("\\n", " ").replace("\\,", ",")
        lines.append(" | ".join(f"{k} {f[k]}" for k in ("SUMMARY", "DTSTART", "DTEND", "LOCATION", "DESCRIPTION") if k in f))
    return "\n".join(lines)


def trips(row, args: dict, airlines: dict, status=None) -> dict:
    """Every flight mentioned in the travel mail of the last ``days`` days:
    the flight number, its date, confirmation codes, the itinerary text
    around it and which messages it came from, soonest first; flights in
    the next fortnight carry their live status when ``status`` is given."""
    # bookings are made weeks or months ahead, so "tomorrow" still searches a good stretch back
    days = max(30, min(365, int(args.get("days") or 90)))
    limit = 40
    m = _connect(row)
    try:
        gmail = _gmail(m)
        folder = (_all_mail(m) if gmail else None) or "INBOX"
        m.select(_quote(folder), readonly=True)
        q = f"({TRIP_QUERY}) newer_than:{days}d" if gmail else f"{TRIP_QUERY} newer_than:{days}d"
        typ, data = m.uid("SEARCH", None, *(["X-GM-RAW", _q(q)] if gmail else _imap_query(q)))
        uids = (data[0] or b"").split()[-limit:][::-1] if typ == "OK" else []
        msgs = []
        if uids:
            typ, rows = m.uid("FETCH", b",".join(uids), "(UID BODY.PEEK[])")
            for it in rows or []:
                if isinstance(it, tuple):
                    um = re.search(rb"UID (\d+)", it[0])
                    msgs.append((um.group(1).decode() if um else "?", email.message_from_bytes(it[1])))
    finally:
        _logout(m)
    codes = "|".join(sorted(airlines, key=len, reverse=True))
    ident_re = re.compile(r"\b(" + codes + r")\s?(\d{1,4})\b")
    flight_re = re.compile(r"\bFlight\s*(?:number|no\.?|#)?\s*:?\s*(\d{1,4})\b", re.I)
    found = {}
    for uid, msg in msgs:
        body, _ = _body(msg)
        ics = "\n".join(_ics_text(p.get_payload(decode=True) or b"") for p in msg.walk()
                        if (p.get_filename() or "").lower().endswith(".ics") or p.get_content_type() == "text/calendar")
        text = re.sub(r"[ \t\r]+", " ", body + ("\n" + ics if ics else ""))
        sent = email.utils.parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else None
        year = sent.year if sent else time.localtime().tm_year
        sender = (email.utils.parseaddr(msg.get("From") or "")[1] or "").lower()
        home = next((c for d, c in _SENDER_AIRLINE.items() if sender.endswith(d) or ("." + d) in sender), None)
        confs = sorted({c for c in _CONF_RE.findall(text) if c == c.upper() and any(ch.isalpha() for ch in c)})
        dates = _dates_in(text, year)
        hits = [(mm.start(), mm.group(1) + mm.group(2)) for mm in ident_re.finditer(text)]
        if home:
            hits += [(mm.start(), home + mm.group(1)) for mm in flight_re.finditer(text)]
        for pos, ident in hits:
            # "11:25 AM 1:07 PM" is not Aeromexico flight 1
            if re.search(r"\d:\d\d\s*$", text[max(0, pos - 8):pos]):
                continue
            # a flight number sits among travel words; a chip or a codec name does not
            near = text[max(0, pos - 250): pos + 250]
            if not _TRAVEL_RE.search(near):
                continue
            before = [d for p, d in dates if p <= pos and pos - p < 400]
            after = [d for p, d in dates if p > pos and p - pos < 200]
            date = before[-1] if before else (after[0] if after else None)
            ctx = re.sub(r"\s+", " ", text[max(0, pos - 220): pos + 160]).strip()
            key = (ident, date)
            f = found.setdefault(key, {"flight": ident, "date": date, "confirmation": confs[:3],
                                       "itinerary_text": ctx, "emails": []})
            ref = {"id": uid, "subject": _hdr(msg.get("Subject"))[:120], "from": sender}
            if ref not in f["emails"]:
                f["emails"].append(ref)
    # a flight seen with a date makes the same flight without one redundant
    dated = {k[0] for k in found if k[1]}
    flights = [v for k, v in found.items() if k[1] or k[0] not in dated]
    flights.sort(key=lambda f: (f["date"] or "9999", f["flight"]))
    today = time.strftime("%Y-%m-%d")
    soon = time.strftime("%Y-%m-%d", time.localtime(time.time() + 14 * 86400))
    if not args.get("include_past"):
        yday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        flights = [f for f in flights if not f["date"] or f["date"] >= yday]
    if status:
        for f in flights:
            if f["date"] and today <= f["date"] <= soon or f["date"] == time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400)):
                try:
                    f["live_status"] = status({"flight": f["flight"], "date": f["date"]})["flights"][0]
                except Exception as e:
                    msg = str(e)
                    if "departing" in msg:
                        msg = "FlightAware does not list this date yet (it shows a few days ahead); ask again closer to the day"
                    f["live_status"] = {"error": msg[:200]}
    return {"searched_emails": len(msgs), "days": days, "flights": flights,
            "note": "itinerary_text is the email's own words around the flight number; live_status is "
                    "FlightAware's current data for that flight and date, which wins on times and gates."}


# ── packages: shipments found across the order and shipping mail ────────────

PACKAGE_QUERY = ('shipped OR "has shipped" OR "out for delivery" OR delivered OR "delivery update" OR tracking '
                 'OR "tracking number" OR arriving OR "on its way" OR "on the way" OR shipment OR package')
_CARRIERS = [   # (carrier, pattern, needs a shipping word nearby)
    ("UPS", re.compile(r"\b(1Z[0-9A-Z]{16})\b"), False),
    ("Amazon", re.compile(r"\b(TBA\d{12})\b"), False),
    ("USPS", re.compile(r"\b(9[2-5]\d{20}(?:\d{4})?)\b"), False),
    ("USPS", re.compile(r"\b([A-Z]{2}\d{9}US)\b"), True),
    ("FedEx", re.compile(r"(?<![.\d,$])\b(\d{12}|\d{15}|\d{20})\b(?![.,]\d)"), True),
    ("DHL", re.compile(r"(?<![.\d,$])\b(\d{10})\b(?![.,]\d)"), True),
]
_TRACK_URL = {"UPS": "https://www.ups.com/track?tracknum={}",
              "USPS": "https://tools.usps.com/go/TrackConfirmAction?tLabels={}",
              "FedEx": "https://www.fedex.com/fedextrack/?trknbr={}",
              "DHL": "https://www.dhl.com/us-en/home/tracking.html?tracking-id={}",
              "Amazon": "https://track.amazon.com/tracking/{}"}
_STATUS = [   # first match wins, subject before body
    ("delivered", re.compile(r"\b(was delivered|has been delivered|delivered today|delivered:|^delivered\b|"
                             r"your package was left|delivered \d+ items?)", re.I | re.M)),
    ("out for delivery", re.compile(r"\b(is out for delivery|out for delivery today|^out for delivery)", re.I | re.M)),
    ("delayed", re.compile(r"\b(is delayed|package is delayed|delivery exception|running late|new delivery date)", re.I)),
    ("shipped", re.compile(r"\b(has shipped|was shipped|have shipped|^shipped\b|on (?:its|the) way|in transit|"
                           r"shipping confirmation|shipment confirmation|is shipping)", re.I | re.M)),
    ("ordered", re.compile(r"\b(order (?:confirmation|received|placed)|thanks for your order|we received your order)",
                           re.I)),
]
_ARRIVE_RE = re.compile(r"\b(?:now )?(?:arriving|arrives|expected(?: delivery)?(?: date)?|estimated delivery"
                        r"(?: date)?|delivery (?:date|by)|will arrive|get it|by)\s*:?\s*(?:on\s+|by\s+)?"
                        r"(today|tonight|tomorrow|overnight|(?:mon|tues|wednes|thurs|fri|satur|sun)day"
                        r"(?:,?\s+" + _MON + r"\s+\d{1,2})?|" + _MON + r"\s+\d{1,2}(?:\s*[-–]\s*\d{1,2})?)", re.I)
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _arrival(phrase: str, sent) -> str:
    """The date an "Arriving Sunday" / "arriving tomorrow" / "Nov 9" in a
    message sent at ``sent`` means, YYYY-MM-DD, or None."""
    import datetime as dt
    p = phrase.lower().strip()
    base = sent.date() if sent else dt.date.today()
    if p in ("today", "tonight"):
        return base.isoformat()
    if p in ("tomorrow", "overnight"):
        return (base + dt.timedelta(days=1)).isoformat()
    md = re.search(_MON + r"\s+(\d{1,2})", p, re.I)
    if md:
        try:
            d = dt.date(base.year, _MONTHS[md.group(1)[:3].lower()], int(md.group(2)))
        except (KeyError, ValueError):
            return None
        return (d.replace(year=d.year + 1) if d < base - dt.timedelta(days=60) else d).isoformat()
    for i, name in enumerate(_DAYS):
        if p.startswith(name):
            return (base + dt.timedelta(days=(i - base.weekday()) % 7)).isoformat()
    return None


def packages(row, args: dict) -> dict:
    """Every shipment in the order and shipping mail of the last ``days``
    days, newest news per package: status, expected delivery, carrier and
    tracking number with its tracking link, merchant and items."""
    import datetime as dt
    days = max(3, min(90, int(args.get("days") or 21)))
    m = _connect(row)
    try:
        gmail = _gmail(m)
        folder = (_all_mail(m) if gmail else None) or "INBOX"
        m.select(_quote(folder), readonly=True)
        q = f"({PACKAGE_QUERY}) newer_than:{days}d" if gmail else f"{PACKAGE_QUERY} newer_than:{days}d"
        typ, data = m.uid("SEARCH", None, *(["X-GM-RAW", _q(q)] if gmail else _imap_query(q)))
        uids = (data[0] or b"").split()[-60:] if typ == "OK" else []
        msgs = []
        if uids:
            typ, rows = m.uid("FETCH", b",".join(uids), "(UID BODY.PEEK[])")
            for it in rows or []:
                if isinstance(it, tuple):
                    um = re.search(rb"UID (\d+)", it[0])
                    msgs.append((um.group(1).decode() if um else "?", email.message_from_bytes(it[1])))
    finally:
        _logout(m)
    me = (row.get("address") or "").lower()
    found = {}
    order = []

    def when(msg):
        try:
            return email.utils.parsedate_to_datetime(msg.get("Date"))
        except (TypeError, ValueError):
            return None

    msgs.sort(key=lambda x: (when(x[1]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc)).timestamp()
              if when(x[1]) and when(x[1]).tzinfo else 0)
    for uid, msg in msgs:
        sender_name, sender = email.utils.parseaddr(msg.get("From") or "")
        if sender.lower() == me:           # the user's own replies carry no carrier news
            continue
        subject = re.sub(r"\s+", " ", _hdr(msg.get("Subject"))).strip()
        body, _ = _body(msg)
        text = re.sub(r"\s+", " ", body)
        # Amazon's progress bar names every stage in every message
        clean = re.sub(r"Ordered Shipped Out for delivery Delivered", " ", text)
        sent = when(msg)
        tracks = []
        for carrier, rx, needs_word in _CARRIERS:
            for mm in rx.finditer(text):
                num = mm.group(1)
                if any(num in t[1] or t[1] in num for t in tracks):
                    continue
                near = text[max(0, mm.start() - 120): mm.end() + 60].lower()
                if needs_word and not re.search(r"tracking (?:number|#|no)|" + carrier.lower(), near):
                    continue
                if len(set(num)) <= 2:     # 690000000000005 is a rounding error, not a parcel
                    continue
                if not needs_word and "track" not in near and carrier != "UPS" and \
                        not re.search(r"ship|deliver|carrier|usps|package", near):
                    continue
                tracks.append((carrier, num))
        status = None
        for st, rx in _STATUS:
            if rx.search(subject):
                status = st
                break
        in_subject = status is not None
        if not status:
            for st, rx in _STATUS:
                if rx.search(clean[:3000]):
                    status = st
                    break
        ship = re.search(r"shipmentId=([A-Za-z0-9]+)", text)
        ordno = re.search(r"\border\s*(?:#|number|no\.?)?\s*:?\s*([0-9]{3}-[0-9]{7}-[0-9]{7}|(?=[A-Z0-9-]*\d)[A-Z0-9-]{5,20})\b",
                          subject + " " + text, re.I)
        # a promotion that says "on its way" is not a parcel: a status in the body
        # counts only with an order number, a shipment or a tracking number beside it
        if not (tracks or ship or in_subject or
                (status and ordno and re.search(r"\b(package|parcel|shipment|carrier|tracking)\b", clean[:4000], re.I))):
            continue
        am = _ARRIVE_RE.search(subject + " " + clean[:3000])
        expected = _arrival(am.group(1), sent) if am else None
        if status == "delivered" and not expected:
            expected = sent.date().isoformat() if sent else None
        items = re.sub(r"^(re:\s*|fwd?:\s*)*(shipped|delivered|delivery update|out for delivery|arriving[^:]*)"
                       r"(\s+\d+\s+items?)?\s*:\s*", "", subject, flags=re.I).strip()
        if tracks:
            key = "t:" + tracks[0][1]
        elif ship:
            key = "s:" + ship.group(1)
        elif ordno:
            key = "o:" + ordno.group(1)
        else:
            key = "m:" + uid
        f = found.get(key)
        if f is None:
            f = found[key] = {"merchant": sender_name or sender.split("@")[-1], "items": items[:140],
                              "order": ordno.group(1) if ordno else None, "status": status or "update",
                              "expected": expected, "emails": []}
            order.append(key)
        if status:
            f["status"] = status
        if expected:
            f["expected"] = expected
        if tracks:
            f["carrier"], f["tracking"] = tracks[0]
            f["tracking_url"] = _TRACK_URL[tracks[0][0]].format(tracks[0][1])
        elif ship and "amazon" in sender.lower():
            f["tracking_url"] = re.search(r"https://www\.amazon\.com/progress-tracker/package\S+", text).group(0) \
                if re.search(r"https://www\.amazon\.com/progress-tracker/package\S+", text) else None
        if items and not f["items"]:
            f["items"] = items[:140]
        f["last_update"] = sent.isoformat(timespec="minutes") if sent else None
        f["latest_email"] = {"id": uid, "subject": subject[:120]}
        f["emails"].append(uid)
    today = dt.date.today()
    keep = []
    for k in order:
        f = found[k]
        f["emails"] = len(f["emails"])
        if f["expected"]:
            try:
                f["expected_weekday"] = dt.date.fromisoformat(f["expected"]).strftime("%A")
            except ValueError:
                pass
        # shipped, due days ago and never heard of since: most likely delivered
        if f["status"] in ("ordered", "shipped", "update", "delayed") and f["expected"] and f["expected"] < (today - dt.timedelta(days=3)).isoformat():
            f["status"] = "probably delivered"
        if f["status"] in ("delivered", "probably delivered") and not args.get("include_delivered"):
            try:
                if (today - dt.date.fromisoformat(f["expected"] or "1970-01-01")).days > 2:
                    continue
            except ValueError:
                continue
        keep.append({k2: v for k2, v in f.items() if v not in (None, "")})
    rank = {"out for delivery": 0, "delayed": 1, "shipped": 2, "update": 3, "ordered": 4, "delivered": 5,
            "probably delivered": 6}
    keep.sort(key=lambda f: (rank.get(f["status"], 3), f.get("expected") or "9999"))
    return {"searched_emails": len(msgs), "days": days, "today": today.isoformat(), "packages": keep,
            "note": "status and expected date are from the newest email about each package; open tracking_url "
                    "for the carrier's live page"}


# ── receipts: purchases and payments, ready to file ─────────────────────────

RECEIPT_QUERY = ('receipt OR invoice OR "order confirmation" OR "your order" OR "payment received" OR '
                 '"payment confirmation" OR "amount paid" OR "total charged" OR "thank you for your purchase" '
                 'OR "thanks for your order" OR "order total"')
_RECEIPT_WORD = re.compile(r"\b(receipt|invoice|order confirm|your order|payment (?:received|confirm)|"
                           r"thanks for your (?:order|purchase)|thank you for your (?:order|purchase|payment)|"
                           r"order #|order number|amount paid|you paid|charged)", re.I)
_TOTAL_RE = re.compile(r"\b(?:grand total|order total|total charged|amount (?:paid|charged|due)|total paid|"
                       r"you paid|payment amount|total)\s*(?:\(?[A-Z]{3}\)?)?\s*:?\s*(?:US)?\s*([$€£])\s?([\d,]+\.\d{2})",
                       re.I)
_NOT_RECEIPT = re.compile(r"\b(shipped|out for delivery|delivered|delivery update|arriving|newsletter|"
                          r"webinar|% off|sale ends|unsubscribe from)\b", re.I)


def _total(text: str):
    """The receipt's total: the last 'total' line wins (subtotal comes first)."""
    best = None
    for m in _TOTAL_RE.finditer(text):
        if re.search(r"sub\s*-?\s*$", text[max(0, m.start() - 5):m.start()], re.I):
            continue
        best = m.group(1) + m.group(2)
    return best


def receipts(row, args: dict) -> dict:
    """Messages that look like receipts or invoices in the last ``days``
    days: merchant, date, total, order number and attachments."""
    days = max(1, min(365, int(args.get("days") or 30)))
    limit = max(1, min(40, int(args.get("limit") or 20)))
    extra = (args.get("query") or "").strip()
    m = _connect(row)
    try:
        gmail = _gmail(m)
        folder = (_all_mail(m) if gmail else None) or "INBOX"
        m.select(_quote(folder), readonly=True)
        q = f"({RECEIPT_QUERY}) newer_than:{days}d" + (f" {extra}" if extra else "")
        typ, data = m.uid("SEARCH", None, *(["X-GM-RAW", _q(q)] if gmail else _imap_query(q)))
        uids = (data[0] or b"").split()[-(limit * 2):][::-1] if typ == "OK" else []
        msgs = []
        if uids:
            typ, rows = m.uid("FETCH", b",".join(uids), "(UID BODY.PEEK[])")
            for it in rows or []:
                if isinstance(it, tuple):
                    um = re.search(rb"UID (\d+)", it[0])
                    msgs.append((um.group(1).decode() if um else "?", email.message_from_bytes(it[1])))
    finally:
        _logout(m)
    me = (row.get("address") or "").lower()
    out = []
    for uid, msg in sorted(msgs, key=lambda x: -int(x[0]) if x[0].isdigit() else 0):
        name, sender = email.utils.parseaddr(msg.get("From") or "")
        if sender.lower() == me:
            continue
        subject = _hdr(msg.get("Subject"))
        body, files = _body(msg)
        text = re.sub(r"\s+", " ", body)
        total = _total(text)
        if _NOT_RECEIPT.search(subject) and not re.search(r"receipt|invoice", subject, re.I):
            continue
        if not (_RECEIPT_WORD.search(subject) or (total and _RECEIPT_WORD.search(text[:4000]))):
            continue
        ordno = re.search(r"\b(?:order|invoice|receipt)\s*(?:#|number|no\.?)\s*:?\s*((?=[A-Z0-9-]*\d)[A-Z0-9][A-Z0-9-]{3,24})\b",
                          subject + " " + text, re.I)
        out.append({k: v for k, v in {
            "id": uid, "date": _date(msg), "merchant": name or sender.split("@")[-1], "from": sender,
            "subject": subject[:140], "total": total, "number": ordno.group(1) if ordno else None,
            "attachments": [f for f in files if re.search(r"\.(pdf|png|jpe?g|heic)\b", str(f), re.I)]}.items() if v})
        if len(out) >= limit:
            break
    return {"days": days, "count": len(out), "receipts": out,
            "note": "offer to save the ones the user wants with save_receipt_to_drive"}


def receipt_parts(row, uid: str, folder: str = "") -> dict:
    """One message ready to file: its HTML (or text) body, a name, and its
    PDF and image attachments as bytes."""
    uid = str(uid or "").strip()
    if not uid.isdigit():
        raise MailError("id is a message id from find_receipts or email_search")
    m = _connect(row)
    try:
        folder = (folder or "").strip() or (_all_mail(m) if _gmail(m) else None) or "INBOX"
        typ, _ = m.select(_quote(folder), readonly=True)
        if typ != "OK":
            raise MailError(f"no folder called {folder}")
        typ, rows = m.uid("FETCH", uid, "(BODY.PEEK[])")
        raw = next((it[1] for it in rows or [] if isinstance(it, tuple)), None)
    finally:
        _logout(m)
    if raw is None:
        raise MailError(f"no message {uid}")
    msg = email.message_from_bytes(raw)
    html_part = text_part = None
    files = []
    for p in msg.walk():
        if p.is_multipart():
            continue
        fn = p.get_filename()
        ct = p.get_content_type()
        if fn and (ct in ("application/pdf",) or ct.startswith("image/")) and "attachment" in (p.get("Content-Disposition") or "attachment"):
            data = p.get_payload(decode=True)
            if data:
                files.append({"name": _hdr(fn), "mime": ct, "data": data})
        elif ct == "text/html" and html_part is None and not fn:
            html_part = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", errors="replace")
        elif ct == "text/plain" and text_part is None and not fn:
            text_part = p.get_payload(decode=True).decode(p.get_content_charset() or "utf-8", errors="replace")
    body, _ = _body(msg)
    name, sender = email.utils.parseaddr(msg.get("From") or "")
    return {"id": uid, "message_id": (msg.get("Message-ID") or uid).strip(), "date": _date(msg),
            "merchant": name or sender.split("@")[-1], "subject": _hdr(msg.get("Subject")),
            "total": _total(re.sub(r"\s+", " ", body)), "html": html_part, "text": text_part or body,
            "files": files}
