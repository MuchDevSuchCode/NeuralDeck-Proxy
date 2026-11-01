package com.neuraldeck.chat.net

import kotlinx.coroutines.Dispatchers
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.coroutineContext

/** One parsed event from a streamed chat completion. */
sealed interface StreamEvent {
    data class Think(val delta: String) : StreamEvent
    data class Text(val delta: String) : StreamEvent
    data class Progress(val fraction: Float) : StreamEvent
    data class Timings(val promptN: Int?, val predictedN: Int?, val promptPerSec: Double?, val predictedPerSec: Double?) : StreamEvent
    data class Usage(val promptTokens: Int?, val completionTokens: Int?) : StreamEvent
    data class Finish(val reason: String) : StreamEvent
    data class Served(val model: String) : StreamEvent
    data class Error(val message: String) : StreamEvent
    /** The tool calls accumulated so far (delta fragments joined by index), re-sent as they grow. */
    data class ToolCalls(val calls: List<PartialToolCall>) : StreamEvent
}

data class PartialToolCall(val id: String, val name: String, val args: String)

class ApiException(val status: Int, message: String) : IOException(message)

/**
 * The proxy speaks llama-server's OpenAI-compatible API. Everything here
 * goes straight to it: no CORS in a native app, so no deck relay is needed.
 */
class LlamaApi {
    private val json = Json { ignoreUnknownKeys = true }
    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(600, TimeUnit.SECONDS)
        .writeTimeout(60, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    private fun req(base: String, path: String, apiKey: String): Request.Builder {
        val b = Request.Builder().url("$base$path")
        if (apiKey.isNotBlank()) b.header("Authorization", "Bearer $apiKey")
        return b
    }

    private fun errorText(body: String?, fallback: String): String {
        if (body.isNullOrBlank()) return fallback
        return try {
            val j = json.parseToJsonElement(body)
            errText(j, fallback)
        } catch (_: Exception) {
            body.trim().take(300).ifEmpty { fallback }
        }
    }

    /** OpenAI {"error":{"message"}}, FastAPI {"detail"}, or a bare string. */
    private fun errText(j: JsonElement, fallback: String): String {
        val o = j as? JsonObject ?: return (j as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull ?: fallback
        (o["error"] as? JsonObject)?.get("message")?.jsonPrimitive?.contentOrNull?.let { return it }
        o["error"]?.jsonPrimitive?.contentOrNull?.let { return it }
        o["detail"]?.let { d -> (d as? kotlinx.serialization.json.JsonPrimitive)?.contentOrNull?.let { return it } ?: return d.toString() }
        o["message"]?.jsonPrimitive?.contentOrNull?.let { return it }
        return fallback
    }

    private fun Response.failIfBad(): Response {
        if (isSuccessful) return this
        val text = body?.string()
        close()
        throw ApiException(code, errorText(text, "HTTP $code"))
    }

    suspend fun health(base: String, apiKey: String): JsonObject = withContext(Dispatchers.IO) {
        client.newCall(req(base, "/health", apiKey).get().build()).execute().failIfBad().use {
            json.parseToJsonElement(it.body!!.string()).jsonObject
        }
    }

    /** The speech backend's voices through the proxy, by name. */
    suspend fun voices(base: String, apiKey: String): List<String> = withContext(Dispatchers.IO) {
        client.newCall(req(base, "/v1/audio/voices", apiKey).get().build()).execute().failIfBad().use { r ->
            val o = json.parseToJsonElement(r.body!!.string())
            val arr = (o as? JsonObject)?.get("voices") as? JsonArray ?: o as? JsonArray ?: JsonArray(emptyList())
            arr.mapNotNull { v ->
                (v as? JsonPrimitive)?.contentOrNull
                    ?: (v as? JsonObject)?.let { it["name"]?.jsonPrimitive?.contentOrNull ?: it["id"]?.jsonPrimitive?.contentOrNull }
            }.filter { it.isNotBlank() }.distinct()
        }
    }

    /**
     * One clip from the speech backend: the audio and its content type, or
     * null when the proxy has no backend to relay to.
     */
    suspend fun speech(base: String, apiKey: String, text: String, voice: String?, speed: Float): Pair<ByteArray, String>? = withContext(Dispatchers.IO) {
        val body = buildJsonObject {
            put("input", text); put("response_format", "mp3")
            if (voice != null) put("voice", voice)
            if (speed != 1f) put("speed", speed.toDouble())
        }
        val rb = req(base, "/v1/audio/speech", apiKey).post(body.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
        try {
            client.newCall(rb.build()).execute().failIfBad().use { r -> r.body!!.bytes() to (r.header("Content-Type") ?: "audio/mpeg") }
        } catch (e: ApiException) {
            if (e.status == 502 || e.status == 503 || e.status == 404) null else throw e
        }
    }

    suspend fun listModels(base: String, apiKey: String): List<ModelInfo> = withContext(Dispatchers.IO) {
        client.newCall(req(base, "/v1/models", apiKey).get().build()).execute().failIfBad().use { r ->
            val body = json.parseToJsonElement(r.body!!.string()).jsonObject
            (body["data"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::parseModel) }
                ?.filter { it.id.isNotEmpty() } ?: emptyList()
        }
    }

    suspend fun props(base: String, apiKey: String, model: String): ModelCaps = withContext(Dispatchers.IO) {
        val url = "$base/props?model=${java.net.URLEncoder.encode(model, "UTF-8")}"
        val rb = Request.Builder().url(url)
        if (apiKey.isNotBlank()) rb.header("Authorization", "Bearer $apiKey")
        client.newCall(rb.get().build()).execute().failIfBad().use { r ->
            parseCaps(json.parseToJsonElement(r.body!!.string()).jsonObject)
        }
    }

    /** A non-streaming completion; returns the assistant text. Used for titles. */
    suspend fun complete(base: String, apiKey: String, body: JsonObject): String = withContext(Dispatchers.IO) {
        val rb = req(base, "/v1/chat/completions", apiKey)
            .post(body.toString().toRequestBody(JSON_MEDIA))
            .build()
        client.newCall(rb).execute().failIfBad().use { r ->
            val j = json.parseToJsonElement(r.body!!.string()).jsonObject
            val msg = j["choices"]?.jsonArray?.firstOrNull()?.jsonObject?.get("message")?.jsonObject
            msg?.get("content")?.jsonPrimitive?.contentOrNull ?: ""
        }
    }

    /**
     * Streams a chat completion as SSE events, exactly as the web UI reads
     * them: `data:` lines joined per event, `event: error` or a bare
     * `error:` line carrying a failure, CRLF normalized. Cancelling the
     * collecting coroutine cancels the HTTP call.
     */
    fun streamChat(base: String, apiKey: String, body: JsonObject): Flow<StreamEvent> = flow {
        val rb = req(base, "/v1/chat/completions", apiKey)
            .header("Accept", "text/event-stream")
            .post(body.toString().toRequestBody(JSON_MEDIA))
            .build()
        val call = client.newCall(rb)
        val ctx = coroutineContext
        val response = try {
            call.execute()
        } catch (e: IOException) {
            throw IOException(friendlyNetError(e, base), e)
        }
        response.use { r ->
            if (!r.isSuccessful) {
                val text = r.body?.string()
                throw ApiException(r.code, errorText(text, "HTTP ${r.code}"))
            }
            val source = r.body!!.source()
            val buf = StringBuilder()
            val calls = ArrayList<ToolAcc>()
            try {
                while (true) {
                    ctx.ensureActive()
                    val line = source.readUtf8Line() ?: break
                    if (line.isEmpty()) {
                        if (buf.isNotEmpty()) { emitAll(parseEvent(buf.toString(), calls)); buf.setLength(0) }
                    } else {
                        buf.append(line.trimEnd('\r')).append('\n')
                    }
                }
                if (buf.isNotEmpty()) emitAll(parseEvent(buf.toString(), calls))
            } catch (e: Exception) {
                call.cancel()
                throw e
            }
        }
    }.flowOn(Dispatchers.IO)

    private suspend fun kotlinx.coroutines.flow.FlowCollector<StreamEvent>.emitAll(events: List<StreamEvent>) {
        for (e in events) emit(e)
    }

    private class ToolAcc(var id: String = "", var name: String = "", val args: StringBuilder = StringBuilder())

    private fun parseEvent(chunk: String, calls: ArrayList<ToolAcc>): List<StreamEvent> {
        var ev = "message"
        val data = ArrayList<String>()
        val out = ArrayList<StreamEvent>()
        for (ln in chunk.split('\n')) {
            when {
                ln.startsWith("event:") -> ev = ln.substring(6).trim()
                ln.startsWith("data:") -> data.add(ln.substring(5).removePrefix(" "))
                ln.startsWith("error:") -> out.add(StreamEvent.Error(ln.substring(6).trim()))
            }
        }
        if (data.isNotEmpty()) out.addAll(handle(ev, data.joinToString("\n"), calls))
        return out
    }

    private fun handle(ev: String, raw: String, calls: ArrayList<ToolAcc>): List<StreamEvent> {
        val d = raw.trim()
        if (d.isEmpty() || d == "[DONE]") return emptyList()
        val j = try { json.parseToJsonElement(d) } catch (_: Exception) {
            return if (ev == "error") listOf(StreamEvent.Error(d)) else emptyList()
        }
        if (ev == "error") return listOf(StreamEvent.Error(errText(j, d)))
        val o = j as? JsonObject ?: return emptyList()
        if (o["error"] != null) return listOf(StreamEvent.Error(errText(o, "stream error")))
        val out = ArrayList<StreamEvent>(4)
        o["model"]?.jsonPrimitive?.contentOrNull?.let { out.add(StreamEvent.Served(it)) }
        (o["timings"] as? JsonObject)?.let { t ->
            out.add(StreamEvent.Timings(
                t["prompt_n"]?.jsonPrimitive?.intOrNull, t["predicted_n"]?.jsonPrimitive?.intOrNull,
                t["prompt_per_second"]?.jsonPrimitive?.doubleOrNull, t["predicted_per_second"]?.jsonPrimitive?.doubleOrNull,
            ))
        }
        (o["usage"] as? JsonObject)?.let { u ->
            out.add(StreamEvent.Usage(u["prompt_tokens"]?.jsonPrimitive?.intOrNull, u["completion_tokens"]?.jsonPrimitive?.intOrNull))
        }
        (o["prompt_progress"] as? JsonObject)?.let { p ->
            val total = p["total"]?.jsonPrimitive?.doubleOrNull ?: 0.0
            val processed = p["processed"]?.jsonPrimitive?.doubleOrNull ?: 0.0
            val cache = p["cache"]?.jsonPrimitive?.doubleOrNull ?: 0.0
            if (total > 0) {
                val span = total - cache
                val f = if (span > 0) ((processed - cache) / span).coerceIn(0.0, 1.0) else processed / total
                if (f < 1) out.add(StreamEvent.Progress(f.toFloat()))
            }
        }
        val choice = (o["choices"] as? JsonArray)?.firstOrNull() as? JsonObject
        val delta = choice?.get("delta") as? JsonObject
        if (delta != null) {
            // llama.cpp says reasoning_content; vLLM says reasoning
            val rc = delta["reasoning_content"]?.jsonPrimitive?.contentOrNull
                ?: delta["reasoning"]?.jsonPrimitive?.contentOrNull
            if (!rc.isNullOrEmpty()) out.add(StreamEvent.Think(rc))
            delta["content"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotEmpty() }?.let { out.add(StreamEvent.Text(it)) }
            // tool_calls arrive as fragments: {index, id?, function:{name?, arguments?}}, joined by index as the web UI does
            (delta["tool_calls"] as? JsonArray)?.forEach { tcEl ->
                val tc = tcEl as? JsonObject ?: return@forEach
                val idx = tc["index"]?.jsonPrimitive?.intOrNull ?: 0
                while (calls.size <= idx) calls.add(ToolAcc())
                val acc = calls[idx]
                tc["id"]?.jsonPrimitive?.contentOrNull?.let { if (it.isNotEmpty()) acc.id = it }
                (tc["function"] as? JsonObject)?.let { f ->
                    f["name"]?.jsonPrimitive?.contentOrNull?.let { if (it.isNotEmpty()) acc.name += it }
                    f["arguments"]?.jsonPrimitive?.contentOrNull?.let { acc.args.append(it) }
                }
                out.add(StreamEvent.ToolCalls(calls.map { PartialToolCall(it.id, it.name, it.args.toString()) }))
            }
        }
        choice?.get("finish_reason")?.jsonPrimitive?.contentOrNull?.let { out.add(StreamEvent.Finish(it)) }
        return out
    }

    companion object {
        private val JSON_MEDIA = "application/json".toMediaType()

        fun friendlyNetError(e: IOException, base: String): String = when (e) {
            is java.net.UnknownHostException -> "Cannot resolve ${base.removePrefix("http://").removePrefix("https://")}. Check the server address in Settings."
            is java.net.ConnectException -> "Cannot connect to $base. Is the proxy running?"
            is java.net.SocketTimeoutException -> "Timed out talking to $base."
            else -> e.message ?: "Network error"
        }
    }
}
