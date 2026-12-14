"""Each account's own Lumen settings and "About me" details.

They used to sit in the browser, where every account that signed in on
the same browser read the same copy: a new user started with the last
one's name, address and notes. They are kept here now, one file per
account under ``profiles/`` in the data directory (mode 0600), and reach
only the account that saved them. Sign-in off keeps one under ``_local``.

A new account starts from ``defaults``: nothing personal but the name it
signs in with, so Lumen has something to call it.

``retire`` is what deleting an account does to everything kept under its
name: it is moved to ``removed/`` so that a later account given the same
name starts empty, and ``generation`` counts those removals for stores
the deck cannot move (the music library).
"""

import json
import os
import shutil
import tempfile
import threading
import time

from . import chats, config, users

ROOT = config.DATA_DIR / "profiles"
REMOVED = config.DATA_DIR / "removed"
RETIRED = config.DATA_DIR / "retired_accounts.json"
MAX_BYTES = 512 * 1024
# per-account folders in the data directory, and per-account files
_DIRS = ("chats", "workspace", "generated", "documents")
_FILES = ("tasks", "profiles")
_lock = threading.Lock()


class ProfileError(ValueError):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def _name(account) -> str:
    name = (account or "").strip().lower() or chats.LOCAL
    if name != chats.LOCAL and not users.NAME_RE.match(name):
        raise ProfileError(400, "bad account name")
    return name


def defaults(account) -> dict:
    """What a new account starts with: its sign-in name, nothing else."""
    name = _name(account)
    if name == chats.LOCAL:
        return {}
    return {"meName": name[:1].upper() + name[1:]}


def get(account):
    """The account's saved settings, or None when it has saved none yet."""
    path = ROOT / (_name(account) + ".json")
    with _lock:
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return d if isinstance(d, dict) else None


def put(account, settings) -> None:
    if not isinstance(settings, dict):
        raise ProfileError(400, "settings are a JSON object")
    data = json.dumps(settings, ensure_ascii=False, separators=(",", ":"))
    if len(data.encode("utf-8")) > MAX_BYTES:
        raise ProfileError(413, f"settings are over {MAX_BYTES // 1024} KB")
    name = _name(account)
    with _lock:
        ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=str(ROOT), prefix="." + name + "-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(data)
            os.chmod(tmp, 0o600)
            os.replace(tmp, ROOT / (name + ".json"))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def generation(account) -> int:
    """How many accounts of this name have been deleted before this one."""
    name = (account or "").strip().lower()
    with _lock:
        return sum(1 for r in users._read(RETIRED) if r.get("name") == name)


def retire(account) -> list:
    """Move everything kept under a deleted account's name out of reach.

    Returns what was moved. Nothing is destroyed: it all lands in
    ``removed/<name>@<time>/`` for the deck's owner to keep or delete."""
    name = _name(account)
    if name == chats.LOCAL:
        return []
    from . import integrations, musicref
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = REMOVED / f"{name}@{stamp}"
    pairs = [(config.DATA_DIR / d / name, dest / d) for d in _DIRS]
    pairs += [(config.DATA_DIR / d / (name + ".json"), dest / (d + ".json")) for d in _FILES]
    pairs.append((musicref.root() / "refs" / musicref._acct(name), dest / "music-refs"))
    pairs.append((integrations.notes_root() / name, dest / "notes"))
    pairs.append((config.DATA_DIR / "memory" / (name + ".json"), dest / "memory.json"))
    pairs.append((config.DATA_DIR / "browser" / name, dest / "browser"))
    moved = []
    with _lock:
        for src, dst in pairs:
            if not src.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.move(str(src), str(dst))
            moved.append(dst.name)
        users._write(RETIRED, users._read(RETIRED) + [{"name": name, "at": int(time.time())}])
    return moved
