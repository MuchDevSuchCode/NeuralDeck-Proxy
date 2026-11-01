package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

/**
 * llama-server's own tools (web search and fetch when it runs with --tools),
 * listed from GET /tools and run with POST /tools, through the proxy, which
 * routes by model. Absent or disabled servers simply yield no tools.
 */
class LlamaServerTools {
    private val json = Json { ignoreUnknownKeys = true }
    private val client = OkHttpClient.Builder().connectTimeout(8, TimeUnit.SECONDS).readTimeout(600, TimeUnit.SECONDS).build()

    suspend fun list(base: String, apiKey: String): List<Tool> = withContext(Dispatchers.IO) {
        val rb = Request.Builder().url("$base/tools").get()
        if (apiKey.isNotBlank()) rb.header("Authorization", "Bearer $apiKey")
        val body = runCatching { client.newCall(rb.build()).execute().use { if (it.isSuccessful) it.body?.string() else null } }.getOrNull()
            ?: return@withContext emptyList()
        val arr = runCatching { json.parseToJsonElement(body) as? JsonArray }.getOrNull() ?: return@withContext emptyList()
        arr.mapNotNull { el ->
            val o = el as? JsonObject ?: return@mapNotNull null
            val toolName = o["tool"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null
            val fn = (o["definition"] as? JsonObject)?.get("function") as? JsonObject ?: return@mapNotNull null
            ServerTool(toolName, fn["name"]?.jsonPrimitive?.contentOrNull ?: toolName, fn["description"]?.jsonPrimitive?.contentOrNull ?: "",
                fn["parameters"] as? JsonObject ?: buildJsonObject { put("type", "object") }, this@LlamaServerTools)
        }
    }

    suspend fun run(base: String, apiKey: String, tool: String, params: JsonObject, model: String?): ToolResult = withContext(Dispatchers.IO) {
        val body = buildJsonObject { put("tool", tool); put("params", params); if (model != null) put("model", model) }
        val rb = Request.Builder().url("$base/tools").post(body.toString().toRequestBody("application/json".toMediaType()))
        if (apiKey.isNotBlank()) rb.header("Authorization", "Bearer $apiKey")
        try {
            client.newCall(rb.build()).execute().use { r ->
                val text = r.body?.string() ?: ""
                val j = runCatching { json.parseToJsonElement(text) as? JsonObject }.getOrNull()
                    ?: return@withContext if (r.isSuccessful) ToolResult(clip(text)) else ToolResult.error("HTTP ${r.code}")
                j["error"]?.let { e ->
                    val msg = (e as? JsonPrimitive)?.contentOrNull ?: (e as? JsonObject)?.get("message")?.jsonPrimitive?.contentOrNull ?: e.toString()
                    return@withContext ToolResult.error(msg)
                }
                j["plain_text_response"]?.let { return@withContext ToolResult(clip(it.jsonPrimitive.contentOrNull ?: it.toString())) }
                ToolResult(clip(j.toString()))
            }
        } catch (e: Exception) { ToolResult.error(e.message ?: e.javaClass.simpleName) }
    }
}

class ServerTool(private val toolId: String, override val name: String, override val description: String, override val parameters: JsonObject,
                 private val owner: LlamaServerTools) : Tool() {
    override val group = "llama-server built-in"
    override val key = "builtin-server:$toolId"
    override val defaultPolicy = ToolPolicy.ALLOW
    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult =
        owner.run(ctx.settings.baseUrl, ctx.settings.apiKey, toolId, args, ctx.model?.id)
}
