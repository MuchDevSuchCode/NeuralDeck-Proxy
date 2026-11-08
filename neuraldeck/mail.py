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

def _connect(row) -> imaplib.IMAP4:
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
    return '"' + str(v).replace("\\", "").replace('"', "'") + '"'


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
