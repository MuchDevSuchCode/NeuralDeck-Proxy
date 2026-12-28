"""Cloud providers: each account's own API keys for OpenAI, Claude and Gemini.

An account saves a key for a provider on its Account dialog. From then on
that provider's chat models are offered to that account, and only to it,
beside the models served here: in Lumen's model picker, and through the
proxy for requests made with that account's token. A request for one is
sent to the provider with the account's key, so the account that asked is
the one that pays.

The keys are their own file (``provider_keys.json``, mode 0600), not
config.json and not the accounts file: they are never part of a config
export, and nothing hands one back to a browser, the account that saved it
included.

Both processes use this module. The deck saves and tests keys; the proxy
reads them, lists each provider's models (kept for a while per key) and
routes by them.

OpenAI and Gemini are reached on their OpenAI-compatible chat endpoints.
Claude is reached natively for Anthropic-format requests (/v1/messages)
and on Anthropic's OpenAI-compatible endpoint for chat-completions
requests, which is what Lumen sends; that endpoint does not return the
model's thinking and has no prompt caching.
"""

import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import config

FILE = config.DATA_DIR / "provider_keys.json"
OK_TTL = 900.0            # seconds a provider's model list is trusted
FAIL_TTL = 60.0           # a key that failed is not tried again sooner
MAX_MODELS = 200
ANTHROPIC_VERSION = "2023-06-01"

# base: what "/v1/<path>" is appended to. v1: False where the provider's
# OpenAI-compatible root already ends where "/v1" would (Gemini).
PROVIDERS = {
    "openai": {"label": "OpenAI", "base": "https://api.openai.com", "v1": True,
               "keys": "platform.openai.com/api-keys"},
    "anthropic": {"label": "Claude", "base": "https://api.anthropic.com", "v1": True,
                  "keys": "platform.claude.com/settings/keys"},
    "gemini": {"label": "Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
               "v1": False, "keys": "aistudio.google.com/apikey"},
}
# what a provider lists that is not a chat model
_NOT_CHAT = re.compile(r"embed|whisper|tts|audio|realtime|transcri|dall-e|image|moderation|"
                       r"instruct|search|computer-use|codex|sora|veo|imagen|aqa|live|robotics|"
                       r"babbage|davinci|learnlm|-lyria", re.I)
_OPENAI_CHAT = re.compile(r"^(gpt-|o\d|chatgpt-)", re.I)

_lock = threading.Lock()
_state = {}               # (provider, key digest) -> {"ok", "error", "models", "ts"}
_file = {"mtime": None, "data": {}}


class CloudError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def base(provider: str) -> str:
    """The provider's address; NEURALDECK_CLOUD_<ID>_BASE points one at a
    gateway that speaks the same API."""
    return (os.environ.get(f"NEURALDECK_CLOUD_{provider.upper()}_BASE") or PROVIDERS[provider]["base"]).rstrip("/")


def url(provider: str, path: str) -> str:
    """Where "/v1/chat/completions" (and the like) lives at a provider."""
    if not PROVIDERS[provider]["v1"] and path.startswith("/v1/"):
        path = path[3:]
    return base(provider) + path


# ── the keys ────────────────────────────────────────────────────────────────

def _read() -> dict:
    try:
        m = FILE.stat().st_mtime_ns
    except OSError:
        _file.update(mtime=None, data={})
        return {}
    if m != _file["mtime"]:
        try:
            raw = json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        _file.update(mtime=m, data=raw if isinstance(raw, dict) else {})
    return _file["data"]


def _write(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, FILE)
    _file["mtime"] = None


def keys(user: str) -> dict:
    """provider -> key, for one account. Never leaves this process."""
    if not user:
        return {}
    row = _read().get(user)
    return {p: v["key"] for p, v in (row or {}).items()
            if p in PROVIDERS and isinstance(v, dict) and v.get("key")}


def set_key(user: str, provider: str, key) -> None:
    """Save (or, with no key, forget) one account's key for a provider."""
    if provider not in PROVIDERS:
        raise CloudError(404, "the providers are " + ", ".join(PROVIDERS))
    if not user:
        raise CloudError(400, "provider keys belong to an account: sign in first")
    with _lock:
        data = json.loads(json.dumps(_read()))
        row = data.setdefault(user, {})
        if key:
            row[provider] = {"key": key, "saved": int(time.time())}
        else:
            row.pop(provider, None)
        if not row:
            data.pop(user, None)
        _write(data)


def forget_user(user: str) -> None:
    with _lock:
        data = json.loads(json.dumps(_read()))
        if data.pop(user, None) is not None:
            _write(data)


def clean_key(key) -> str:
    key = (key or "").strip() if isinstance(key, str) else ""
    if not key:
        raise CloudError(400, "paste the API key")
    if len(key) > 400 or not re.fullmatch(r"[\x21-\x7e]+", key):
        raise CloudError(400, "that does not look like an API key")
    return key


# ── asking a provider what it serves ────────────────────────────────────────

def headers(provider: str, key: str, anthropic_format: bool = False) -> dict:
    """What authenticates a request to a provider."""
    if provider == "anthropic" and anthropic_format:
        return {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
    return {"Authorization": "Bearer " + key}


def _models(provider: str, key: str, timeout: float = 8.0) -> list:
    """A provider's chat models. Raises CloudError with a reason a person
    can act on."""
    label = PROVIDERS[provider]["label"]
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=4.0), follow_redirects=False) as c:
            if provider == "anthropic":
                r = c.get(url(provider, "/v1/models"), params={"limit": 1000},
                          headers=headers(provider, key, True))
            else:
                r = c.get(url(provider, "/v1/models"), headers=headers(provider, key))
    except httpx.TimeoutException:
        raise CloudError(504, f"{label} did not answer in time")
    except httpx.HTTPError as e:
        raise CloudError(502, f"could not reach {label} ({type(e).__name__})")
    if r.status_code in (400, 401, 403):
        raise CloudError(400, f"{label} refused the key")
    if r.status_code == 429:
        raise CloudError(429, f"{label} says this key is over its limit")
    if r.status_code != 200:
        raise CloudError(502, f"{label} answered {r.status_code} to the model list")
    try:
        body = r.json()
        rows = [m for m in (body.get("data") if isinstance(body, dict) else body)
                if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]
    except (ValueError, TypeError, AttributeError):
        raise CloudError(502, f"{label} did not answer with a model list")
    out = []
    for m in rows:
        mid = m["id"]
        if mid.startswith("models/"):               # Gemini's own naming
            mid = mid[7:]
        if provider == "anthropic":
            if m.get("lifecycle") == "retired":
                continue
            caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
            vision = (caps.get("image_input") or {}).get("supported", True)
            out.append({"id": mid, "name": m.get("display_name") or mid,
                        "ctx": m.get("max_input_tokens"), "vision": bool(vision)})
            continue
        if _NOT_CHAT.search(mid):
            continue
        if provider == "openai" and not _OPENAI_CHAT.match(mid):
            continue
        if provider == "gemini" and not mid.lower().startswith("gemini"):
            continue
        out.append({"id": mid, "name": m.get("display_name") or mid,
                    "ctx": m.get("context_window") or m.get("context_length"), "vision": True})
    out.sort(key=lambda m: m["id"])
    return out[:MAX_MODELS]


def _sig(provider: str, key: str) -> tuple:
    return provider, hashlib.sha256(key.encode()).hexdigest()[:16]


def check(provider: str, key: str) -> dict:
    """Ask now, and remember the answer for this key."""
    try:
        st = {"ok": True, "error": None, "models": _models(provider, key)}
    except CloudError as e:
        st = {"ok": False, "error": str(e), "models": []}
    st["ts"] = time.monotonic()
    _state[_sig(provider, key)] = st
    return st


def _fresh(provider: str, key: str):
    st = _state.get(_sig(provider, key))
    if st and time.monotonic() - st["ts"] <= (OK_TTL if st["ok"] else FAIL_TTL):
        return st
    return None


def instances(user: str) -> list:
    """Routing instances for the cloud models this account has keys for
    (each carries the key as "_key": never hand these to a client). A
    provider whose list has aged is asked again first, which can take a
    few seconds: call it off the event loop."""
    mine = keys(user)
    if not mine:
        return []
    due = [(p, k) for p, k in mine.items() if _fresh(p, k) is None]
    if due:
        with ThreadPoolExecutor(max_workers=len(due)) as ex:
            list(ex.map(lambda pk: check(*pk), due))
    out = []
    for p, k in mine.items():
        st = _state.get(_sig(p, k)) or {}
        for m in st.get("models") or []:
            out.append({"port": None, "base": base(p), "alias": m["id"], "kind": "openai",
                        "modalities": {"vision": bool(m.get("vision"))},
                        "effort_levels": [], "effort_rejected": [],
                        "max_model_len": m.get("ctx"), "remote": PROVIDERS[p]["label"],
                        "cloud": p, "_key": k, "embeddings": False, "reasoning_off": False})
    return out


def public(user: str) -> list:
    """What the Account dialog shows: which keys are saved and whether each
    works. No key, only its last four characters."""
    mine, rows = keys(user), (_read().get(user) or {})
    out = []
    for p, info in PROVIDERS.items():
        k = mine.get(p)
        st = (_state.get(_sig(p, k)) if k else None) or {}
        out.append({"id": p, "label": info["label"], "keys_url": info["keys"],
                    "set": bool(k), "hint": ("…" + k[-4:]) if k else "",
                    "saved": (rows.get(p) or {}).get("saved") if k else None,
                    "ok": st.get("ok"), "error": st.get("error"),
                    "models": len(st.get("models") or []) if st else None})
    return out


# ── fitting a chat-completions body to a hosted API ─────────────────────────

# The standard fields. A hosted API refuses a request over a field it does
# not know, and Lumen and llama.cpp clients send several of llama-server's.
_CHAT_FIELDS = {"model", "messages", "stream", "stream_options", "tools", "tool_choice",
                "parallel_tool_calls", "max_tokens", "max_completion_tokens", "response_format",
                "stop", "n", "user", "reasoning_effort"}
_MSG_FIELDS = {"role", "content", "name", "tool_calls", "tool_call_id"}


def fit_chat(payload: dict, provider: str) -> None:
    """Make a chat body one a provider accepts: only the standard fields,
    and no sampling settings (the current Claude and the reasoning GPT
    models refuse a request that sets them)."""
    for k in [k for k in payload if k not in _CHAT_FIELDS]:
        del payload[k]
    if provider == "openai" and "max_tokens" in payload:
        payload.setdefault("max_completion_tokens", payload.pop("max_tokens"))
    if provider != "openai":
        payload.pop("reasoning_effort", None)
    if provider == "anthropic" and isinstance(payload.get("response_format"), dict) \
            and payload["response_format"].get("type") != "json_schema":
        del payload["response_format"]
    so = payload.get("stream_options")
    if not payload.get("stream"):
        payload.pop("stream_options", None)
    elif isinstance(so, dict):
        payload["stream_options"] = {k: v for k, v in so.items() if k == "include_usage"}
    msgs = payload.get("messages")
    if isinstance(msgs, list):
        payload["messages"] = [{k: v for k, v in m.items() if k in _MSG_FIELDS}
                               if isinstance(m, dict) else m for m in msgs]
