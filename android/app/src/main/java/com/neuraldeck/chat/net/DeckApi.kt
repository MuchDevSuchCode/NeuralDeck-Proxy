package com.neuraldeck.chat.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit

/** The signed-in account as /api/me reports it. */
data class DeckUser(
    val name: String, val role: String, val access: List<String>, val mustChange: Boolean,
    /** False when the deck runs with sign-in off: everyone is the implicit admin. */
    val auth: Boolean,
) {
    val isAdmin: Boolean get() = role == "admin"
    val label: String get() = if (!auth) "no sign-in needed" else name
}

/** One entry of the deck's tool catalog: every built-in tool, offered or not. */
data class CatalogEntry(val name: String, val description: String, val offered: Boolean, val needs: String, val noAccess: Boolean)

/** What GET /api/tools returns: the master switch, the offered definitions, the catalog. */
/** One of the deck's Servers-panel services, as /api/state reports it. */
data class DeckService(val name: String, val label: String, val up: Boolean, val port: Int, val canStart: Boolean)

data class DeckToolList(val enabled: Boolean, val tools: List<JsonObject>, val catalog: List<CatalogEntry>)

/** How far sd-server is through the account's image, with its latest latent preview. */
data class ImageProgress(
    val busy: Boolean, val status: String?, val progress: Float, val step: Int, val steps: Int,
    /** A PNG as base64, when the server sent a preview. */
    val previewB64: String?,
)

class DeckException(val status: Int, message: String) : IOException(message)

/**
 * The deck's dashboard API: sign-in, the built-in tool pack that runs on
 * the deck, image-generation progress, per-account chats and the files
 * tools make. Requests carry the session cookie from the last sign-in;
 * a 401 means it expired (or the deck restarted with sign-in on).
 */
class DeckApi {
    private val json = Json { ignoreUnknownKeys = true }

    /** The deck's base URL and session cookie; the view model keeps them in step with Settings. */
    @Volatile var base: String = ""
    @Volatile var session: String = ""

    private val cookies = Interceptor { chain ->
        val s = session
        val req = if (s.isNotBlank()) chain.request().newBuilder().header("Cookie", "$SESSION_COOKIE=$s").build() else chain.request()
        chain.proceed(req)
    }

    /** Shared with Coil and Markwon so pictures the deck made load with the cookie. */
    val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS).readTimeout(60, TimeUnit.SECONDS).writeTimeout(120, TimeUnit.SECONDS)
        .addInterceptor(cookies).retryOnConnectionFailure(true).build()

    /** Tool runs can take long (an image, a benchmark, Python): a looser read timeout. */
    private val slow: OkHttpClient = client.newBuilder().readTimeout(960, TimeUnit.SECONDS).build()

    val configured: Boolean get() = base.isNotBlank()

    /** `/api/generated/x.png` as the deck serves it. */
    fun absolute(url: String): String = if (url.startsWith("/")) base.trimEnd('/') + url else url

    /** True for a URL (relative or on this deck) of a file a tool made. */
    fun isGenerated(url: String): Boolean {
        val u = url.trim()
        if (GENERATED.matches(u)) return true
        val b = base.trimEnd('/')
        return b.isNotEmpty() && u.startsWith("$b/api/generated/") && GENERATED.matches(u.removePrefix(b))
    }

    // ── plumbing ──────────────────────────────────────────────────────────

    private fun errText(j: JsonElement?, fallback: String): String {
        val o = j as? JsonObject ?: return (j as? JsonPrimitive)?.contentOrNull ?: fallback
        o["detail"]?.let { d -> (d as? JsonPrimitive)?.contentOrNull?.let { return it } ?: return d.toString() }
        (o["error"] as? JsonObject)?.get("message")?.jsonPrimitive?.contentOrNull?.let { return it }
        o["error"]?.jsonPrimitive?.contentOrNull?.let { return it }
        o["message"]?.jsonPrimitive?.contentOrNull?.let { return it }
        return fallback
    }

    private fun Response.failIfBad(): Response {
        if (isSuccessful) return this
        val text = body?.string()
        close()
        val parsed = text?.let { runCatching { json.parseToJsonElement(it) }.getOrNull() }
        val msg = errText(parsed, text?.trim()?.take(200)?.ifEmpty { null } ?: "HTTP $code")
        throw DeckException(code, if (code == 401) "sign in to the deck (Settings → NeuralDeck deck)" else msg)
    }

    private fun req(path: String, slowCall: Boolean = false): Request.Builder {
        if (!configured) throw DeckException(0, "no deck address is set (Settings → NeuralDeck deck)")
        return Request.Builder().url(base.trimEnd('/') + path).header("X-NeuralDeck", "android")
    }

    private suspend fun getJson(path: String): JsonElement = withContext(Dispatchers.IO) {
        try {
            client.newCall(req(path).get().build()).execute().failIfBad().use { json.parseToJsonElement(it.body!!.string()) }
        } catch (e: DeckException) { throw e } catch (e: IOException) { throw DeckException(0, LlamaApi.friendlyNetError(e, base), ) }
    }

    private suspend fun send(method: String, path: String, body: JsonElement? = null, slowCall: Boolean = false): JsonElement = withContext(Dispatchers.IO) {
        val rb = req(path)
        val rbody = (body?.toString() ?: "{}").toRequestBody(JSON_MEDIA)
        when (method) { "POST" -> rb.post(rbody); "PUT" -> rb.put(rbody); "DELETE" -> rb.delete(if (body != null) rbody else null); else -> rb.get() }
        try {
            (if (slowCall) slow else client).newCall(rb.build()).execute().failIfBad().use { r ->
                val text = r.body?.string().orEmpty()
                if (text.isBlank()) JsonObject(emptyMap()) else json.parseToJsonElement(text)
            }
        } catch (e: DeckException) { throw e } catch (e: IOException) { throw DeckException(0, LlamaApi.friendlyNetError(e, base)) }
    }

    private fun parseUser(o: JsonObject): DeckUser = DeckUser(
        name = o["name"]?.jsonPrimitive?.contentOrNull ?: "",
        role = o["role"]?.jsonPrimitive?.contentOrNull ?: "user",
        access = (o["access"] as? JsonArray)?.mapNotNull { it.jsonPrimitive.contentOrNull } ?: emptyList(),
        mustChange = o["must_change"]?.jsonPrimitive?.booleanOrNull ?: false,
        auth = o["auth"]?.jsonPrimitive?.booleanOrNull ?: true,
    )

    // ── sign-in ───────────────────────────────────────────────────────────

    /** Whether the deck asks for an account at all. */
    suspend fun authRequired(): Boolean =
        (getJson("/api/login/hint") as? JsonObject)?.get("auth")?.jsonPrimitive?.booleanOrNull ?: true

    /** Signs in; returns the account and the session cookie to keep. */
    suspend fun login(name: String, password: String): Pair<DeckUser, String> = withContext(Dispatchers.IO) {
        val body = buildJsonObject { put("name", name); put("password", password) }
        val rb = req("/api/login").post(body.toString().toRequestBody(JSON_MEDIA))
        try {
            client.newCall(rb.build()).execute().failIfBad().use { r ->
                val user = parseUser(json.parseToJsonElement(r.body!!.string()) as JsonObject)
                val sid = r.headers("Set-Cookie").firstNotNullOfOrNull { c ->
                    c.split(';').firstOrNull()?.trim()?.takeIf { it.startsWith("$SESSION_COOKIE=") }?.removePrefix("$SESSION_COOKIE=")
                } ?: ""
                user to sid
            }
        } catch (e: DeckException) {
            throw if (e.status == 401) DeckException(401, "wrong user name or password") else e
        } catch (e: IOException) { throw DeckException(0, LlamaApi.friendlyNetError(e, base)) }
    }

    suspend fun logout() { runCatching { send("POST", "/api/logout") } }

    suspend fun me(): DeckUser = parseUser(getJson("/api/me") as JsonObject)

    // ── services (the Servers panel) ──────────────────────────────────────

    suspend fun services(): Map<String, DeckService> {
        val o = getJson("/api/state") as? JsonObject ?: return emptyMap()
        val svcs = (o["snapshot"] as? JsonObject)?.get("services") as? JsonObject ?: return emptyMap()
        return svcs.mapNotNull { (k, v) ->
            val s = v as? JsonObject ?: return@mapNotNull null
            k to DeckService(
                name = k, label = s["label"]?.jsonPrimitive?.contentOrNull ?: k,
                up = s["up"]?.jsonPrimitive?.booleanOrNull ?: false,
                port = s["port"]?.jsonPrimitive?.intOrNull ?: 0,
                canStart = s["can_start"]?.jsonPrimitive?.booleanOrNull ?: false,
            )
        }.toMap()
    }

    /** `start` or `stop` one service; the deck answers 404/409 with a reason. */
    suspend fun serviceAction(name: String, action: String) { send("POST", "/api/service/$name/$action") }

    // ── tools ─────────────────────────────────────────────────────────────

    suspend fun tools(): DeckToolList {
        val o = getJson("/api/tools") as JsonObject
        val tools = (o["tools"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val catalog = (o["catalog"] as? JsonArray)?.mapNotNull { e ->
            val c = e as? JsonObject ?: return@mapNotNull null
            CatalogEntry(
                name = c["name"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null,
                description = c["description"]?.jsonPrimitive?.contentOrNull ?: "",
                offered = c["offered"]?.jsonPrimitive?.booleanOrNull ?: false,
                needs = c["needs"]?.jsonPrimitive?.contentOrNull ?: "nothing",
                noAccess = c["no_access"]?.jsonPrimitive?.booleanOrNull ?: false,
            )
        } ?: emptyList()
        return DeckToolList(o["enabled"]?.jsonPrimitive?.booleanOrNull ?: true, tools, catalog)
    }

    /** Runs one built-in tool on the deck: the text for the model, and whether it is an error. */
    suspend fun runTool(name: String, args: JsonObject): Pair<String, Boolean> {
        val body = buildJsonObject { put("name", name); put("args", args) }
        val o = send("POST", "/api/tools/run", body, slowCall = true) as? JsonObject ?: return "" to false
        o["error"]?.jsonPrimitive?.contentOrNull?.let { return it to true }
        return (o["result"]?.jsonPrimitive?.contentOrNull ?: o["result"]?.toString() ?: "") to false
    }

    suspend fun imageProgress(): ImageProgress {
        val o = getJson("/api/images/progress") as? JsonObject ?: return ImageProgress(false, null, 0f, 0, 0, null)
        return ImageProgress(
            busy = o["busy"]?.jsonPrimitive?.booleanOrNull ?: false,
            status = o["status"]?.jsonPrimitive?.contentOrNull,
            progress = (o["progress"]?.jsonPrimitive?.doubleOrNull ?: 0.0).toFloat().coerceIn(0f, 1f),
            step = o["step"]?.jsonPrimitive?.intOrNull ?: 0,
            steps = o["steps"]?.jsonPrimitive?.intOrNull ?: 0,
            previewB64 = o["image"]?.jsonPrimitive?.contentOrNull,
        )
    }

    // ── chats ─────────────────────────────────────────────────────────────

    suspend fun listChats(): List<JsonObject> =
        ((getJson("/api/chats") as? JsonObject)?.get("items") as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()

    suspend fun putChat(id: String, conv: JsonObject) { send("PUT", "/api/chats/" + encode(id), conv) }

    suspend fun deleteChat(id: String) { send("DELETE", "/api/chats/" + encode(id)) }

    suspend fun clearChats() { send("DELETE", "/api/chats") }

    // ── files ─────────────────────────────────────────────────────────────

    /** Downloads a file a tool made: its bytes and content type. */
    suspend fun fetch(url: String): Pair<ByteArray, String> = withContext(Dispatchers.IO) {
        val rb = Request.Builder().url(absolute(url)).get()
        try {
            client.newCall(rb.build()).execute().failIfBad().use { r ->
                r.body!!.bytes() to (r.header("Content-Type") ?: "application/octet-stream")
            }
        } catch (e: DeckException) { throw e } catch (e: IOException) { throw DeckException(0, LlamaApi.friendlyNetError(e, base)) }
    }

    companion object {
        const val SESSION_COOKIE = "nd_session"
        private val JSON_MEDIA = "application/json".toMediaType()
        /** The URL shape of a generated file, as the deck's own UI checks it. */
        val GENERATED = Regex("""^/api/generated/[\w.-]+$""")
        private fun encode(s: String) = java.net.URLEncoder.encode(s, "UTF-8")

        /** The download name of a generated file: the stamp and nonce stripped, as the deck serves it. */
        fun publicName(url: String): String {
            val name = url.substringAfterLast('/')
            return name.replace(Regex("""^\d{8}-\d{6}-[0-9a-f]{6}-?"""), "").ifEmpty { name }
        }
    }
}
