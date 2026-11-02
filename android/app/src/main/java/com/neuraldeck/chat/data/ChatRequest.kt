package com.neuraldeck.chat.data

import com.neuraldeck.chat.data.db.Attachment
import com.neuraldeck.chat.data.db.MessageEntity
import com.neuraldeck.chat.data.db.ToolCall
import com.neuraldeck.chat.net.ModelInfo
import com.neuraldeck.chat.util.Images
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import java.io.File

/**
 * Builds /v1/chat/completions bodies the way the llama.cpp web UI does:
 * system message first, image parts for vision models (text fallback for
 * blind ones), reasoning_content echoed back unless excluded, sampling and
 * penalty parameters only when set, custom JSON merged last.
 */
object ChatRequest {
    val json = Json { ignoreUnknownKeys = true; encodeDefaults = false }

    fun attachments(m: MessageEntity): List<Attachment> =
        runCatching { json.decodeFromString<List<Attachment>>(m.attachmentsJson) }.getOrDefault(emptyList())

    /** Splits an inline <think>…</think> block from content the server did not separate. */
    fun splitThink(content: String): Pair<String, String> {
        // only a block the reply opens with: a tag quoted later, say in a code fence, is part of the answer
        val open = content.indexOfFirst { !it.isWhitespace() }
        if (open < 0 || !content.startsWith("<think>", open)) return content to ""
        val close = content.indexOf("</think>", open)
        val think = if (close < 0) content.substring(open + 7) else content.substring(open + 7, close)
        val rest = if (close < 0) content.substring(0, open) else content.substring(0, open) + content.substring(close + 8)
        return rest.trim() to think.trim()
    }

    private fun userContent(m: MessageEntity, blind: Boolean, imgTool: Boolean): JsonElement {
        val atts = attachments(m)
        if (atts.isEmpty()) return JsonPrimitive(m.content)
        val parts = ArrayList<JsonObject>()
        if (m.content.isNotBlank()) parts.add(buildJsonObject { put("type", "text"); put("text", m.content) })
        for (a in atts) {
            when (a.kind) {
                "image" -> {
                    val f = File(a.data)
                    if (!blind && f.exists()) parts.add(buildJsonObject {
                        put("type", "image_url"); putJsonObject("image_url") { put("url", Images.dataUrl(f)) }
                    }) else if (blind && imgTool) parts.add(buildJsonObject {
                        // a text-only model can still hand the picture to the image tool, as the deck's chat does
                        put("type", "text"); put("text", "[image “${a.name}” is attached. You cannot see it, but generate_image can restyle it with source_image \"attached\". Its prompt must describe the whole scene in the new style, so if the user has not said what the picture shows, ask them in one line before calling it.]")
                    }) else parts.add(buildJsonObject { put("type", "text"); put("text", "[image “${a.name}” left out: this model has no vision]") })
                }
                "text" -> parts.add(buildJsonObject {
                    put("type", "text"); put("text", "File: ${a.name}\n```\n${a.data}\n```")
                })
            }
        }
        return JsonArray(parts)
    }

    fun toolCalls(m: MessageEntity): List<ToolCall> =
        runCatching { json.decodeFromString<List<ToolCall>>(m.toolCallsJson) }.getOrDefault(emptyList())

    /** The system message: the user's text, plus the date and remembered facts when enabled. */
    fun systemText(settings: Settings, memories: List<String>, hasTools: Boolean): String {
        val sb = StringBuilder(settings.systemMessage.trim())
        settings.aboutMe()?.let { about ->
            if (sb.isNotEmpty()) sb.append("\n\n")
            sb.append(about)
        }
        if (settings.injectDateTime) {
            if (sb.isNotEmpty()) sb.append("\n\n")
            sb.append("Today's date: ").append(com.neuraldeck.chat.tools.DateTimeTool.brief()).append('.')
            if (hasTools) sb.append(" Use the get_current_datetime tool when you need the current time.")
        }
        if (settings.useMemories && memories.isNotEmpty()) {
            if (sb.isNotEmpty()) sb.append("\n\n")
            sb.append("Things you remember about the user from earlier conversations:\n")
            for (m in memories) sb.append("- ").append(m).append('\n')
        }
        if (hasTools && settings.systemMessage.isBlank()) {
            if (sb.isNotEmpty()) sb.append("\n\n")
            sb.append("You are a helpful assistant on the user's phone. Use the available tools when they would make the answer more accurate or complete (current information, calculations, the user's device, calendar or memory, files, pictures); otherwise answer directly. When a tool returns markdown for an image or a file link, put that markdown in your reply so the user sees it.")
        }
        return sb.toString().trim()
    }

    fun apiMessages(msgs: List<MessageEntity>, settings: Settings, blind: Boolean, system: String = settings.systemMessage.trim(),
                    imgTool: Boolean = false): JsonArray = buildJsonArray {
        if (system.isNotEmpty()) add(buildJsonObject { put("role", "system"); put("content", system) })
        for ((i, m) in msgs.withIndex()) {
            if (m.role == "user") {
                add(buildJsonObject { put("role", "user"); put("content", userContent(m, blind, imgTool)) })
                continue
            }
            val (content, inlineThink) = splitThink(m.content)
            val think = (m.think + inlineThink).trim()
            val calls = toolCalls(m)
            val last = i == msgs.lastIndex
            if (content.isEmpty() && calls.isEmpty() && (think.isEmpty() || settings.excludeReasoningFromContext || !last)) continue
            add(buildJsonObject {
                put("role", "assistant"); put("content", content)
                if (think.isNotEmpty() && !settings.excludeReasoningFromContext) put("reasoning_content", think)
                if (calls.isNotEmpty()) put("tool_calls", buildJsonArray {
                    for (t in calls) add(buildJsonObject {
                        put("id", t.id); put("type", "function")
                        putJsonObject("function") { put("name", t.name); put("arguments", t.args.ifBlank { "{}" }) }
                    })
                })
            })
            for (t in calls) add(buildJsonObject {
                put("role", "tool"); put("tool_call_id", t.id); put("content", t.result ?: "(no result)")
            })
        }
    }

    fun body(model: ModelInfo, msgs: List<MessageEntity>, s: Settings, cont: Boolean = false, stream: Boolean = true,
             tools: JsonArray? = null, memories: List<String> = emptyList()): JsonObject {
        val llama = model.kind == "llama.cpp"
        val blind = !(model.caps?.vision ?: false)
        val hasTools = tools != null && tools.isNotEmpty()
        val imgTool = blind && hasTools && tools!!.any { ((it as? JsonObject)?.get("function") as? JsonObject)?.get("name")?.let { n -> (n as? JsonPrimitive)?.content } == "generate_image" }
        val base = buildJsonObject {
            put("model", model.id)
            put("messages", apiMessages(msgs, s, blind, systemText(s, memories, hasTools), imgTool))
            if (hasTools) put("tools", tools!!)
            put("stream", stream)
            if (stream) {
                put("return_progress", true)
                put("timings_per_token", true)
                putJsonObject("stream_options") { put("include_usage", true) }
            }
            if (llama) put("reasoning_format", if (s.disableReasoningParsing) "none" else "auto")
            if (s.reasoningEffort != Effort.DEFAULT) {
                val on = s.reasoningEffort != Effort.OFF
                putJsonObject("chat_template_kwargs") { put("enable_thinking", on) }
                if (llama && on) s.reasoningEffort.budget?.let { put("thinking_budget_tokens", it) }
            }
            s.temperature?.let { put("temperature", it) }
            s.dynatempRange?.let { put("dynatemp_range", it) }
            s.dynatempExponent?.let { put("dynatemp_exponent", it) }
            s.topK?.let { put("top_k", it) }
            s.topP?.let { put("top_p", it) }
            s.minP?.let { put("min_p", it) }
            s.xtcProbability?.let { put("xtc_probability", it) }
            s.xtcThreshold?.let { put("xtc_threshold", it) }
            s.typP?.let { put("typical_p", it) }
            s.maxTokens?.let { put("max_tokens", if (it == 0) -1 else it) }
            if (s.samplers.isNotBlank()) put("samplers", JsonArray(s.samplers.split(';').map { it.trim() }.filter { it.isNotEmpty() }.map(::JsonPrimitive)))
            s.repeatLastN?.let { put("repeat_last_n", it) }
            s.repeatPenalty?.let { put("repeat_penalty", it) }
            s.presencePenalty?.let { put("presence_penalty", it) }
            s.frequencyPenalty?.let { put("frequency_penalty", it) }
            s.dryMultiplier?.let { put("dry_multiplier", it) }
            s.dryBase?.let { put("dry_base", it) }
            s.dryAllowedLength?.let { put("dry_allowed_length", it) }
            s.dryPenaltyLastN?.let { put("dry_penalty_last_n", it) }
            if (s.backendSampling) put("backend_sampling", true)
            if (cont) { put("continue_final_message", true); put("add_generation_prompt", false) }
        }
        val custom = s.customJson.trim()
        if (custom.isEmpty()) return base
        val extra = runCatching { json.parseToJsonElement(custom) as? JsonObject }.getOrNull() ?: return base
        return JsonObject(base + extra)
    }

    /** Title generation body: a short, non-streaming, thinking-off request. */
    fun titleBody(model: ModelInfo, prompt: String, maxTokens: Int = 32): JsonObject = buildJsonObject {
        put("model", model.id)
        put("messages", buildJsonArray { add(buildJsonObject { put("role", "user"); put("content", prompt) }) })
        put("stream", false)
        put("max_tokens", maxTokens)
        put("temperature", 0.3)
        if (model.kind == "llama.cpp") put("reasoning_format", "auto")
        putJsonObject("chat_template_kwargs") { put("enable_thinking", false) }
    }

    fun firstLineTitle(text: String, useFirstLine: Boolean): String {
        val src = if (useFirstLine) text.lines().firstOrNull { it.isNotBlank() } ?: text else text.replace('\n', ' ')
        val t = src.trim().replace(Regex("\\s+"), " ")
        return if (t.length > 60) t.take(57).trimEnd() + "…" else t.ifEmpty { "New chat" }
    }
}
