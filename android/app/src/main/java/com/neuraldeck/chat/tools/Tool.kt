package com.neuraldeck.chat.tools

import android.app.Application
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.data.db.AppDatabase
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.net.LlamaApi
import com.neuraldeck.chat.net.ModelInfo
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject

/** What a tool hands back to the model. */
data class ToolResult(val content: String, val isError: Boolean = false) {
    companion object {
        fun error(msg: String) = ToolResult(msg, true)
    }
}

/** Everything a tool may need while it runs. */
class ToolContext(
    val app: Application,
    val settings: Settings,
    val db: AppDatabase,
    val api: LlamaApi,
    val model: ModelInfo?,
    /** Asks the user for Android runtime permissions; true when all were granted. */
    val requestPermissions: suspend (List<String>) -> Boolean,
    val toast: (String) -> Unit,
    /** The deck's dashboard API, for the tools that run there. */
    val deck: DeckApi,
    /** The conversation the call belongs to, if any. */
    val conversationId: String? = null,
    /**
     * The latest picture in the conversation, for generate_image's source_image:
     * "attached" (one the user sent, as a data URL), "generated" (one a tool
     * made, as its /api/generated/ URL) or "last" (whichever is newer).
     */
    val lastImage: suspend (which: String) -> String? = { null },
)

/**
 * A function the model may call. Built-in tools subclass this; MCP and
 * llama-server tools wrap remote definitions. `key` identifies the tool in
 * settings (policy overrides), `name` is what the model sees.
 */
abstract class Tool {
    abstract val name: String
    abstract val description: String
    abstract val parameters: JsonObject
    /** Settings group label: "Web", "Device", an MCP server's name… */
    abstract val group: String
    open val key: String get() = "builtin:$name"
    /** Off, ask every time, or allow silently, until the user overrides it. */
    open val defaultPolicy: ToolPolicy = ToolPolicy.ASK
    /** Android runtime permissions the tool needs; requested on first use. */
    open val permissions: List<String> = emptyList()
    /** True when any one of `permissions` suffices (approximate or precise location). */
    open val anyPermission: Boolean = false
    /** How long one run may take before the call is abandoned. */
    open val timeoutMs: Long = 600_000L

    abstract suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult

    /** The OpenAI-style definition sent in the request's `tools` array. */
    fun definition(): JsonObject = buildJsonObject {
        put("type", "function")
        putJsonObject("function") {
            put("name", name)
            put("description", description)
            put("parameters", parameters)
        }
    }
}

// ── small helpers for building JSON Schemas and reading arguments ─────────

/** `{"type":"object","properties":{...},"required":[...]}` from (name, type, description) triples. */
fun schema(vararg props: Prop, required: List<String> = emptyList()): JsonObject = buildJsonObject {
    put("type", "object")
    putJsonObject("properties") {
        for (p in props) putJsonObject(p.name) {
            put("type", p.type)
            put("description", p.description)
            if (p.enum != null) putJsonArray("enum") { for (e in p.enum) add(JsonPrimitive(e)) }
            if (p.type == "array") putJsonObject("items") { put("type", p.items) }
        }
    }
    if (required.isNotEmpty()) putJsonArray("required") { for (r in required) add(JsonPrimitive(r)) }
}

class Prop(val name: String, val type: String, val description: String, val enum: List<String>? = null, val items: String = "string")

fun str(name: String, desc: String, enum: List<String>? = null) = Prop(name, "string", desc, enum)
fun num(name: String, desc: String) = Prop(name, "number", desc)
fun int(name: String, desc: String) = Prop(name, "integer", desc)
fun bool(name: String, desc: String) = Prop(name, "boolean", desc)
fun strList(name: String, desc: String) = Prop(name, "array", desc, items = "string")

fun JsonObject.string(name: String): String? = (this[name] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
fun JsonObject.double(name: String): Double? = (this[name] as? JsonPrimitive)?.let { it.doubleOrNull ?: it.contentOrNull?.toDoubleOrNull() }
fun JsonObject.int(name: String): Int? = (this[name] as? JsonPrimitive)?.let { it.intOrNull ?: it.doubleOrNull?.toInt() ?: it.contentOrNull?.toIntOrNull() }
fun JsonObject.bool(name: String): Boolean? = (this[name] as? JsonPrimitive)?.let { it.booleanOrNull ?: it.contentOrNull?.lowercase()?.let { s -> s == "true" || s == "yes" } }
fun JsonObject.stringList(name: String): List<String> = when (val v = this[name]) {
    is JsonArray -> v.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
    is JsonPrimitive -> v.contentOrNull?.split(',')?.map { it.trim() }?.filter { it.isNotEmpty() } ?: emptyList()
    else -> emptyList()
}

/** Clip a tool result so one call cannot flood the context. */
fun clip(s: String, max: Int = 12_000): String = if (s.length <= max) s else s.take(max) + "\n[truncated, ${s.length - max} more characters]"
