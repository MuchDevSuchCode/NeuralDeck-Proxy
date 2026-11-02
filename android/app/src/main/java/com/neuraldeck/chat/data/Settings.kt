package com.neuraldeck.chat.data

import com.neuraldeck.chat.voice.VoiceEngine
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.jsonObject

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** Light, dark, or whatever the device is set to. */
enum class ThemeMode(val label: String) { SYSTEM("System"), LIGHT("Light"), DARK("Dark") }

/** How the assistant may use one tool: not at all, after asking, or freely. */
enum class ToolPolicy(val label: String) { OFF("Off"), ASK("Ask"), ALLOW("Allow") }

/** Where web_search goes. DuckDuckGo needs no key; SearXNG needs an instance with JSON output; Brave needs an API key. */
enum class SearchProvider(val label: String) { DUCKDUCKGO("DuckDuckGo"), SEARXNG("SearXNG"), BRAVE("Brave Search") }

/** A Model Context Protocol server (Streamable HTTP) whose tools the model may call. */
@Serializable
data class McpServer(
    val id: String,
    val url: String,
    val name: String = "",
    /** Extra request headers as a JSON object, e.g. {"Authorization": "Bearer …"}. */
    val headers: String = "",
    val enabled: Boolean = true,
)

/** Reasoning effort, as the llama.cpp web UI exposes it. */
enum class Effort(val label: String, val budget: Int?) {
    DEFAULT("Default", null), OFF("Off", null), LOW("Low", 512), MEDIUM("Medium", 2048), HIGH("High", 8192)
}

/**
 * Everything the Settings screen edits, mirroring the llama.cpp web UI's
 * settings (general, display, sampling, penalties, developer). Nullable
 * sampling fields mean "leave it to the server's default".
 */
@Serializable
data class Settings(
    // connection
    val serverUrl: String = DEFAULT_SERVER,
    val apiKey: String = "",
    // the deck (dashboard): built-in tools, image generation, documents and per-account chats
    /** Blank means the proxy's host on the deck's default port, 8770. */
    val deckUrl: String = "",
    val deckUser: String = "",
    /** The nd_session cookie from the last sign-in; blank when signed out. */
    val deckSession: String = "",
    /** Keep conversations on the deck, per account, so the web Chat tab and the phone share them. */
    val deckSyncChats: Boolean = true,
    /** Offer the deck's built-in tools (web search, documents, images, …) to the model. */
    val deckTools: Boolean = true,
    // about me: all optional; whatever is filled in goes into the system message
    val meName: String = "",
    val mePronouns: String = "",
    val meBirthday: String = "",
    val meAddress: String = "",
    val meOccupation: String = "",
    val meNotes: String = "",
    // general
    val systemMessage: String = "",
    val titleUseFirstLine: Boolean = true,
    val titleUseLlm: Boolean = false,
    val titlePrompt: String = DEFAULT_TITLE_PROMPT,
    val maxImageMPixels: Double = 2.0,
    val theme: ThemeMode = ThemeMode.SYSTEM,
    // voice
    /** Read a reply aloud when the question was spoken. */
    val voiceReplies: Boolean = true,
    /** After a spoken reply, open the microphone again for the next turn. */
    val voiceHandsFree: Boolean = true,
    /** Server (the deck's text-to-speech through the proxy), phone, or server when it is there. */
    val voiceEngine: VoiceEngine = VoiceEngine.AUTO,
    /** A voice from the server's list; blank for its default. */
    val serverVoice: String = "",
    /** A phone voice by name; blank for the best one installed. */
    val phoneVoice: String = "",
    /** Speech rate: 1 is normal. */
    val voiceSpeed: Double = 1.0,
    /** In Live, talking over a reply cuts it short. */
    val liveInterrupt: Boolean = true,
    /** The assistant gesture, tile and widget work on the lock screen (tools off there). */
    val lockScreenAssist: Boolean = true,
    /** The assistant gesture sends the screen with the first question. */
    val assistScreen: Boolean = true,
    /** Three next questions under each reply. */
    val followUps: Boolean = true,
    // display
    val showMessageStats: Boolean = true,
    val showThoughtInProgress: Boolean = true,
    val renderUserMarkdown: Boolean = false,
    val renderThinkingMarkdown: Boolean = true,
    val showSystemMessage: Boolean = true,
    val showModelQuant: Boolean = true,
    val showModelTags: Boolean = true,
    val enableContinue: Boolean = false,
    // reasoning
    val reasoningEffort: Effort = Effort.DEFAULT,
    // sampling
    val temperature: Double? = null,
    val dynatempRange: Double? = null,
    val dynatempExponent: Double? = null,
    val topK: Int? = null,
    val topP: Double? = null,
    val minP: Double? = null,
    val xtcProbability: Double? = null,
    val xtcThreshold: Double? = null,
    val typP: Double? = null,
    val maxTokens: Int? = null,
    val samplers: String = "",
    val backendSampling: Boolean = false,
    // penalties
    val repeatLastN: Int? = null,
    val repeatPenalty: Double? = null,
    val presencePenalty: Double? = null,
    val frequencyPenalty: Double? = null,
    val dryMultiplier: Double? = null,
    val dryBase: Double? = null,
    val dryAllowedLength: Int? = null,
    val dryPenaltyLastN: Int? = null,
    // developer
    val disableReasoningParsing: Boolean = false,
    val excludeReasoningFromContext: Boolean = false,
    val customJson: String = "",
    // tools
    val toolsEnabled: Boolean = true,
    /** Per-tool overrides keyed by Tool.key; absent means the tool's own default. */
    val toolPolicy: Map<String, ToolPolicy> = emptyMap(),
    val agenticMaxTurns: Int = 10,
    val injectDateTime: Boolean = true,
    val useMemories: Boolean = true,
    val searchProvider: SearchProvider = SearchProvider.DUCKDUCKGO,
    val searxngUrl: String = "",
    val braveApiKey: String = "",
    val serverTools: Boolean = true,
    val mcpServers: List<McpServer> = emptyList(),
    val mcpTimeoutSeconds: Int = 300,
    // remembered UI state
    val lastModel: String = "",
) {
    /** The proxy base URL without a trailing slash or /v1 suffix. */
    val baseUrl: String
        get() {
            var u = serverUrl.trim().trimEnd('/').removeSuffix("/v1").ifEmpty { DEFAULT_SERVER }
            if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://$u"
            return u
        }

    /**
     * The deck's base URL without a trailing slash: the setting, or derived
     * from the proxy address. A proxy on an explicit port (http://host:8080)
     * means the deck is on the same host's :8770; one without (an ngrok
     * domain splitting one URL between dashboard and proxy) is the deck too.
     */
    val deckBase: String
        get() {
            var u = deckUrl.trim().trimEnd('/')
            if (u.isEmpty()) {
                val uri = runCatching { java.net.URI(baseUrl) }.getOrNull()
                val host = uri?.host ?: return baseUrl
                if (uri.port == -1) return baseUrl
                // URI gives an IPv6 literal back with its brackets; a bare one needs them
                val h = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host
                return "${uri.scheme}://$h:8770"
            }
            if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://$u"
            return u
        }

    /** What the user chose to share, as a block for the system message; null when nothing is filled in. */
    fun aboutMe(): String? {
        val lines = listOfNotNull(
            meName.trim().ifBlank { null }?.let { "Preferred name: $it (address them this way)" },
            mePronouns.trim().ifBlank { null }?.let { "Pronouns: $it" },
            meBirthday.trim().ifBlank { null }?.let { "Birthday: " + birthdayInWords(it) },
            meOccupation.trim().ifBlank { null }?.let { "Occupation: $it" },
            meAddress.trim().ifBlank { null }?.let { "Home address: " + it.replace(Regex("\\s*\\n\\s*"), ", ") },
            meNotes.trim().ifBlank { null }?.let { "More, in their words: $it" },
        )
        if (lines.isEmpty()) return null
        return "About the user (they shared this; use it when it helps, and do not recite it unasked):\n" + lines.joinToString("\n") { "- $it" }
    }

    companion object {
        const val DEFAULT_SERVER = "http://halo.lan:8080"

        /** "14 March 1990 (age 35)" from an ISO date; anything else is passed through. */
        fun birthdayInWords(iso: String): String {
            val d = runCatching { java.time.LocalDate.parse(iso) }.getOrNull() ?: return iso
            val age = java.time.Period.between(d, java.time.LocalDate.now()).years
            return d.format(java.time.format.DateTimeFormatter.ofPattern("d MMMM yyyy", java.util.Locale.ENGLISH)) + " (age $age)"
        }

        private val diffJson = Json { encodeDefaults = true; ignoreUnknownKeys = true; coerceInputValues = true }

        /**
         * `cur` with every field that differs between `base` and `draft`
         * taken from `draft`: a settings page's edits, applied without
         * undoing what changed elsewhere while the page was open.
         */
        fun merge(cur: Settings, base: Settings, draft: Settings): Settings {
            if (base == draft) return cur
            val b = diffJson.encodeToJsonElement(base).jsonObject
            val d = diffJson.encodeToJsonElement(draft).jsonObject
            val c = diffJson.encodeToJsonElement(cur).jsonObject.toMutableMap()
            for ((k, v) in d) if (b[k] != v) c[k] = v
            return diffJson.decodeFromJsonElement(JsonObject(c))
        }
        const val DEFAULT_TITLE_PROMPT =
            "Generate a concise title (3-8 words, no quotes, no trailing punctuation) for a conversation " +
                "that starts with this exchange.\n\nUser: {{USER}}\n\nAssistant: {{ASSISTANT}}\n\nTitle:"
    }
}

private val Context.settingsStore: DataStore<Preferences> by preferencesDataStore("settings")

class SettingsRepository(private val context: Context) {
    private val key = stringPreferencesKey("settings_json")
    // coerceInputValues: a theme name from an older build falls back to the default instead of losing every setting
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true; coerceInputValues = true }

    private fun decode(s: String?): Settings =
        s?.let { runCatching { json.decodeFromString<Settings>(it) }.getOrNull() } ?: Settings()

    val flow: Flow<Settings> = context.settingsStore.data.map { decode(it[key]) }

    suspend fun update(transform: (Settings) -> Settings) {
        context.settingsStore.edit { prefs -> prefs[key] = json.encodeToString(transform(decode(prefs[key]))) }
    }

    suspend fun reset() {
        context.settingsStore.edit { prefs ->
            val cur = decode(prefs[key])
            // keep the connection and what the user told us about themselves; reset everything else
            prefs[key] = json.encodeToString(Settings(serverUrl = cur.serverUrl, apiKey = cur.apiKey, lastModel = cur.lastModel,
                deckUrl = cur.deckUrl, deckUser = cur.deckUser, deckSession = cur.deckSession,
                meName = cur.meName, mePronouns = cur.mePronouns, meBirthday = cur.meBirthday, meAddress = cur.meAddress,
                meOccupation = cur.meOccupation, meNotes = cur.meNotes))
        }
    }
}
