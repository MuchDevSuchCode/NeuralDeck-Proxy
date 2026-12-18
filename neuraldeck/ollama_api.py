"""Ollama's API on the proxy, for clients that speak nothing else.

/api/chat, /api/generate, /api/embed and the listing calls are translated
to the OpenAI calls the proxy already routes, so everything that applies to
those (model matching, aliases, routers, load on request, remote servers,
the usage tally) applies here. Models are launched and removed in the
dashboard, so the calls that manage them (pull, delete, create, copy, push)
answer 501.

Registered from proxy.py, which hands itself in: this module needs its
routing and its shared HTTP client, and importing it back would be a cycle.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from . import routing

VERSION = "0.12.6"            # what clients that check for a minimum see
_OPTIONS = {"temperature": "temperature", "top_p": "top_p", "top_k": "top_k",
            "min_p": "min_p", "seed": "seed", "stop": "stop",
            "repeat_penalty": "repeat_penalty", "presence_penalty": "presence_penalty",
            "frequency_penalty": "frequency_penalty"}
_UNMANAGED = ("pull", "delete", "create", "copy", "push")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def _image_part(b64: str) -> dict:
    kind = "png" if b64[:5] == "iVBOR" else "gif" if b64[:4] == "R0lG" else \
        "webp" if b64[:4] == "UklG" else "jpeg"
    return {"type": "image_url", "image_url": {"url": f"data:image/{kind};base64,{b64}"}}


def to_openai(body: dict, messages: list) -> dict:
    """An /api/chat or /api/generate body as a chat-completions one."""
    out, calls, n = [], [], 0
    for m in messages:
        if not isinstance(m, dict):
            continue
        role, text = m.get("role") or "user", m.get("content") or ""
        msg = {"role": role, "content": text}
        images = [i for i in m.get("images") or [] if isinstance(i, str)]
        if images:
            msg["content"] = ([{"type": "text", "text": text}] if text else []) \
                + [_image_part(i) for i in images]
        if role == "assistant" and m.get("tool_calls"):
            msg["tool_calls"] = []
            for c in m["tool_calls"]:
                fn = (c or {}).get("function") or {}
                n += 1
                cid = c.get("id") or f"call_{n}"
                args = fn.get("arguments")
                msg["tool_calls"].append({"id": cid, "type": "function", "function": {
                    "name": fn.get("name") or "",
                    "arguments": args if isinstance(args, str) else json.dumps(args or {})}})
                calls.append((cid, fn.get("name")))
        if role == "tool":
            # Ollama names the tool; OpenAI wants the id of the call answered
            want = m.get("tool_name") or m.get("name")
            at = next((i for i, c in enumerate(calls) if not want or c[1] == want), 0 if calls else None)
            msg["tool_call_id"] = m.get("tool_call_id") or (calls.pop(at)[0] if at is not None else "call_0")
        out.append(msg)
    payload = {"model": body.get("model"), "messages": out}
    opts = body.get("options") if isinstance(body.get("options"), dict) else {}
    for theirs, ours in _OPTIONS.items():
        if opts.get(theirs) is not None:
            payload[ours] = opts[theirs]
    if isinstance(opts.get("num_predict"), int) and opts["num_predict"] > 0:
        payload["max_tokens"] = opts["num_predict"]
    fmt = body.get("format")
    if fmt == "json":
        payload["response_format"] = {"type": "json_object"}
    elif isinstance(fmt, dict):
        payload["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "response", "schema": fmt}}
    if isinstance(body.get("tools"), list) and body["tools"]:
        payload["tools"] = body["tools"]
    think = body.get("think")
    if think is False:
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    elif think is True:
        payload["reasoning_effort"] = "medium"
    elif think in ("low", "medium", "high"):
        payload["reasoning_effort"] = think
    return payload


def _args(raw):
    """Tool arguments as the object Ollama clients expect."""
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {"value": val}
    except ValueError:
        return {"raw": raw}


def _stats(usage: dict, timings: dict, started: float) -> dict:
    ns = lambda ms: int((ms or 0) * 1e6)
    return {"total_duration": int((time.monotonic() - started) * 1e9), "load_duration": 0,
            "prompt_eval_count": (usage or {}).get("prompt_tokens",
                                                  (timings or {}).get("prompt_n", 0) + (timings or {}).get("cache_n", 0)),
            "prompt_eval_duration": ns((timings or {}).get("prompt_ms")),
            "eval_count": (usage or {}).get("completion_tokens", (timings or {}).get("predicted_n", 0)),
            "eval_duration": ns((timings or {}).get("predicted_ms"))}


def register(app, px) -> None:
    """Add the routes to the proxy's app. px is the proxy module."""

    def shaped(alias: str, generate: bool, piece: dict, done: bool = False, extra: dict = None) -> dict:
        """One reply object, in /api/chat's or /api/generate's shape."""
        out = {"model": alias, "created_at": _now()}
        if generate:
            out["response"] = piece.get("content", "")
            if piece.get("thinking"):
                out["thinking"] = piece["thinking"]
        else:
            out["message"] = {"role": "assistant", "content": piece.get("content", ""),
                              **({"thinking": piece["thinking"]} if piece.get("thinking") else {}),
                              **({"tool_calls": piece["tool_calls"]} if piece.get("tool_calls") else {})}
        out["done"] = done
        return {**out, **(extra or {})}

    async def run(request: Request, body: dict, messages: list, generate: bool):
        model = body.get("model") or body.get("name")
        if not isinstance(model, str) or not model:
            return _error(400, "model is required")
        payload = to_openai({**body, "model": model}, messages)
        try:
            target = await px.pick_backend(model, generate=True, payload=payload, load=True)
        except HTTPException as e:
            return _error(e.status_code, str(e.detail))
        alias = target.get("alias") or model
        print(f"[route] ollama /api/{'generate' if generate else 'chat'} requested={model!r} "
              f"-> {px._where(target)} ({alias})", flush=True)
        if not messages:
            # an empty prompt is how Ollama clients warm a model up or let it
            # go; it is loaded by now, and stopping is the dashboard's call
            unload = body.get("keep_alive") in (0, "0", "0s")
            return JSONResponse(shaped(alias, generate, {}, True, {"done_reason": "unload" if unload else "load"}))
        stream = body.get("stream") is not False
        payload["stream"] = stream
        if stream:
            payload["stream_options"] = {"include_usage": True}
        px._fit_payload_effort(payload, target)
        px._vllm_model(payload, target)
        if px._is_crucible(target) or target.get("kind") == "openai":
            px._crucible_chat(payload)
        headers = px._target_headers(request, target, px._REBODY_HEADERS)
        endpoint = f"{target['base']}/v1/chat/completions"
        meter, started = px._meter(target), time.monotonic()
        client = px._http()
        try:
            resp = await client.send(client.build_request(
                "POST", endpoint, json=payload, headers=headers, timeout=px._LLAMA_T), stream=True)
        except httpx.HTTPError as e:
            err = px._transport_error(e, "LLM", endpoint)
            return _error(err.status_code, str(err.detail))
        if resp.status_code != 200:
            try:
                raw = await resp.aread()
            finally:
                await resp.aclose()
            try:
                why = json.loads(raw)
                why = (why.get("error") or {}).get("message") if isinstance(why.get("error"), dict) \
                    else why.get("error") or why.get("detail") or raw.decode("utf-8", "replace")
            except (ValueError, AttributeError):
                why = raw.decode("utf-8", "replace")
            return _error(resp.status_code, str(why)[:2000])

        if not stream:
            try:
                raw = await resp.aread()
            finally:
                await resp.aclose()
            meter.feed(raw)
            meter.done()
            try:
                data = json.loads(raw)
                choice = data["choices"][0]
                msg = choice.get("message") or {}
            except (ValueError, KeyError, IndexError, TypeError):
                return _error(502, "the model server sent an answer that could not be read")
            piece = {"content": msg.get("content") or "",
                     "thinking": msg.get("reasoning_content") or msg.get("reasoning") or "",
                     "tool_calls": [{"function": {"name": (c.get("function") or {}).get("name"),
                                                  "arguments": _args((c.get("function") or {}).get("arguments"))}}
                                    for c in msg.get("tool_calls") or []]}
            return JSONResponse(shaped(alias, generate, piece, True, {
                "done_reason": "length" if choice.get("finish_reason") == "length" else "stop",
                **_stats(data.get("usage"), data.get("timings"), started)}))

        async def relay():
            calls, usage, timings, reason, buf = {}, None, None, "stop", b""
            line = lambda obj: (json.dumps(obj) + "\n").encode()
            try:
                async for chunk in resp.aiter_bytes():
                    meter.feed(chunk)
                    buf += chunk
                    while b"\n" in buf:
                        raw, buf = buf.split(b"\n", 1)
                        raw = raw.strip()
                        if not raw.startswith(b"data:") or raw[5:].strip() == b"[DONE]":
                            continue
                        try:
                            ev = json.loads(raw[5:])
                        except ValueError:
                            continue
                        if isinstance(ev.get("error"), dict):
                            yield line({"error": ev["error"].get("message") or "the model server failed"})
                            return
                        usage = ev.get("usage") or usage
                        timings = ev.get("timings") or timings
                        for choice in ev.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if choice.get("finish_reason"):
                                reason = "length" if choice["finish_reason"] == "length" else "stop"
                            for c in delta.get("tool_calls") or []:
                                slot = calls.setdefault(c.get("index", 0), {"name": "", "arguments": ""})
                                fn = c.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["arguments"] += fn.get("arguments") or ""
                            piece = {"content": delta.get("content") or "",
                                     "thinking": delta.get("reasoning_content") or delta.get("reasoning") or ""}
                            if piece["content"] or piece["thinking"]:
                                yield line(shaped(alias, generate, piece))
                if calls:
                    yield line(shaped(alias, generate, {"tool_calls": [
                        {"function": {"name": c["name"], "arguments": _args(c["arguments"])}}
                        for _, c in sorted(calls.items())]}))
                yield line(shaped(alias, generate, {}, True, {
                    "done_reason": reason, **_stats(usage, timings, started)}))
            except httpx.HTTPError as e:
                yield line({"error": f"the model server failed mid-answer: {type(e).__name__}: {e}"})
            finally:
                meter.done()
                await resp.aclose()

        return StreamingResponse(relay(), media_type="application/x-ndjson",
                                 background=BackgroundTask(resp.aclose))

    async def body_of(request: Request):
        try:
            body = await request.json()
        except HTTPException:
            raise
        except Exception:
            return None
        return body if isinstance(body, dict) else None

    @app.get("/api/version")
    async def version():
        return {"version": VERSION}

    @app.post("/api/chat")
    async def chat(request: Request):
        body = await body_of(request)
        if body is None:
            return _error(400, "the body must be a JSON object")
        msgs = body.get("messages") if isinstance(body.get("messages"), list) else []
        return await run(request, body, msgs, generate=False)

    @app.post("/api/generate")
    async def generate(request: Request):
        body = await body_of(request)
        if body is None:
            return _error(400, "the body must be a JSON object")
        prompt = body.get("prompt") if isinstance(body.get("prompt"), str) else ""
        images = body.get("images") if isinstance(body.get("images"), list) else []
        msgs = []
        if prompt or images:
            if isinstance(body.get("system"), str) and body["system"]:
                msgs.append({"role": "system", "content": body["system"]})
            msgs.append({"role": "user", "content": prompt, "images": images})
        return await run(request, body, msgs, generate=True)

    async def embed(request: Request, legacy: bool):
        body = await body_of(request)
        if body is None:
            return _error(400, "the body must be a JSON object")
        model = body.get("model") or body.get("name")
        text = body.get("prompt") if legacy else body.get("input")
        if not isinstance(model, str) or not model or text in (None, "", []):
            return _error(400, "model and input are required")
        try:
            target = await px.pick_backend(model, load=True)
        except HTTPException as e:
            return _error(e.status_code, str(e.detail))
        payload = {"model": model, "input": text}
        px._vllm_model(payload, target)
        meter = px._meter(target)
        try:
            resp = await px._http().post(
                f"{target['base']}/v1/embeddings", json=payload, timeout=px._LLAMA_T,
                headers=px._target_headers(request, target, px._REBODY_HEADERS))
        except httpx.HTTPError as e:
            err = px._transport_error(e, "LLM", target["base"])
            return _error(err.status_code, str(err.detail))
        if resp.status_code != 200:
            return _error(resp.status_code, resp.text[:2000])
        meter.feed(resp.content)
        meter.done()
        try:
            data = resp.json()
            vectors = [row["embedding"] for row in data["data"]]
        except (ValueError, KeyError, TypeError):
            return _error(502, "the model server sent embeddings that could not be read")
        alias = target.get("alias") or model
        if legacy:
            return {"embedding": vectors[0] if vectors else []}
        return {"model": alias, "embeddings": vectors,
                "prompt_eval_count": (data.get("usage") or {}).get("prompt_tokens", 0)}

    @app.post("/api/embed")
    async def embed_new(request: Request):
        return await embed(request, legacy=False)

    @app.post("/api/embeddings")
    async def embed_old(request: Request):
        return await embed(request, legacy=True)

    def entry(name: str, inst: dict = None) -> dict:
        inst = inst or {}
        return {"name": name, "model": name, "modified_at": _now(), "size": 0, "digest": "",
                "details": {"parent_model": "", "format": "gguf" if inst.get("kind") in (None, "llama.cpp") else inst.get("kind"),
                            "family": inst.get("remote") or "", "families": [],
                            "parameter_size": "", "quantization_level": ""}}

    async def listing(stopped: bool = True) -> list:
        """What is serving, the names that stand for a model, and (not for
        /api/ps, which is what is running) the models that would be loaded
        if asked for."""
        seen, out = set(), []
        for inst in await px.discover_instances():
            name = inst.get("alias")
            if name and name not in seen:
                seen.add(name)
                out.append(entry(name, inst))
        for name, _, _ in routing.virtual_names():
            if name not in seen:
                seen.add(name)
                out.append(entry(name))
        for m in (await px.unloaded_models() if stopped else []):
            if m["name"] not in seen:
                seen.add(m["name"])
                row = entry(m["name"], {"kind": None if m.get("format") == "gguf" else m.get("format")})
                row["size"] = int((m.get("size_gb") or 0) * 1024**3)
                out.append(row)
        return out

    @app.get("/api/tags")
    async def tags():
        return {"models": await listing()}

    @app.get("/api/ps")
    async def ps():
        return {"models": [{**m, "expires_at": "9999-12-31T23:59:59Z", "size_vram": 0}
                           for m in await listing(stopped=False)]}

    @app.post("/api/show")
    async def show(request: Request):
        body = await body_of(request) or {}
        model = body.get("model") or body.get("name")
        if not isinstance(model, str) or not model:
            return _error(400, "model is required")
        try:
            target = await px.pick_backend(model)
        except HTTPException as e:
            return _error(e.status_code, str(e.detail))
        ctx = target.get("max_model_len")
        if not ctx and not target.get("remote") and target.get("kind") in (None, "llama.cpp"):
            try:
                r = await px._http().get(f"{target['base']}/props", timeout=px.CONNECT_TIMEOUT)
                ctx = (r.json().get("default_generation_settings") or {}).get("n_ctx")
            except (httpx.HTTPError, ValueError, AttributeError):
                ctx = None
        caps = ["embedding"] if target.get("embeddings") else ["completion", "tools"]
        if (target.get("modalities") or {}).get("vision"):
            caps.append("vision")
        return {"modelfile": "", "parameters": "", "template": "", "license": "",
                "details": entry(target.get("alias") or model, target)["details"],
                "model_info": {"general.architecture": "neuraldeck",
                               **({"neuraldeck.context_length": ctx} if ctx else {})},
                "capabilities": caps, "modified_at": _now()}

    async def unmanaged(request: Request):
        return _error(501, "models are launched and removed in the NeuralDeck dashboard, "
                           "not through this API")

    for name in _UNMANAGED:
        app.add_api_route(f"/api/{name}", unmanaged, methods=["POST", "DELETE"],
                          include_in_schema=False)
