package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.McpServer
import kotlinx.coroutines.Job
import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** A connected MCP server as the Settings screen shows it. */
data class McpState(
    val status: String,               // connecting, ok, error
    val tools: List<McpToolDef> = emptyList(),
    val error: String? = null,
    val serverName: String? = null,
    val sessionId: String? = null,
)

data class McpToolDef(val name: String, val description: String, val inputSchema: JsonObject)

/**
 * Model Context Protocol over Streamable HTTP: JSON-RPC by POST, replies as
 * JSON or as an SSE stream, a session id header after initialize. The same
 * flow as the web UI, minus the CORS relay a native app does not need.
 */
class McpManager {
    private val json = Json { ignoreUnknownKeys = true }
    private val client = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(0, TimeUnit.SECONDS).build()
    private val seq = AtomicInteger(0)

    private val _states = MutableStateFlow<Map<String, McpState>>(emptyMap())
    val states: StateFlow<Map<String, McpState>> = _states.asStateFlow()

    private fun set(id: String, st: McpState) { _states.value = _states.value + (id to st) }
    fun forget(id: String) { _states.value = _states.value - id }

    fun displayName(s: McpServer): String = _states.value[s.id]?.serverName ?: s.name.ifBlank { runCatching { java.net.URL(s.url).host }.getOrDefault(s.url) }

    /** Connect (or reconnect) and list the server's tools. */
    suspend fun connect(s: McpServer) = withContext(Dispatchers.IO) {
        val prev = _states.value[s.id]
        set(s.id, McpState("connecting", prev?.tools ?: emptyList()))
        try {
            var sid: String? = null
            val (init, initSid) = rpc(s, null, "initialize", buildJsonObject {
                put("protocolVersion", "2025-06-18"); putJsonObject("capabilities") {}
                putJsonObject("clientInfo") { put("name", "NeuralDeck Android"); put("version", "0.1") }
            }, 20_000)
            sid = initSid
            val name = (init["serverInfo"] as? JsonObject)?.get("name")?.jsonPrimitive?.contentOrNull
            runCatching { notify(s, sid, "notifications/initialized") }
            val tools = ArrayList<McpToolDef>()
            var cursor: String? = null
            do {
                val (r, _) = rpc(s, sid, "tools/list", buildJsonObject { if (cursor != null) put("cursor", cursor) }, 20_000)
                (r["tools"] as? JsonArray)?.forEach { t ->
                    val o = t as? JsonObject ?: return@forEach
                    tools.add(McpToolDef(o["name"]?.jsonPrimitive?.contentOrNull ?: return@forEach, o["description"]?.jsonPrimitive?.contentOrNull ?: "",
                        (o["inputSchema"] as? JsonObject) ?: buildJsonObject { put("type", "object"); putJsonObject("properties") {} }))
                }
                cursor = r["nextCursor"]?.jsonPrimitive?.contentOrNull
            } while (cursor != null)
            set(s.id, McpState("ok", tools, serverName = name, sessionId = sid))
        } catch (e: Exception) {
            set(s.id, McpState("error", prev?.tools ?: emptyList(), error = e.message ?: e.javaClass.simpleName))
        }
    }

    suspend fun call(s: McpServer, tool: String, args: JsonObject, timeoutMs: Long): ToolResult = withContext(Dispatchers.IO) {
        var sid = _states.value[s.id]?.sessionId
        val params = buildJsonObject { put("name", tool); put("arguments", args) }
        val (res, _) = try {
            rpc(s, sid, "tools/call", params, timeoutMs)
        } catch (e: SessionExpired) {
            connect(s); sid = _states.value[s.id]?.sessionId
            rpc(s, sid, "tools/call", params, timeoutMs)
        }
        val parts = (res["content"] as? JsonArray).orEmpty().mapNotNull { p ->
            val o = p as? JsonObject ?: return@mapNotNull null
            when (o["type"]?.jsonPrimitive?.contentOrNull) {
                "text" -> o["text"]?.jsonPrimitive?.contentOrNull
                "image" -> "[image ${o["mimeType"]?.jsonPrimitive?.contentOrNull ?: ""}]"
                "resource" -> (o["resource"] as? JsonObject)?.get("text")?.jsonPrimitive?.contentOrNull ?: "[resource]"
                else -> o.toString()
            }
        }
        val text = parts.joinToString("\n").ifEmpty { res["structuredContent"]?.toString() ?: "(no result)" }
        ToolResult(clip(text), isError = (res["isError"] as? JsonPrimitive)?.contentOrNull == "true")
    }

    private class SessionExpired : IOException("MCP session expired")

    private fun headers(s: McpServer, sid: String?): Map<String, String> {
        val h = LinkedHashMap<String, String>()
        h["Content-Type"] = "application/json"; h["Accept"] = "application/json, text/event-stream"
        h["MCP-Protocol-Version"] = "2025-06-18"
        if (sid != null) h["Mcp-Session-Id"] = sid
        if (s.headers.isNotBlank()) runCatching { json.parseToJsonElement(s.headers).jsonObject }.getOrNull()?.forEach { (k, v) ->
            (v as? JsonPrimitive)?.contentOrNull?.let { h[k] = it }
        }
        return h
    }

    private suspend fun notify(s: McpServer, sid: String?, method: String) {
        val body = buildJsonObject { put("jsonrpc", "2.0"); put("method", method) }
        val rb = Request.Builder().url(s.url).post(body.toString().toRequestBody(JSON_MEDIA))
        headers(s, sid).forEach { (k, v) -> rb.header(k, v) }
        client.newCall(rb.build()).execute().close()
    }

    /** Sends one request and returns (result, sessionId). */
    private suspend fun rpc(s: McpServer, sid: String?, method: String, params: JsonObject, timeoutMs: Long): Pair<JsonObject, String?> = withTimeout(timeoutMs) {
        val id = seq.incrementAndGet()
        val body = buildJsonObject { put("jsonrpc", "2.0"); put("id", id); put("method", method); put("params", params) }
        val rb = Request.Builder().url(s.url).post(body.toString().toRequestBody(JSON_MEDIA))
        headers(s, sid).forEach { (k, v) -> rb.header(k, v) }
        val call = client.newCall(rb.build())
        // a blocking read never notices the timeout cancelling this coroutine; cancelling the call frees the thread
        val onCancel = coroutineContext[Job]?.invokeOnCompletion { if (it != null) call.cancel() }
        try { call.execute().use { r ->
            if (r.code == 404 && sid != null && method != "initialize") throw SessionExpired()
            if (!r.isSuccessful) throw IOException("MCP server answered HTTP ${r.code}: ${r.body?.string()?.take(200)}")
            val newSid = r.header("Mcp-Session-Id") ?: sid
            val ctype = r.header("Content-Type") ?: ""
            val msg: JsonObject? = if (ctype.contains("text/event-stream")) {
                // read events until the reply with our id shows up
                val src = r.body!!.source()
                var found: JsonObject? = null
                val data = StringBuilder()
                while (found == null) {
                    val line = src.readUtf8Line() ?: break
                    when {
                        line.startsWith("data:") -> data.append(line.substring(5).trim())
                        line.isEmpty() && data.isNotEmpty() -> {
                            val j = runCatching { json.parseToJsonElement(data.toString()) as? JsonObject }.getOrNull()
                            data.setLength(0)
                            if (j != null && j["id"]?.jsonPrimitive?.contentOrNull == id.toString()) found = j
                        }
                    }
                }
                found
            } else json.parseToJsonElement(r.body!!.string()) as? JsonObject
            if (msg == null) throw IOException("the MCP server sent no reply")
            (msg["error"] as? JsonObject)?.let { e -> throw IOException(e["message"]?.jsonPrimitive?.contentOrNull ?: "MCP error ${e["code"]}") }
            val result = msg["result"]
            ((result as? JsonObject) ?: buildJsonObject {}) to newSid
        } } finally { onCancel?.dispose() }
    }

    companion object { private val JSON_MEDIA = "application/json".toMediaType() }
}

/** One MCP tool as the model sees it. */
class McpTool(private val server: McpServer, private val def: McpToolDef, private val mgr: McpManager, private val groupLabel: String) : Tool() {
    override val name = def.name
    override val description = def.description
    override val parameters = def.inputSchema
    override val group = groupLabel
    override val key = "mcp:${server.id}:${def.name}"
    override val defaultPolicy = ToolPolicy.ASK

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult =
        try { mgr.call(server, def.name, args, ctx.settings.mcpTimeoutSeconds.coerceAtLeast(5) * 1000L) }
        catch (e: kotlinx.coroutines.TimeoutCancellationException) { ToolResult.error("MCP call timed out after ${ctx.settings.mcpTimeoutSeconds} s") }
        catch (e: Exception) { ToolResult.error(e.message ?: e.javaClass.simpleName) }
}

internal fun JsonElement?.orEmptyArray(): JsonArray = this as? JsonArray ?: JsonArray(emptyList())
internal fun JsonArray?.orEmpty(): List<JsonElement> = this ?: emptyList()
internal val JsonElement?.isNullish get() = this == null || this is JsonNull
