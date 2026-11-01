package com.neuraldeck.chat.net

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

/** A served model as /v1/models lists it, plus what /props said about it. */
data class ModelInfo(
    val id: String,
    val ctx: Int? = null,
    val ctxTrain: Int? = null,
    val ftype: String? = null,
    val sizeBytes: Long? = null,
    val nParams: Long? = null,
    val port: Int? = null,
    val kind: String = "llama.cpp",
    val caps: ModelCaps? = null,
) {
    /** "Qwen3.8-27B-Humanlike-Chat-Q4_K_M" -> ("Qwen3.8-27B-Humanlike-Chat", "Q4_K_M"). */
    val displayName: String get() = parseName(id).first
    val quant: String? get() = parseName(id).second ?: ftype?.let { ftypeToQuant(it) }

    companion object {
        private val QUANT = Regex("""[-_.:]((?:I?Q\d(?:_[A-Z0-9]+)*)|F16|BF16|F32|MXFP4|NVFP4)(?:\.gguf)?$""", RegexOption.IGNORE_CASE)

        fun parseName(id: String): Pair<String, String?> {
            val base = id.substringAfterLast('/').removeSuffix(".gguf")
                .replace(Regex("""[-_.]GGUF$""", RegexOption.IGNORE_CASE), "")
            val m = QUANT.find(base) ?: return base to null
            return base.substring(0, m.range.first) to m.groupValues[1].uppercase()
        }

        fun ftypeToQuant(ftype: String): String? =
            Regex("""^(I?Q\d\w*|F16|BF16|F32)""").find(ftype.trim())?.value?.replace(" ", "")?.uppercase()
    }
}

/** Capabilities read from /props?model=, as the web UI reads them. */
data class ModelCaps(
    val vision: Boolean = false,
    val audio: Boolean = false,
    val video: Boolean = false,
    val tools: Boolean = false,
    val reasoning: Boolean = false,
    val ctx: Int? = null,
    val build: String = "",
    val backend: String = "llama.cpp",
    /** The server's default sampling parameters, shown as placeholders in Settings. */
    val defaults: Map<String, String> = emptyMap(),
)

private val THINK_KW = listOf("enable_thinking", "reasoning_effort", "thinking_budget")
private val THINK_IF = listOf(
    Regex("""\{%-?\s*if\s+\(?\s*\w*enable[\s_]+\w*(thinking|think|reasoning)""", RegexOption.IGNORE_CASE),
    Regex("""\{%-?\s*if\s+\w*(thinking|reasoning)\s*(is not|==|!=)""", RegexOption.IGNORE_CASE),
    Regex("""\{%-?\s*if\s+not\s+\w*enable""", RegexOption.IGNORE_CASE),
    Regex("""\{%-?\s*if\s+ns\.enable_thinking""", RegexOption.IGNORE_CASE),
)
private val THINK_TAGS = listOf(
    "<think>" to "</think>", "<|channel>thought" to "<|channel|>", "<|think|>" to "</|think|>",
    "<seed:think|>" to "</seed:think|>", "<think></think>" to null,
)

/** The server has no supports-thinking flag; the web UI reads the chat template. */
fun templateThinks(t: String?): Boolean {
    if (t.isNullOrEmpty()) return false
    if (THINK_KW.any { k ->
            Regex("""(\{\{[^{}]*\b$k\b[^{}]*\}\}|\{%[^{}]*\b$k\b[^{}]*%\})""", RegexOption.IGNORE_CASE).containsMatchIn(t)
        }) return true
    if (THINK_IF.any { it.containsMatchIn(t) }) return true
    return THINK_TAGS.any { (s, e) -> t.contains(s) && (e == null || t.contains(e)) }
}

fun parseCaps(p: JsonObject): ModelCaps {
    val mod = p["modalities"] as? JsonObject
    val tcaps = p["chat_template_caps"] as? JsonObject
    val gen = p["default_generation_settings"] as? JsonObject
    val params = gen?.get("params") as? JsonObject
    fun b(o: JsonObject?, k: String) = o?.get(k)?.jsonPrimitive?.booleanOrNull ?: false
    // samplers and lora are arrays; only scalar defaults are useful as placeholders
    val defaults = params?.entries?.mapNotNull { (k, v) ->
        (v as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull?.let { k to it }
    }?.toMap() ?: emptyMap()
    return ModelCaps(
        vision = b(mod, "vision"), audio = b(mod, "audio"), video = b(mod, "video"),
        tools = b(tcaps, "supports_tools") || b(tcaps, "supports_tool_calls"),
        reasoning = templateThinks(p["chat_template"]?.jsonPrimitive?.contentOrNull),
        ctx = gen?.get("n_ctx")?.jsonPrimitive?.intOrNull,
        build = p["build_info"]?.jsonPrimitive?.contentOrNull ?: "",
        backend = p["backend"]?.jsonPrimitive?.contentOrNull ?: "llama.cpp",
        defaults = defaults,
    )
}

fun parseModel(m: JsonObject): ModelInfo {
    val meta = m["meta"] as? JsonObject
    return ModelInfo(
        id = m["id"]?.jsonPrimitive?.contentOrNull ?: return ModelInfo(""),
        ctx = meta?.get("n_ctx")?.jsonPrimitive?.intOrNull,
        ctxTrain = meta?.get("n_ctx_train")?.jsonPrimitive?.intOrNull,
        ftype = meta?.get("ftype")?.jsonPrimitive?.contentOrNull,
        sizeBytes = meta?.get("size")?.jsonPrimitive?.longOrNull,
        nParams = meta?.get("n_params")?.jsonPrimitive?.longOrNull,
        port = m["port"]?.jsonPrimitive?.intOrNull,
        kind = m["owned_by"]?.jsonPrimitive?.contentOrNull?.let { if (it.contains("vllm")) "vllm" else "llama.cpp" } ?: "llama.cpp",
    )
}

fun humanParams(n: Long?): String? = n?.let {
    when {
        it >= 1_000_000_000 -> String.format("%.0fB", it / 1e9)
        it >= 1_000_000 -> String.format("%.0fM", it / 1e6)
        else -> it.toString()
    }
}

fun humanCtx(n: Int?): String? = n?.let { if (it >= 1024) "${it / 1024}K" else it.toString() }

fun humanBytes(n: Long?): String? = n?.let {
    when {
        it >= 1L shl 30 -> String.format("%.1f GB", it / (1024.0 * 1024 * 1024))
        it >= 1L shl 20 -> String.format("%.0f MB", it / (1024.0 * 1024))
        else -> "$it B"
    }
}

val JsonObject.objOrNull: JsonObject? get() = this
fun JsonObject.obj(k: String): JsonObject? = (this[k] as? JsonObject)?.jsonObject
