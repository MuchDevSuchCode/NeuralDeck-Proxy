"""The proxy as an MCP server: POST /mcp.

For an agent (Claude Code, Codex, anything that speaks the Model Context
Protocol over Streamable HTTP) that should see what this machine serves and
hand work to it: list the models, read the usage tally, ask a model
something. Loading and stopping models are offered only when that is
switched on under Settings → Routing, since any proxy token can call this.

Stateless: every call is one JSON-RPC request and one JSON answer, with no
session and no server-sent stream. The dashboard does the launching and
stopping, over its internal API, so it must be running for those tools.

Registered from proxy.py, which hands itself in (see ollama_api.py).
"""
from __future__ import annotations

import json

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

from . import __version__, routing, tokens, usage

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
_STR = {"type": "string"}

TOOLS = [
    {"name": "list_models",
     "description": "Every model on this machine: which are being served right now, their size, "
                    "what they can do, the names that stand for a model (aliases, routers), models on "
                    "remote servers, and how much GPU memory is free.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ask_model",
     "description": "Send one prompt to a model served here and return its answer. For handing a "
                    "task to a local model. The model must be serving, unless load on request is on.",
     "inputSchema": {"type": "object", "required": ["model", "prompt"], "properties": {
         "model": {**_STR, "description": "a served model, alias or router, as list_models names it"},
         "prompt": _STR, "system": {**_STR, "description": "optional system prompt"},
         "max_tokens": {"type": "integer", "minimum": 1, "maximum": 32768,
                        "description": "longest answer, in tokens (default 1024)"}}}},
    {"name": "usage",
     "description": "Tokens read and generated through the proxy over the last N days, per caller "
                    "and per model. Counts only.",
     "inputSchema": {"type": "object", "properties": {
         "days": {"type": "integer", "minimum": 1, "maximum": 400, "description": "default 7"}}}},
    {"name": "load_model", "manage": True,
     "description": "Start a model that is on disk but not serving, with its saved launch settings, "
                    "and wait until it is ready. Refused when it does not fit beside what is running, "
                    "unless make_room is true.",
     "inputSchema": {"type": "object", "required": ["model"], "properties": {
         "model": _STR,
         "make_room": {"type": "boolean",
                       "description": "stop the least recently used models first if it does not fit "
                                      "(never a pinned one, an embedding server, or one mid-answer)"}}}},
    {"name": "unload_model", "manage": True,
     "description": "Stop a model this machine is serving, freeing its memory. Refused while it is "
                    "in the middle of an answer, unless force is true.",
     "inputSchema": {"type": "object", "required": ["model"], "properties": {
         "model": _STR, "force": {"type": "boolean"}}}},
]


class ToolFailed(Exception):
    pass


def register(app, px) -> None:

    async def deck(method: str, path: str, body: dict = None, timeout: float = 30.0):
        try:
            r = await px._http().request(
                method, px._deck_base() + path, json=body,
                headers={"Authorization": f"Bearer {tokens.internal_key()}"},
                timeout=httpx.Timeout(timeout, connect=px.CONNECT_TIMEOUT))
        except httpx.HTTPError as e:
            raise ToolFailed(f"the dashboard did not answer ({type(e).__name__}); it does the "
                             "launching and stopping, so it must be running")
        try:
            data = r.json()
        except ValueError:
            data = {"detail": r.text[:500]}
        if r.status_code != 200:
            raise ToolFailed(str(data.get("detail") or data))
        return data

    def manage_on() -> bool:
        return bool(routing.autoload().get("mcp_manage"))

    async def list_models(args: dict) -> dict:
        try:
            local = await deck("GET", "/api/internal/models")
        except ToolFailed as e:
            local = {"models": [], "note": str(e)}
        remote = [{"name": f"{i['remote']}/{i['alias']}", "server": i["remote"], "serving": True}
                  for i in await px.discover_instances() if i.get("remote") and i.get("alias")]
        data = routing.load()
        return {**local, "remote_models": remote,
                "aliases": [{"name": a["name"], "points_at": a["targets"]} for a in data["aliases"]],
                "routers": [{"name": r["name"], "default": r["default"], "rules": len(r["rules"])}
                            for r in data["routers"]],
                "load_on_request": data["autoload"]["enabled"]}

    async def ask_model(args: dict) -> str:
        model, prompt = args.get("model"), args.get("prompt")
        if not isinstance(model, str) or not model or not isinstance(prompt, str) or not prompt:
            raise ToolFailed("model and prompt are required")
        msgs = ([{"role": "system", "content": args["system"]}] if isinstance(args.get("system"), str)
                and args["system"] else []) + [{"role": "user", "content": prompt}]
        limit = args.get("max_tokens")
        payload = {"model": model, "messages": msgs,
                   "max_tokens": limit if isinstance(limit, int) and 0 < limit <= 32768 else 1024}
        try:
            target = await px.pick_backend(model, generate=True, payload=payload, load=True)
        except HTTPException as e:
            raise ToolFailed(str(e.detail))
        px._vllm_model(payload, target)
        meter = px._meter(target)
        try:
            r = await px._http().post(f"{target['base']}/v1/chat/completions", json=payload,
                                      headers=px._target_headers(_Bare(), target, px._REBODY_HEADERS),
                                      timeout=px._LLAMA_T)
        except httpx.HTTPError as e:
            raise ToolFailed(str(px._transport_error(e, "LLM", target["base"]).detail))
        if r.status_code != 200:
            raise ToolFailed(f"the model server answered {r.status_code}: {r.text[:500]}")
        meter.feed(r.content)
        meter.done()
        try:
            msg = r.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise ToolFailed("the model server sent an answer that could not be read")
        return msg.get("content") or msg.get("reasoning_content") or ""

    async def usage_tool(args: dict) -> dict:
        days = args.get("days")
        import asyncio
        out = await asyncio.to_thread(usage.summary, days if isinstance(days, int) and 1 <= days <= 400 else 7)
        out.pop("pairs", None)
        return out

    async def load_model(args: dict) -> dict:
        if not isinstance(args.get("model"), str) or not args["model"]:
            raise ToolFailed("model is required")
        wait = routing.autoload()["timeout"]
        return await deck("POST", "/api/internal/load",
                          {"model": args["model"], "manual": True, "evict": bool(args.get("make_room")),
                           "recent": px._last_used}, timeout=wait + 30)

    async def unload_model(args: dict) -> dict:
        if not isinstance(args.get("model"), str) or not args["model"]:
            raise ToolFailed("model is required")
        return await deck("POST", "/api/internal/unload",
                          {"model": args.get("model"), "force": bool(args.get("force"))})

    run = {"list_models": list_models, "ask_model": ask_model, "usage": usage_tool,
           "load_model": load_model, "unload_model": unload_model}

    async def answer(msg) -> dict | None:
        """One JSON-RPC message in, its reply out (None for a notification)."""
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                    "error": {"code": -32600, "message": "not a JSON-RPC 2.0 request"}}
        if "id" not in msg:
            return None
        ok = lambda result: {"jsonrpc": "2.0", "id": msg["id"], "result": result}
        method, params = msg["method"], msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            return ok({"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                       "capabilities": {"tools": {}},
                       "serverInfo": {"name": "neuraldeck", "title": "NeuralDeck", "version": __version__},
                       "instructions": "Local models on this machine. list_models first; ask_model to "
                                       "hand one a prompt."})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": [{k: v for k, v in t.items() if k != "manage"} for t in TOOLS
                                 if manage_on() or not t.get("manage")]})
        if method == "tools/call":
            tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
            if tool is None or (tool.get("manage") and not manage_on()):
                return {"jsonrpc": "2.0", "id": msg["id"], "error": {
                    "code": -32602, "message": f"unknown tool '{params.get('name')}'"
                    + (" (loading and stopping models over MCP is switched off in Settings → Routing)"
                       if tool else "")}}
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                out = await run[tool["name"]](args)
                text = out if isinstance(out, str) else json.dumps(out, indent=1)
                print(f"[mcp] {tool['name']} by {usage.caller.get()}", flush=True)
                return ok({"content": [{"type": "text", "text": text}], "isError": False})
            except ToolFailed as e:
                return ok({"content": [{"type": "text", "text": str(e)}], "isError": True})
        return {"jsonrpc": "2.0", "id": msg["id"],
                "error": {"code": -32601, "message": f"method '{method}' is not supported"}}

    @app.post("/mcp")
    async def mcp(request: Request):
        try:
            body = await request.json()
        except HTTPException:
            raise
        except Exception:
            return JSONResponse({"jsonrpc": "2.0", "id": None,
                                 "error": {"code": -32700, "message": "the body is not JSON"}}, status_code=400)
        if isinstance(body, list):
            replies = [r for r in [await answer(m) for m in body[:32]] if r is not None]
            return JSONResponse(replies) if replies else Response(status_code=202)
        reply = await answer(body)
        return JSONResponse(reply) if reply is not None else Response(status_code=202)

    @app.api_route("/mcp", methods=["GET", "DELETE"], include_in_schema=False)
    async def mcp_no_stream():
        # no server-sent stream and no session to end
        return Response(status_code=405, headers={"Allow": "POST"})


class _Bare:
    """Stands in for a request where a tool calls a model itself: nothing
    of the MCP client's own headers is passed on."""
    headers: dict = {}
