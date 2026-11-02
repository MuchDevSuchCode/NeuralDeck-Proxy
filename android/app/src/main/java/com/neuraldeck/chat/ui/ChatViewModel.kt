package com.neuraldeck.chat.ui

import android.app.Application
import com.neuraldeck.chat.util.currentAddress
import com.neuraldeck.chat.net.DeckService
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.neuraldeck.chat.NeuralDeckApp
import com.neuraldeck.chat.data.ChatRequest
import com.neuraldeck.chat.data.ChatSync
import com.neuraldeck.chat.data.Effort
import com.neuraldeck.chat.data.ImageCommand
import com.neuraldeck.chat.data.McpServer
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.data.db.Attachment
import com.neuraldeck.chat.data.db.ConversationEntity
import com.neuraldeck.chat.data.db.MessageEntity
import com.neuraldeck.chat.data.db.MemoryEntity
import com.neuraldeck.chat.data.db.MessageStats
import com.neuraldeck.chat.data.db.ToolCall
import com.neuraldeck.chat.net.ApiException
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.net.DeckException
import com.neuraldeck.chat.net.DeckUser
import com.neuraldeck.chat.net.ImageProgress
import com.neuraldeck.chat.net.LlamaApi
import com.neuraldeck.chat.net.ModelInfo
import com.neuraldeck.chat.net.PartialToolCall
import com.neuraldeck.chat.net.StreamEvent
import com.neuraldeck.chat.tools.DeckTool
import com.neuraldeck.chat.tools.DeckToolsState
import com.neuraldeck.chat.tools.McpState
import com.neuraldeck.chat.tools.Tool
import com.neuraldeck.chat.tools.ToolContext
import com.neuraldeck.chat.tools.ToolRegistry
import com.neuraldeck.chat.tools.clip
import com.neuraldeck.chat.util.Downloads
import com.neuraldeck.chat.util.Images
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withTimeoutOrNull
import com.neuraldeck.chat.voice.Voice
import com.neuraldeck.chat.voice.VoiceState
import com.neuraldeck.chat.voice.SpeakOptions
import com.neuraldeck.chat.voice.PhoneVoice
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.io.IOException
import java.util.UUID
import kotlin.coroutines.cancellation.CancellationException

/** Live state of the message being generated; overlays its DB row in the UI. */
data class Streaming(
    val messageId: String,
    val conversationId: String,
    val content: String = "",
    val think: String = "",
    val progress: Float? = null,
    val stats: MessageStats? = null,
    val startedAt: Long = System.currentTimeMillis(),
    val firstTokenAt: Long? = null,
    val tokens: Int = 0,
    val toolCalls: List<ToolCall> = emptyList(),
    /** "Calling web_search…" and the like while tools are involved. */
    val status: String? = null,
    /** The generate_image call sd-server is rendering, with its latest preview. */
    val imageCallId: String? = null,
    val imageProgress: ImageProgress? = null,
    val imageStartedAt: Long = 0L,
)

sealed interface Connection {
    data object Connecting : Connection
    data class Ok(val models: Int) : Connection
    data class Error(val message: String) : Connection
}

/** Where the app stands with the deck's dashboard. */
sealed interface DeckState {
    data object Connecting : DeckState
    data class SignedOut(val message: String?) : DeckState
    data class SignedIn(val user: DeckUser) : DeckState
}

@OptIn(ExperimentalCoroutinesApi::class)
class ChatViewModel(app: Application) : AndroidViewModel(app) {
    private val ndApp = app as NeuralDeckApp
    private val db = ndApp.db
    private val api: LlamaApi = ndApp.api
    val deck: DeckApi = ndApp.deck
    private val settingsRepo = ndApp.settings
    private val sync = ChatSync(app, db, deck)

    val settings: StateFlow<Settings> = settingsRepo.flow
        .stateIn(viewModelScope, SharingStarted.Eagerly, Settings())

    val conversations: StateFlow<List<ConversationEntity>> = db.conversations().observeAll()
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    private val _currentId = MutableStateFlow<String?>(null)
    val currentId: StateFlow<String?> = _currentId.asStateFlow()

    val current: StateFlow<ConversationEntity?> = combine(conversations, _currentId) { list, id ->
        list.firstOrNull { it.id == id }
    }.stateIn(viewModelScope, SharingStarted.Eagerly, null)

    val messages: StateFlow<List<MessageEntity>> = _currentId
        .flatMapLatest { id -> if (id == null) flowOf(emptyList()) else db.messages().observe(id) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    private val _models = MutableStateFlow<List<ModelInfo>>(emptyList())
    val models: StateFlow<List<ModelInfo>> = _models.asStateFlow()

    private val _connection = MutableStateFlow<Connection>(Connection.Connecting)
    val connection: StateFlow<Connection> = _connection.asStateFlow()

    /** The model the next message goes to: the conversation's, else the last picked, else the first served. */
    private val _pickedModel = MutableStateFlow("")
    val selectedModel: StateFlow<ModelInfo?> = combine(_models, _pickedModel, current, settings) { models, picked, conv, s ->
        val want = picked.ifEmpty { conv?.model ?: "" }.ifEmpty { s.lastModel }
        models.firstOrNull { it.id == want } ?: models.firstOrNull()
    }.stateIn(viewModelScope, SharingStarted.Eagerly, null)

    private val _streaming = MutableStateFlow<Streaming?>(null)
    val streaming: StateFlow<Streaming?> = _streaming.asStateFlow()
    private var streamJob: Job? = null

    private val _pending = MutableStateFlow<List<Attachment>>(emptyList())
    val pendingAttachments: StateFlow<List<Attachment>> = _pending.asStateFlow()

    val toasts = MutableSharedFlow<String>(extraBufferCapacity = 4)

    /** Text handed to the app by a share intent, consumed by the composer. */
    val sharedText = MutableStateFlow<String?>(null)

    // ── voice ─────────────────────────────────────────────────────────────

    val voice = Voice(app, viewModelScope).also { v ->
        // the deck's text-to-speech, relayed by the proxy; null when it has no backend
        v.synth = { text, voiceName, speed -> val s = settings.value; api.speech(s.baseUrl, s.apiKey, text, voiceName.ifBlank { null }, speed) }
        v.onFallback = { toasts.tryEmit(it) }
    }
    val voiceState: StateFlow<VoiceState> = voice.state
    /** The server's voices (null until asked), and why the list is empty when it is. */
    val serverVoices = MutableStateFlow<List<String>?>(null)
    val serverVoicesError = MutableStateFlow<String?>(null)

    private fun speakOptions(): SpeakOptions {
        val s = settings.value
        return SpeakOptions(engine = s.voiceEngine, serverVoice = s.serverVoice, phoneVoice = s.phoneVoice, speed = s.voiceSpeed.toFloat())
    }

    fun refreshServerVoices() {
        viewModelScope.launch {
            val s = settings.value
            try { serverVoices.value = api.voices(s.baseUrl, s.apiKey); serverVoicesError.value = null }
            catch (e: Exception) { serverVoices.value = emptyList(); serverVoicesError.value = e.message ?: e.javaClass.simpleName }
        }
    }

    suspend fun phoneVoices(): List<PhoneVoice> = voice.phoneVoices()

    /** The deck's speech service (null: none, or not signed in), for the Start/Stop button under Settings → Voice. */
    val ttsService = MutableStateFlow<DeckService?>(null)
    val ttsServiceBusy = MutableStateFlow(false)

    fun refreshTtsService() {
        viewModelScope.launch {
            ttsService.value = if (deckSignedIn) runCatching { deck.services()["tts"] }.getOrNull() else null
        }
    }

    /**
     * Starts or stops the deck's speech server. After a start it waits for
     * the voice list to answer, which on the first start means the image
     * downloading, then refreshes the voices for the picker.
     */
    fun toggleTtsService() {
        val svc = ttsService.value ?: return
        viewModelScope.launch {
            ttsServiceBusy.value = true
            try {
                deck.serviceAction("tts", if (svc.up) "stop" else "start")
                if (svc.up) {
                    repeat(10) {
                        delay(2000)
                        val now = runCatching { deck.services()["tts"] }.getOrNull() ?: return@repeat
                        ttsService.value = now
                        if (!now.up) return@launch
                    }
                } else {
                    val s = settings.value
                    for (i in 0 until 180) {
                        delay(2000)
                        runCatching { deck.services()["tts"] }.getOrNull()?.let { ttsService.value = it }
                        val voices = runCatching { api.voices(s.baseUrl, s.apiKey) }.getOrNull()
                        if (voices != null) { serverVoices.value = voices; serverVoicesError.value = null; toasts.tryEmit("The speech server is up"); return@launch }
                        if (i > 5 && ttsService.value?.up == false) { toasts.tryEmit("The speech server exited; see its log in the deck's Servers panel"); return@launch }
                    }
                    toasts.tryEmit("Still waiting for the speech server; check the Servers panel")
                }
            } catch (e: Exception) {
                toasts.tryEmit(e.message ?: "Could not reach the deck")
            } finally {
                ttsServiceBusy.value = false
                refreshTtsService()
            }
        }
    }

    /** A sample sentence in the chosen voice, from Settings. */
    fun previewVoice() { voice.speak("Hi, I'm Lumen. This is how I sound when I read a reply to you.", speakOptions()) {} }
    /** The running generation was spoken, so its reply is read aloud. */
    private var voiceTurn = false

    /** The mic: ask for the microphone if need be, listen, and send what was heard. */
    fun startVoice() {
        viewModelScope.launch {
            val perm = android.Manifest.permission.RECORD_AUDIO
            if (androidx.core.content.ContextCompat.checkSelfPermission(ndApp, perm) != android.content.pm.PackageManager.PERMISSION_GRANTED
                && permissionRequester?.invoke(listOf(perm)) != true) { toasts.tryEmit("Lumen needs the microphone to listen"); return@launch }
            if (_streaming.value != null) stop()
            voice.listen(onHeard = { heard ->
                if (heard.isNullOrBlank()) return@listen
                viewModelScope.launch {
                    if (!awaitReady()) { sharedText.value = heard; toasts.tryEmit("Not connected to the proxy yet"); return@launch }
                    voiceTurn = settings.value.voiceReplies
                    send(heard)
                }
            }, onError = { toasts.tryEmit(it) })
        }
    }

    /** Stops listening and speaking, and ends a hands-free run. */
    fun stopVoice() { voiceTurn = false; voice.stopListening(); voice.stopSpeaking() }

    /** Words that arrived from the assistant ("Hey Google, search for … on Lumen"): sent, and the reply spoken. */
    fun voiceAsk(query: String) {
        viewModelScope.launch {
            if (!awaitReady()) { sharedText.value = query; return@launch }
            voiceTurn = settings.value.voiceReplies
            send(query)
        }
    }

    /**
     * Waits for the model list. The first state after a cold start can be an
     * error from the default address before the saved one is read, so only
     * a connected proxy counts; false when none shows up in time.
     */
    private suspend fun awaitReady(): Boolean =
        withTimeoutOrNull(15_000) { connection.first { it is Connection.Ok } } != null

    // ── Live ──────────────────────────────────────────────────────────────

    /** A Live conversation: null when off. `reply` is the answer being spoken, for the captions. */
    data class LiveState(val paused: Boolean = false, val heard: String = "", val reply: String = "", val quiet: Int = 0)
    private val _live = MutableStateFlow<LiveState?>(null)
    val live: StateFlow<LiveState?> = _live
    val voiceAudible: StateFlow<Boolean> = voice.audible
    private val bargeIn = com.neuraldeck.chat.voice.BargeIn(app)
    /** The running generation came from Live: its reply is streamed into the voice. */
    private var liveTurn = false
    private var liveJobs: List<Job> = emptyList()

    private suspend fun micGranted(): Boolean {
        val perm = android.Manifest.permission.RECORD_AUDIO
        if (androidx.core.content.ContextCompat.checkSelfPermission(ndApp, perm) == android.content.pm.PackageManager.PERMISSION_GRANTED) return true
        if (permissionRequester?.invoke(listOf(perm)) == true) return true
        toasts.tryEmit("Lumen needs the microphone to listen"); return false
    }

    fun startLive() {
        viewModelScope.launch {
            if (!micGranted()) return@launch
            if (_streaming.value != null) stop()
            voiceTurn = false
            voice.stopListening(); voice.stopSpeaking()
            _live.value = LiveState()
            liveJobs.forEach { it.cancel() }
            liveJobs = listOf(
                // the reply, sentence by sentence, into the voice as it arrives
                viewModelScope.launch {
                    _streaming.collect { st ->
                        if (liveTurn && st != null && st.content.isNotEmpty()) {
                            voice.feed(st.messageId, st.content)
                            _live.value = _live.value?.copy(reply = st.content)
                        }
                    }
                },
                // talking over the reply interrupts it, but only while sound is actually coming out
                viewModelScope.launch {
                    voice.audible.collect { on ->
                        if (on && _live.value?.paused == false && settings.value.liveInterrupt) bargeIn.start(viewModelScope) { liveInterrupt() }
                        else bargeIn.stop()
                    }
                },
            )
            liveListen()
        }
    }

    fun endLive() {
        if (_live.value == null) return
        _live.value = null
        liveJobs.forEach { it.cancel() }; liveJobs = emptyList()
        bargeIn.stop()
        voice.stopListening(); voice.stopSpeaking()
        if (liveTurn) { liveTurn = false; stop() }
    }

    fun liveTogglePause() {
        val l = _live.value ?: return
        if (l.paused) { _live.value = l.copy(paused = false, quiet = 0); liveListen() }
        else {
            _live.value = l.copy(paused = true)
            bargeIn.stop(); voice.stopListening(); voice.stopSpeaking()
            if (liveTurn) { liveTurn = false; stop() }
        }
    }

    /** Cut the reply short (a tap, or the user talking over it) and listen. */
    fun liveInterrupt() {
        if (_live.value == null) return
        bargeIn.stop()
        val wasStreaming = liveTurn
        liveTurn = false
        voice.stopSpeaking()
        if (wasStreaming) stop()
        _live.value = _live.value?.copy(paused = false)
        liveListen()
    }

    private fun liveListen() {
        val l = _live.value ?: return
        if (l.paused) return
        voice.listen(onHeard = { heard ->
            val cur = _live.value ?: return@listen
            if (heard.isNullOrBlank()) {
                // silence twice in a row: hold rather than beep forever
                val q = cur.quiet + 1
                _live.value = if (q >= 2) cur.copy(paused = true, quiet = 0) else cur.copy(quiet = q)
                if (q < 2) liveListen()
                return@listen
            }
            _live.value = cur.copy(heard = heard, reply = "", quiet = 0)
            viewModelScope.launch {
                if (!awaitReady()) { toasts.tryEmit("Not connected to the proxy"); _live.value = _live.value?.copy(paused = true); return@launch }
                liveTurn = true
                voice.beginStream(speakOptions())
                if (!send(heard)) { liveTurn = false; voice.stopSpeaking(); liveListen() }
            }
        }, onError = { toasts.tryEmit(it); _live.value = _live.value?.copy(paused = true) })
    }

    /** A Live reply finished: speak what is left, then listen for the next turn. */
    private fun liveAfter(o: RoundOutcome?) {
        liveTurn = false
        if (o == null || o.stopped) return
        if (o.error.isNotEmpty()) toasts.tryEmit(o.error)
        voice.endStream(o.msgId, if (o.error.isEmpty()) o.content else "") {
            if (_live.value?.paused == false) liveListen()
        }
    }

    // ── follow-ups ────────────────────────────────────────────────────────

    /** Suggested next messages for the last reply, keyed by that reply's id. */
    val followUps = MutableStateFlow<Pair<String, List<String>>?>(null)

    private suspend fun suggestFollowUps(cid: String, model: ModelInfo, msgId: String, reply: String) {
        val s = settings.value
        val user = db.messages().list(cid).lastOrNull { it.role == "user" }?.content ?: return
        val prompt = "Here is the end of a conversation.\n\nUser: ${user.take(800)}\n\nAssistant: ${reply.take(2000)}\n\n" +
            "Write three short follow-up messages the user might send next, in the user's own voice, each under ten words. " +
            "One per line. No numbering, no quotes, nothing else."
        val raw = runCatching { api.complete(s.baseUrl, s.apiKey, ChatRequest.titleBody(model, prompt, maxTokens = 80)) }.getOrNull() ?: return
        val items = ChatRequest.splitThink(raw).first.lines()
            .map { it.trim().trimStart('-', '*', '•', ' ').replace(Regex("^\\d+[.)]\\s*"), "").trim().trim('"', '\u201c', '\u201d', '\'') }
            .filter { it.length in 3..100 }.distinct().take(3)
        if (items.isEmpty()) return
        // only if that reply is still the last thing in the open chat
        if (_currentId.value == cid && db.messages().list(cid).lastOrNull()?.id == msgId && _streaming.value == null) followUps.value = msgId to items
    }

    // ── the overlay ───────────────────────────────────────────────────────

    /** The screen the assistant was called over, as two attachments: its picture when there is one, and its text. */
    fun addScreen(screen: com.neuraldeck.chat.assist.Screen, includeShot: Boolean = true) {
        viewModelScope.launch(Dispatchers.IO) {
            val add = ArrayList<Attachment>()
            val label = SCREEN_PREFIX + screen.app.ifBlank { "screen" }
            screen.shot?.takeIf { includeShot }?.let { path ->
                val src = java.io.File(path)
                if (src.exists()) {
                    val dst = java.io.File(Images.dir(ndApp), "${UUID.randomUUID()}.jpg")
                    runCatching { src.copyTo(dst, overwrite = true) }.onSuccess { add += Attachment("image", "$label.jpg", "image/jpeg", dst.absolutePath) }
                }
            }
            if (screen.text.isNotBlank()) add += Attachment("text", "$label.txt", "text/plain",
                "The user is looking at this screen" + (if (screen.app.isNotBlank()) " in ${screen.app}" else "") + ". Its visible text:\n" + screen.text)
            _pending.value = _pending.value + add
        }
    }

    /** A chat started on the lock screen runs without tools: nothing personal is read or done before an unlock. */
    fun lockScreenMode() { if (_currentId.value == null) _pendingNoTools.value = true }

    /** After a spoken turn: read the reply, then listen again when hands-free is on. */
    private fun afterReply(content: String) {
        if (!voiceTurn) return
        voiceTurn = false
        if (content.isBlank()) return
        voice.speak(content, speakOptions()) { if (settings.value.voiceHandsFree) startVoice() }
    }

    // ── tools ─────────────────────────────────────────────────────────────

    val tools: ToolRegistry = ndApp.tools
    val deckTools: StateFlow<DeckToolsState> = tools.deckTools

    /** A tool call waiting for the user's permission; answered with once / always / deny. */
    data class ToolAsk(val messageId: String, val call: ToolCall, val reply: CompletableDeferred<String>)
    private val _toolAsk = MutableStateFlow<ToolAsk?>(null)
    val toolAsk: StateFlow<ToolAsk?> = _toolAsk.asStateFlow()
    fun answerToolAsk(answer: String) { _toolAsk.value?.reply?.complete(answer) }

    /** Set by the Activity: shows the system permission dialog and reports whether everything was granted. */
    var permissionRequester: (suspend (List<String>) -> Boolean)? = null

    val memories: StateFlow<List<MemoryEntity>> = db.memories().observeAll()
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())
    val mcpStates: StateFlow<Map<String, McpState>> = tools.mcp.states
    val serverTools: StateFlow<List<Tool>> = tools.serverTools

    /** Tools off for the chat that has not been created yet (the wrench before the first message). */
    private val _pendingNoTools = MutableStateFlow(false)
    /** Whether the wrench has tools off for the current chat. */
    val chatToolsOff: StateFlow<Boolean> = combine(current, _pendingNoTools) { conv, pending -> conv?.noTools ?: pending }
        .stateIn(viewModelScope, SharingStarted.Eagerly, false)

    fun toggleChatTools() {
        val id = _currentId.value
        if (id == null) { _pendingNoTools.value = !_pendingNoTools.value; return }
        val off = !(current.value?.noTools ?: false)
        viewModelScope.launch {
            db.conversations().setNoTools(id, off)
            toasts.tryEmit(if (off) "Tools off for this chat" else "Tools on for this chat")
            pushChat(id)
        }
    }

    fun deleteMemory(id: String) { viewModelScope.launch { db.memories().delete(id) } }
    fun clearMemories() { viewModelScope.launch { db.memories().deleteAll() } }
    fun addMemory(text: String) {
        viewModelScope.launch { db.memories().upsert(MemoryEntity(UUID.randomUUID().toString(), text.trim(), System.currentTimeMillis())) }
    }

    fun setToolPolicy(key: String, policy: ToolPolicy?) = updateSettings { s ->
        s.copy(toolPolicy = if (policy == null) s.toolPolicy - key else s.toolPolicy + (key to policy))
    }

    fun addMcpServer(url: String, name: String, headers: String) {
        val srv = McpServer(UUID.randomUUID().toString(), url.trim(), name.trim(), headers.trim())
        viewModelScope.launch {
            settingsRepo.update { it.copy(mcpServers = it.mcpServers + srv) }
            tools.mcp.connect(srv)
        }
    }

    fun updateMcpServer(srv: McpServer) {
        viewModelScope.launch {
            settingsRepo.update { s -> s.copy(mcpServers = s.mcpServers.map { if (it.id == srv.id) srv else it }) }
            if (srv.enabled) tools.mcp.connect(srv) else tools.mcp.forget(srv.id)
        }
    }

    fun removeMcpServer(id: String) {
        viewModelScope.launch {
            settingsRepo.update { s -> s.copy(mcpServers = s.mcpServers.filter { it.id != id }) }
            tools.mcp.forget(id)
        }
    }

    fun reconnectMcp(id: String) {
        val srv = settings.value.mcpServers.firstOrNull { it.id == id } ?: return
        viewModelScope.launch { tools.mcp.connect(srv) }
    }

    // ── the deck ──────────────────────────────────────────────────────────

    private val _deckState = MutableStateFlow<DeckState>(DeckState.SignedOut(null))
    val deckState: StateFlow<DeckState> = _deckState.asStateFlow()
    val deckSignedIn: Boolean get() = _deckState.value is DeckState.SignedIn

    private var deckJob: Job? = null

    /** Asks the deck who we are; on success loads its tools and syncs chats. */
    fun deckRefresh() {
        deckJob?.cancel()
        deckJob = viewModelScope.launch {
            val s = settings.value
            deck.base = s.deckBase; deck.session = s.deckSession
            _deckState.value = DeckState.Connecting
            try {
                val needsAuth = deck.authRequired()
                if (needsAuth && s.deckSession.isBlank()) {
                    _deckState.value = DeckState.SignedOut(null); tools.clearDeckTools(); return@launch
                }
                val me = deck.me()
                if (me.mustChange) {
                    _deckState.value = DeckState.SignedOut("change your password on the deck's sign-in page first"); return@launch
                }
                _deckState.value = DeckState.SignedIn(me)
                tools.refreshDeckTools()
                if (s.deckSyncChats) syncChats(quiet = true)
            } catch (e: DeckException) {
                if (e.status == 401) {
                    settingsRepo.update { it.copy(deckSession = "") }
                    _deckState.value = DeckState.SignedOut(if (s.deckSession.isNotBlank()) "your deck session expired; sign in again" else null)
                } else _deckState.value = DeckState.SignedOut(e.message)
                tools.clearDeckTools()
            } catch (e: Exception) {
                _deckState.value = DeckState.SignedOut(e.message ?: e.javaClass.simpleName); tools.clearDeckTools()
            }
        }
    }

    /** Signs in with the fields from Settings; the session cookie is kept until it expires or Sign out. */
    fun deckLogin(name: String, password: String) {
        viewModelScope.launch {
            _deckState.value = DeckState.Connecting
            deck.base = settings.value.deckBase
            try {
                val (user, sid) = deck.login(name.trim(), password)
                if (!user.auth) {
                    // sign-in is off on this deck: nothing to keep, just connect
                    settingsRepo.update { it.copy(deckUser = "", deckSession = "") }
                    deckRefresh()
                } else settingsRepo.update { it.copy(deckUser = name.trim(), deckSession = sid) }
                // a new session re-runs deckRefresh through the settings collector, which loads tools and syncs
                if (user.mustChange) toasts.tryEmit("Sign in on the deck's web page once to choose a new password")
                else toasts.tryEmit("Signed in to the deck as ${user.label}")
            } catch (e: DeckException) {
                _deckState.value = DeckState.SignedOut(e.message)
            } catch (e: Exception) {
                _deckState.value = DeckState.SignedOut(e.message ?: e.javaClass.simpleName)
            }
        }
    }

    fun deckLogout() {
        viewModelScope.launch {
            deck.logout()
            settingsRepo.update { it.copy(deckSession = "") }
            tools.clearDeckTools()
            _deckState.value = DeckState.SignedOut(null)
        }
    }

    private var lastSync = 0L

    /** Mirrors chats with the deck account. `quiet` swallows errors (startup, resume); a manual sync reports them. */
    fun syncChats(quiet: Boolean = false, throttleMs: Long = 0L) {
        if (!deckSignedIn || !settings.value.deckSyncChats) { if (!quiet) toasts.tryEmit("Sign in to the deck first (the account circle → Sign in…)"); return }
        if (throttleMs > 0 && System.currentTimeMillis() - lastSync < throttleMs) return
        lastSync = System.currentTimeMillis()
        viewModelScope.launch {
            try {
                val r = sync.syncAll(skip = _streaming.value?.conversationId)
                val cur = _currentId.value
                if (cur != null && db.conversations().get(cur) == null) newChat()
                if (!quiet) toasts.tryEmit("Chats in sync with the deck" + if (r.pulled + r.pushed + r.removed > 0) " (${r.pulled} down, ${r.pushed} up, ${r.removed} removed)" else "")
            } catch (e: DeckException) {
                if (e.status == 401) deckRefresh()
                if (!quiet) toasts.tryEmit("Chat sync failed: ${e.message}")
            } catch (e: Exception) {
                if (!quiet) toasts.tryEmit("Chat sync failed: ${e.message ?: e.javaClass.simpleName}")
            }
        }
    }

    /** Saves one conversation to the deck after a local change, when signed in with sync on. */
    private fun pushChat(cid: String) {
        if (!deckSignedIn || !settings.value.deckSyncChats) return
        viewModelScope.launch {
            try { sync.push(cid) } catch (e: DeckException) { if (e.status == 401) deckRefresh() } catch (_: Exception) {}
        }
    }

    private fun deleteRemote(ids: Collection<String>) {
        if (!deckSignedIn || !settings.value.deckSyncChats) return
        viewModelScope.launch { for (id in ids) sync.delete(id) }
    }

    /** Downloads a file a tool made into Downloads and opens it. */
    fun openGenerated(url: String) {
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val (bytes, mime) = deck.fetch(url)
                val name = DeckApi.publicName(url)
                val ctx = getApplication<Application>()
                val uri = Downloads.save(ctx, name, mime, bytes)
                toasts.tryEmit("Saved $name to Downloads")
                Downloads.open(ctx, uri, mime)
            } catch (e: Exception) {
                toasts.tryEmit("Download failed: ${e.message ?: e.javaClass.simpleName}")
            }
        }
    }

    private var lastBase = ""
    private var lastDeck = ""
    private var lastMcp: List<McpServer>? = null

    init {
        viewModelScope.launch {
            // reconnect whenever the server address changes
            settings.collect { s ->
                val bk = s.baseUrl + "|" + s.apiKey + "|" + s.serverTools
                if (bk != lastBase) { lastBase = bk; refreshModels() }
                val dk = s.deckBase + "|" + s.deckSession
                if (dk != lastDeck) { lastDeck = dk; deckRefresh() }
                if (s.mcpServers != lastMcp) { lastMcp = s.mcpServers; launch { tools.connectMcp(s) } }
            }
        }
    }

    // ── models ────────────────────────────────────────────────────────────

    fun refreshModels() {
        viewModelScope.launch {
            val s = settings.value
            _connection.value = Connection.Connecting
            try {
                val list = api.listModels(s.baseUrl, s.apiKey)
                _models.value = list
                _connection.value = Connection.Ok(list.size)
                launch { tools.refreshServerTools(s) }
                // capabilities, one /props per model, concurrently
                val withCaps = list.map { m ->
                    async(Dispatchers.IO) {
                        runCatching { api.props(s.baseUrl, s.apiKey, m.id) }.getOrNull()?.let { m.copy(caps = it) } ?: m
                    }
                }.awaitAll()
                if (_models.value.map { it.id } == withCaps.map { it.id }) _models.value = withCaps
            } catch (e: IOException) {
                _connection.value = Connection.Error(
                    if (e is ApiException) (if (e.status == 401) "The proxy needs a token: make one under Settings → Proxy Auth Tokens on the deck and paste it as the API key." else e.message ?: "HTTP ${e.status}")
                    else LlamaApi.friendlyNetError(e, s.baseUrl))
            } catch (e: Exception) {
                _connection.value = Connection.Error(e.message ?: "Unexpected error")
            }
        }
        if (deckSignedIn) { viewModelScope.launch { tools.refreshDeckTools() }; syncChats(quiet = true) }
    }

    /**
     * Keeps a proxy token as the API key, then tries it on the model list
     * straight away: whether it worked, and a line saying so.
     */
    suspend fun saveAndTestToken(token: String): Pair<Boolean, String> {
        val t = token.trim()
        settingsRepo.update { it.copy(apiKey = t) }
        val base = settings.value.baseUrl
        val verdict = try {
            val n = api.listModels(base, t).size
            true to (if (n == 0) "The token works. No model is running on the proxy yet." else "The token works: $n model${if (n == 1) "" else "s"} served.")
        } catch (e: IOException) {
            false to when {
                e is ApiException && e.status == 401 -> "The proxy rejected this token."
                e is ApiException -> e.message ?: "HTTP ${e.status}"
                else -> LlamaApi.friendlyNetError(e, base)
            }
        } catch (e: Exception) {
            false to (e.message ?: "Unexpected error")
        }
        refreshModels()
        return verdict
    }

    fun selectModel(id: String) {
        _pickedModel.value = id
        viewModelScope.launch {
            settingsRepo.update { it.copy(lastModel = id) }
            _currentId.value?.let { cid -> db.conversations().touch(cid, id, current.value?.updatedAt ?: System.currentTimeMillis()) }
        }
    }

    fun setEffort(e: Effort) = updateSettings { it.copy(reasoningEffort = e) }

    /**
     * A settings page's edits: the fields that differ between `base` and
     * `draft` go into the store; `then` runs once the live settings carry
     * them, so a test or sign-in that follows sees the new values.
     */
    fun saveSettings(base: Settings, draft: Settings, then: (() -> Unit)? = null) {
        viewModelScope.launch {
            var merged: Settings? = null
            settingsRepo.update { cur -> Settings.merge(cur, base, draft).also { merged = it } }
            withTimeoutOrNull(2_000) { settings.first { it == merged } }
            then?.invoke()
        }
    }

    /** The street address where the phone is, for About me; null (with a toast) when it cannot be had. */
    suspend fun currentAddress(): String? {
        val perms = listOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION)
        fun granted() = perms.any { androidx.core.content.ContextCompat.checkSelfPermission(ndApp, it) == android.content.pm.PackageManager.PERMISSION_GRANTED }
        if (!granted()) permissionRequester?.invoke(perms)
        if (!granted()) { toasts.tryEmit("Lumen needs the location permission for that"); return null }
        val a = currentAddress(ndApp)
        if (a == null) toasts.tryEmit("No location fix is available; is location turned on?")
        return a
    }

    fun updateSettings(transform: (Settings) -> Settings) {
        viewModelScope.launch { settingsRepo.update(transform) }
    }

    fun resetSettings() { viewModelScope.launch { settingsRepo.reset() } }

    // ── conversations ─────────────────────────────────────────────────────

    fun newChat() {
        followUps.value = null
        _currentId.value = null
        _pickedModel.value = ""
        discardPending()
        _pendingNoTools.value = false
    }

    fun openConversation(id: String) {
        followUps.value = null
        _currentId.value = id
        _pickedModel.value = ""
        discardPending()
    }

    /** Drops staged attachments, and the copies of pictures the composer imported for them. */
    private fun discardPending() {
        for (a in _pending.value) if (a.kind == "image") runCatching { java.io.File(a.data).delete() }
        _pending.value = emptyList()
    }

    /** Removes the messages from `position` on, and the picture files they carried. */
    private suspend fun dropFrom(cid: String, position: Int) {
        db.messages().listFrom(cid, position).forEach(::deleteAttachmentFiles)
        db.messages().deleteFrom(cid, position)
    }

    fun deleteConversation(id: String) {
        viewModelScope.launch {
            if (db.conversations().get(id)?.locked == true) { toasts.tryEmit("That chat is locked; unlock it first"); return@launch }
            if (_streaming.value?.conversationId == id) stop()
            for (m in db.messages().list(id)) deleteAttachmentFiles(m)
            db.conversations().delete(id)
            if (_currentId.value == id) newChat()
            deleteRemote(listOf(id))
        }
    }

    fun deleteConversations(ids: Collection<String>) {
        viewModelScope.launch {
            val gone = ArrayList<String>()
            var kept = 0
            for (id in ids) {
                if (db.conversations().get(id)?.locked == true) { kept++; continue }
                if (_streaming.value?.conversationId == id) stop()
                for (m in db.messages().list(id)) deleteAttachmentFiles(m)
                db.conversations().delete(id)
                if (_currentId.value == id) newChat()
                gone += id
            }
            if (kept > 0) toasts.tryEmit("$kept locked chat${if (kept == 1) " was" else "s were"} kept")
            deleteRemote(gone)
        }
    }

    fun favoriteConversation(id: String, favorite: Boolean) = flag(listOf(id)) { db.conversations().setFavorite(it, favorite) }
    fun favoriteConversations(ids: Collection<String>, favorite: Boolean) = flag(ids) { db.conversations().setFavorite(it, favorite) }
    fun lockConversation(id: String, locked: Boolean) = flag(listOf(id)) { db.conversations().setLocked(it, locked) }
    fun lockConversations(ids: Collection<String>, locked: Boolean) = flag(ids) { db.conversations().setLocked(it, locked) }

    /** Sets a flag on each chat, stamps the chat as edited so the deck takes it, and pushes it. */
    private fun flag(ids: Collection<String>, set: suspend (String) -> Unit) {
        viewModelScope.launch {
            val now = System.currentTimeMillis()
            for (id in ids) { set(id); db.conversations().bump(id, now); pushChat(id) }
        }
    }

    fun pinConversations(ids: Collection<String>, pinned: Boolean) = flag(ids) { db.conversations().pin(it, pinned) }

    /** Every chat but the locked ones, here and (one by one, so a lock holds on an older deck too) in the deck account. */
    fun deleteAllConversations() {
        viewModelScope.launch {
            stop()
            val victims = conversations.value.filter { !it.locked }
            for (c in victims) for (m in db.messages().list(c.id)) deleteAttachmentFiles(m)
            db.conversations().deleteUnlocked()
            if (_currentId.value != null && victims.any { it.id == _currentId.value }) newChat()
            deleteRemote(victims.map { it.id })
        }
    }

    fun renameConversation(id: String, title: String) {
        viewModelScope.launch { db.conversations().rename(id, title.trim().ifEmpty { "New chat" }); pushChat(id) }
    }

    fun pinConversation(id: String, pinned: Boolean) = flag(listOf(id)) { db.conversations().pin(it, pinned) }

    private fun deleteAttachmentFiles(m: MessageEntity) {
        for (a in ChatRequest.attachments(m)) if (a.kind == "image") runCatching { java.io.File(a.data).delete() }
    }

    // ── attachments ───────────────────────────────────────────────────────

    fun addImage(uri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            val ctx = getApplication<Application>()
            val f = runCatching { Images.importImage(ctx, uri, settings.value.maxImageMPixels) }.getOrNull()
            if (f == null) { toasts.tryEmit("Could not read that image"); return@launch }
            _pending.value = _pending.value + Attachment("image", Images.displayName(ctx, uri), "image/jpeg", f.absolutePath)
        }
    }

    fun addFile(uri: Uri) {
        viewModelScope.launch(Dispatchers.IO) {
            val ctx = getApplication<Application>()
            val name = Images.displayName(ctx, uri)
            val mime = ctx.contentResolver.getType(uri)
            if (mime?.startsWith("image/") == true) { addImage(uri); return@launch }
            if (!Images.looksText(mime, name)) { toasts.tryEmit("Only images and text files are supported"); return@launch }
            val text = runCatching { Images.readText(ctx, uri) }.getOrNull()
            if (text == null) { toasts.tryEmit("Could not read $name"); return@launch }
            _pending.value = _pending.value + Attachment("text", name, mime ?: "text/plain", text)
        }
    }

    fun removeAttachment(index: Int) {
        val cur = _pending.value
        if (index !in cur.indices) return
        cur[index].takeIf { it.kind == "image" }?.let { runCatching { java.io.File(it.data).delete() } }
        _pending.value = cur.filterIndexed { i, _ -> i != index }
    }

    // ── sending ───────────────────────────────────────────────────────────

    /** Creates the conversation on the first message; returns its id. */
    private suspend fun ensureConversation(title: String, modelId: String, now: Long): String {
        _currentId.value?.let { return it }
        val cid = UUID.randomUUID().toString()
        db.conversations().upsert(ConversationEntity(
            id = cid, title = ChatRequest.firstLineTitle(title, settings.value.titleUseFirstLine),
            model = modelId, createdAt = now, updatedAt = now, noTools = _pendingNoTools.value))
        _pendingNoTools.value = false
        _currentId.value = cid
        return cid
    }

    /** Sends a message; true when a model reply is now on its way (Live waits on that). */
    fun send(text: String): Boolean {
        val atts = _pending.value
        if (text.isBlank() && atts.isEmpty()) return false
        if (_streaming.value != null) return false
        followUps.value = null
        when (val cmd = ImageCommand.parse(text)) {
            is ImageCommand.Error -> { toasts.tryEmit(cmd.message); return false }
            is ImageCommand.Run -> { runImageCommand(text, cmd, atts); return false }
            ImageCommand.NotCommand -> {}
        }
        val model = selectedModel.value ?: run { toasts.tryEmit("No model is loaded on the server"); return false }
        _pending.value = emptyList()
        viewModelScope.launch {
            val now = System.currentTimeMillis()
            val cid = ensureConversation(text.ifBlank { atts.first().name }, model.id, now)
            val pos = (db.messages().maxPosition(cid) ?: -1) + 1
            db.messages().upsert(MessageEntity(
                id = UUID.randomUUID().toString(), conversationId = cid, role = "user", content = text.trim(),
                attachmentsJson = ChatRequest.json.encodeToString(atts), createdAt = now, position = pos))
            generate(cid, model, pos + 1, isFirstExchange = pos == 0)
        }
        return true
    }

    /** `/image …`: straight to the deck's image model, with no chat model in between. */
    private fun runImageCommand(text: String, cmd: ImageCommand.Run, atts: List<Attachment>) {
        val tool = tools.deckTools.value.takeIf { it.enabled && settings.value.deckTools }?.tools?.firstOrNull { it.name == "generate_image" }
        if (tool == null) {
            toasts.tryEmit(when {
                !deckSignedIn -> "Image generation needs the deck: the account circle → Sign in… → Username"
                !tools.deckTools.value.enabled -> "Tool calls are turned off for everyone (deck Settings → Chat Tools)"
                else -> "Image generation is not available: start sd-server from the deck's Servers panel"
            })
            return
        }
        var args = cmd.args
        val hasImage = atts.any { it.kind == "image" }
        if (hasImage && cmd.sourceImage == null) args = JsonObject(args + ("source_image" to JsonPrimitive("attached")))
        _pending.value = emptyList()
        viewModelScope.launch {
            val now = System.currentTimeMillis()
            val cid = ensureConversation(cmd.prompt, selectedModel.value?.id ?: "", now)
            if (cmd.sourceImage != null && !hasImage && lastImage(cid, cmd.sourceImage) == null) {
                toasts.tryEmit("no ${if (cmd.sourceImage == "last") "" else cmd.sourceImage + " "}image in this chat yet")
                _pending.value = atts
                return@launch
            }
            val pos = (db.messages().maxPosition(cid) ?: -1) + 1
            db.messages().upsert(MessageEntity(id = UUID.randomUUID().toString(), conversationId = cid, role = "user", content = text.trim(),
                attachmentsJson = ChatRequest.json.encodeToString(atts), createdAt = now, position = pos))
            val call = ToolCall(id = "call_" + UUID.randomUUID().toString().take(8), name = "generate_image", args = args.toString(),
                status = "running", source = DeckTool.GROUP)
            val msgId = UUID.randomUUID().toString()
            db.messages().upsert(MessageEntity(id = msgId, conversationId = cid, role = "assistant", content = "", model = selectedModel.value?.id ?: "",
                createdAt = now + 1, position = pos + 1, toolCallsJson = ChatRequest.json.encodeToString(listOf(call))))
            db.conversations().touch(cid, selectedModel.value?.id ?: "", now)
            streamJob = viewModelScope.launch {
                _streaming.value = Streaming(msgId, cid, toolCalls = listOf(call), status = "Generating the image…", imageCallId = call.id, imageStartedAt = now)
                val poll = launch { pollImageProgress() }
                var done = call
                try {
                    val r = withTimeout(tool.timeoutMs) { tool.run(args, toolContext(cid)) }
                    done = call.copy(status = if (r.isError) "error" else "done", result = clip(r.content))
                } catch (e: CancellationException) {
                    done = call.copy(status = "denied", result = "stopped")
                } catch (e: Exception) {
                    done = call.copy(status = "error", result = e.message ?: e.javaClass.simpleName)
                } finally {
                    poll.cancel()
                    withContext(NonCancellable) {
                        db.messages().get(msgId)?.let { db.messages().update(it.copy(toolCallsJson = ChatRequest.json.encodeToString(listOf(done)))) }
                        db.conversations().touch(cid, selectedModel.value?.id ?: "", System.currentTimeMillis())
                        _streaming.value = null
                    }
                }
                pushChat(cid)
            }
        }
    }

    fun stop() {
        streamJob?.cancel()
    }

    /** Re-generate an assistant message: drop it and everything after, then ask again. */
    fun regenerate(message: MessageEntity) {
        if (_streaming.value != null) return
        val model = selectedModel.value ?: return
        viewModelScope.launch {
            dropFrom(message.conversationId, message.position)
            generate(message.conversationId, model, message.position)
        }
    }

    /** Edit a user message in place; later messages are discarded and the reply regenerated. */
    fun editAndResend(message: MessageEntity, newText: String) {
        if (_streaming.value != null) return
        val model = selectedModel.value ?: return
        viewModelScope.launch {
            dropFrom(message.conversationId, message.position + 1)
            db.messages().update(message.copy(content = newText.trim()))
            if (message.position == 0 && settings.value.titleUseFirstLine) {
                db.conversations().rename(message.conversationId, ChatRequest.firstLineTitle(newText, true))
            }
            generate(message.conversationId, model, message.position + 1)
        }
    }

    /** Ask the model to keep writing the last assistant message. */
    fun continueMessage(message: MessageEntity) {
        if (_streaming.value != null) return
        val model = selectedModel.value ?: return
        viewModelScope.launch {
            dropFrom(message.conversationId, message.position + 1)
            generate(message.conversationId, model, message.position, continueFrom = message)
        }
    }

    fun deleteMessage(message: MessageEntity) {
        viewModelScope.launch { deleteAttachmentFiles(message); db.messages().delete(message); pushChat(message.conversationId) }
    }

    /** What one streamed round produced; tool calls mean another round follows. */
    private class RoundOutcome(val msgId: String, val content: String, val calls: List<ToolCall>, val error: String, val stopped: Boolean)

    /**
     * The agentic loop, as the web UI runs it: stream a reply; if the model
     * called tools, run them (asking first where the policy says so), append
     * the results and stream again, up to the configured number of rounds.
     */
    private suspend fun generate(cid: String, model: ModelInfo, position: Int, isFirstExchange: Boolean = false,
                                 continueFrom: MessageEntity? = null) {
        streamJob = viewModelScope.launch {
            val s = settings.value
            val chatOff = db.conversations().get(cid)?.noTools ?: false
            val active = tools.active(s, model, chatOff)
            val defs = if (active.isEmpty()) null else tools.definitions(active)
            val mems = if (s.useMemories) db.memories().list().map { it.text } else emptyList()
            var pos = position
            var cont = continueFrom
            var turns = 0
            var outcome: RoundOutcome? = null
            try {
                while (true) {
                    val o = streamRound(cid, model, pos, cont, s, defs, mems, active)
                    outcome = o
                    if (o.calls.isEmpty() || o.error.isNotEmpty() || o.stopped) break
                    if (!executeTools(cid, o.msgId, o.calls, active, model)) break
                    if (++turns >= s.agenticMaxTurns.coerceAtLeast(1)) {
                        toasts.tryEmit("Stopped after $turns tool rounds; raise Agentic turns in Settings to allow more")
                        break
                    }
                    pos++
                    cont = null
                }
            } finally {
                withContext(NonCancellable) { _streaming.value = null; _toolAsk.value = null; pushChat(cid) }
            }
            val wasVoice = voiceTurn || liveTurn
            if (liveTurn) liveAfter(outcome)
            val o = outcome ?: run { voiceTurn = false; return@launch }
            if (o.error.isEmpty() && !o.stopped) afterReply(o.content) else voiceTurn = false
            if (o.error.isEmpty() && !o.stopped && !wasVoice && s.followUps && o.content.isNotBlank()) {
                viewModelScope.launch { suggestFollowUps(cid, model, o.msgId, o.content) }
            }
            if (o.error.isNotEmpty()) toasts.tryEmit(o.error)
            else if (isFirstExchange && s.titleUseLlm && !o.stopped) {
                val history = db.messages().list(cid).filter { it.position < position }
                generateTitle(cid, model, history, o.content)
            }
        }
    }

    private suspend fun streamRound(cid: String, model: ModelInfo, position: Int, continueFrom: MessageEntity?, s: Settings,
                                    defs: JsonArray?, mems: List<String>, active: List<Tool>): RoundOutcome {
        val history = db.messages().list(cid).filter { it.position < position || (continueFrom != null && it.id == continueFrom.id) }
        val msgId = continueFrom?.id ?: UUID.randomUUID().toString()
        val now = System.currentTimeMillis()
        if (continueFrom == null) {
            db.messages().upsert(MessageEntity(id = msgId, conversationId = cid, role = "assistant", content = "",
                model = model.id, createdAt = now, position = position))
        }
        db.conversations().touch(cid, model.id, now)
        val body = ChatRequest.body(model, history, s, cont = continueFrom != null, tools = defs, memories = mems)

        val startContent = continueFrom?.content ?: ""
        val startThink = continueFrom?.think ?: ""
        _streaming.value = Streaming(msgId, cid, content = startContent, think = startThink)

        val content = StringBuilder(startContent)
        val think = StringBuilder(startThink)
        var stats: MessageStats? = null
        var usagePrompt: Int? = null; var usageCompletion: Int? = null
        var error = ""
        var firstTok: Long? = null
        var nTok = 0
        var lastPub = 0L
        var lastSave = System.currentTimeMillis()
        val t0 = System.currentTimeMillis()
        var progress: Float? = null
        var partial: List<PartialToolCall> = emptyList()
        var stopped = false

        fun liveCalls(): List<ToolCall> = partial.filter { it.name.isNotEmpty() }.map {
            ToolCall(id = it.id.ifEmpty { "call_" + it.name }, name = it.name, args = it.args, status = "pending", source = active.firstOrNull { t -> t.name == it.name }?.group)
        }

        fun publish(force: Boolean = false) {
            val now2 = System.currentTimeMillis()
            // every publish re-lays the whole reply's Markdown; a long one gets fewer, so streaming stays smooth
            val gap = when { content.length > 6000 -> 150; content.length > 2000 -> 80; else -> 40 }
            if (!force && now2 - lastPub < gap) return
            lastPub = now2
            val calls = liveCalls()
            val status = if (calls.isNotEmpty()) "Calling " + calls.joinToString(", ") { it.name } + "…" else null
            _streaming.value = Streaming(msgId, cid, content.toString(), think.toString(), progress, stats, t0, firstTok, nTok, calls, status)
        }

        try {
            api.streamChat(s.baseUrl, s.apiKey, body).collect { ev ->
                when (ev) {
                    is StreamEvent.Think -> { if (firstTok == null) firstTok = System.currentTimeMillis(); think.append(ev.delta); nTok++; progress = null }
                    is StreamEvent.Text -> { if (firstTok == null) firstTok = System.currentTimeMillis(); content.append(ev.delta); nTok++; progress = null }
                    is StreamEvent.ToolCalls -> { if (firstTok == null) firstTok = System.currentTimeMillis(); partial = ev.calls; nTok++; progress = null }
                    is StreamEvent.Progress -> progress = ev.fraction
                    is StreamEvent.Timings -> stats = MessageStats(ev.promptN, ev.predictedN, ev.promptPerSec, ev.predictedPerSec)
                    is StreamEvent.Usage -> { usagePrompt = ev.promptTokens; usageCompletion = ev.completionTokens }
                    is StreamEvent.Error -> error = ev.message
                    is StreamEvent.Finish, is StreamEvent.Served -> {}
                }
                publish()
                val nowSave = System.currentTimeMillis()
                if (nowSave - lastSave > 1500) {  // survive process death mid-stream
                    lastSave = nowSave
                    saveMessage(msgId, content.toString(), think.toString(), null, "", null)
                }
            }
        } catch (e: CancellationException) {
            stopped = true   // user pressed stop: keep what arrived
        } catch (e: ApiException) {
            error = if (e.status == 401) "The proxy needs a token: paste one as the API key in Settings (made under the deck's Settings → Proxy Auth Tokens)." else e.message ?: "HTTP ${e.status}"
        } catch (e: IOException) {
            error = e.message ?: "Network error"
        } catch (e: Exception) {
            error = e.message ?: e.javaClass.simpleName
        }

        // After a stop the coroutine is cancelled; the save must still happen.
        return withContext(NonCancellable) {
            val tEnd = System.currentTimeMillis()
            val finalStats = stats?.copy(seconds = (tEnd - t0) / 1000.0) ?: run {
                // no llama timings (vLLM): estimate from the stream
                val gen = firstTok?.let { (tEnd - it) / 1000.0 } ?: 0.0
                val n = usageCompletion ?: nTok
                if (n > 0) MessageStats(usagePrompt, n, null, if (gen > 0) n / gen else null, (tEnd - t0) / 1000.0, estimated = true) else null
            }
            // an inline <think> block the server did not split out
            var finalContent = content.toString().trim()
            var finalThink = think.toString().trim()
            if (finalContent.contains("<think>")) {
                val (c, t) = ChatRequest.splitThink(finalContent); finalContent = c; finalThink = (finalThink + " " + t).trim()
            }
            val calls = if (!stopped && error.isEmpty()) liveCalls().mapIndexed { i, c ->
                if (c.id.startsWith("call_") && c.id == "call_" + c.name) c.copy(id = "call_${UUID.randomUUID().toString().take(8)}_$i") else c
            } else emptyList()
            if (finalContent.isEmpty() && finalThink.isEmpty() && calls.isEmpty() && error.isEmpty() && !stopped) error = "the model returned nothing"
            saveMessage(msgId, finalContent, finalThink, finalStats, error, calls)
            _streaming.value = Streaming(msgId, cid, finalContent, finalThink, null, finalStats, t0, firstTok, nTok, calls, null)
            RoundOutcome(msgId, finalContent, calls, error, stopped)
        }
    }

    /**
     * The latest picture in a conversation, for generate_image's source_image:
     * one the user attached (as a data URL) or one a tool made (its deck URL).
     */
    private suspend fun lastImage(cid: String, which: String): String? {
        val wantAttached = which != "generated"
        val wantGenerated = which != "attached"
        for (m in db.messages().list(cid).asReversed()) {
            if (wantAttached && m.role == "user") {
                val f = ChatRequest.attachments(m).asReversed().firstOrNull { it.kind == "image" }?.let { java.io.File(it.data) }
                if (f != null && f.exists()) return Images.dataUrl(f)
            }
            if (wantGenerated && m.role == "assistant") {
                for (t in ChatRequest.toolCalls(m).asReversed()) {
                    if (t.name != "generate_image" || t.status != "done") continue
                    val url = runCatching { (ChatRequest.json.parseToJsonElement(t.result ?: "") as? JsonObject)?.get("url") as? JsonPrimitive }.getOrNull()?.contentOrNull
                    if (url != null && DeckApi.GENERATED.matches(url)) return url
                }
            }
        }
        return null
    }

    private fun toolContext(cid: String?, model: ModelInfo? = selectedModel.value) = ToolContext(
        getApplication(), settings.value, db, api, model,
        requestPermissions = { perms -> permissionRequester?.invoke(perms) ?: false },
        toast = { toasts.tryEmit(it) },
        deck = deck, conversationId = cid,
        lastImage = { which -> if (cid == null) null else lastImage(cid, which) },
    )

    /** While sd-server renders, fetch its step count and latent preview into the live state. */
    private suspend fun pollImageProgress() {
        while (currentCoroutineContextActive()) {
            val p = runCatching { deck.imageProgress() }.getOrNull()
            if (p != null) _streaming.value = _streaming.value?.let { s -> if (p.busy || p.previewB64 != null || s.imageProgress == null) s.copy(imageProgress = p) else s }
            delay(900)
        }
    }

    private suspend fun currentCoroutineContextActive(): Boolean = kotlin.coroutines.coroutineContext.isActive

    /** Runs each call in order, persisting status as it goes. False when the user stopped. */
    private suspend fun executeTools(cid: String, msgId: String, calls: List<ToolCall>, active: List<Tool>, model: ModelInfo): Boolean {
        val list = calls.toMutableList()
        suspend fun persist() {
            val snapshot = list.toList()
            db.messages().get(msgId)?.let { db.messages().update(it.copy(toolCallsJson = ChatRequest.json.encodeToString(snapshot))) }
            _streaming.value = _streaming.value?.copy(toolCalls = snapshot, status = snapshot.firstOrNull { it.status == "running" }?.let { "Running ${it.name}…" })
        }
        val ctx = toolContext(cid, model)
        for (i in list.indices) {
            val t = list[i]
            var poll: Job? = null
            try {
                val tool = active.firstOrNull { it.name == t.name }
                if (tool == null) { list[i] = t.copy(status = "error", result = "no enabled tool is called ${t.name}"); persist(); continue }
                val args = runCatching { ChatRequest.json.parseToJsonElement(t.args.ifBlank { "{}" }) as? JsonObject }.getOrNull()
                if (args == null) { list[i] = t.copy(status = "error", result = "the arguments are not valid JSON: ${t.args.take(200)}"); persist(); continue }
                if (tools.policy(tool, settings.value) == ToolPolicy.ASK) {
                    list[i] = t.copy(status = "asking"); persist()
                    val reply = CompletableDeferred<String>()
                    _toolAsk.value = ToolAsk(msgId, list[i], reply)
                    val answer = try { reply.await() } finally { _toolAsk.value = null }
                    if (answer == "always") settingsRepo.update { it.copy(toolPolicy = it.toolPolicy + (tool.key to ToolPolicy.ALLOW)) }
                    if (answer == "deny") { list[i] = list[i].copy(status = "denied", result = "The user declined to run this tool."); persist(); continue }
                }
                if (tool.permissions.isNotEmpty()) {
                    val app = getApplication<Application>()
                    val missing = tool.permissions.filter { androidx.core.content.ContextCompat.checkSelfPermission(app, it) != android.content.pm.PackageManager.PERMISSION_GRANTED }
                    val ok = missing.isEmpty() || ctx.requestPermissions(missing) ||
                        (tool.anyPermission && tool.permissions.any { androidx.core.content.ContextCompat.checkSelfPermission(app, it) == android.content.pm.PackageManager.PERMISSION_GRANTED })
                    if (!ok) {
                        val names = tool.permissions.joinToString(", ") { it.substringAfterLast('.').lowercase().replace('_', ' ') }
                        list[i] = list[i].copy(status = "error", result = "Lumen does not have the $names permission, so this tool could not run. Tell the user they can grant it under Android Settings → Apps → Lumen → Permissions.")
                        persist(); continue
                    }
                }
                list[i] = list[i].copy(status = "running"); persist()
                if (tool is DeckTool && tool.name == "generate_image") {
                    _streaming.value = _streaming.value?.copy(imageCallId = t.id, imageProgress = null, imageStartedAt = System.currentTimeMillis())
                    poll = viewModelScope.launch { pollImageProgress() }
                }
                val r = withTimeout(tool.timeoutMs) { tool.run(args, ctx) }
                list[i] = list[i].copy(status = if (r.isError) "error" else "done", result = clip(r.content)); persist()
            } catch (e: CancellationException) {
                withContext(NonCancellable) {
                    for (k in i until list.size) if (list[k].status !in setOf("done", "error", "denied")) list[k] = list[k].copy(status = "denied", result = "stopped")
                    persist()
                }
                poll?.cancel()
                return false
            } catch (e: Exception) {
                list[i] = list[i].copy(status = "error", result = e.message ?: e.javaClass.simpleName); persist()
            } finally {
                poll?.cancel()
                if (poll != null) _streaming.value = _streaming.value?.copy(imageCallId = null, imageProgress = null)
            }
        }
        return true
    }

    private suspend fun saveMessage(id: String, content: String, think: String, stats: MessageStats?, error: String, calls: List<ToolCall>?) {
        val cur = db.messages().get(id) ?: return
        db.messages().update(cur.copy(
            content = content, think = think, error = error,
            statsJson = stats?.let { ChatRequest.json.encodeToString(it) } ?: cur.statsJson,
            toolCallsJson = calls?.let { ChatRequest.json.encodeToString(it) } ?: cur.toolCallsJson))
    }

    private suspend fun generateTitle(cid: String, model: ModelInfo, history: List<MessageEntity>, reply: String) {
        val s = settings.value
        val user = history.lastOrNull { it.role == "user" }?.content ?: return
        val prompt = s.titlePrompt.ifBlank { Settings.DEFAULT_TITLE_PROMPT }
            .replace("{{USER}}", user.take(2000)).replace("{{ASSISTANT}}", reply.take(2000))
        val title = runCatching { api.complete(s.baseUrl, s.apiKey, ChatRequest.titleBody(model, prompt)) }.getOrNull()
            ?.let { ChatRequest.splitThink(it).first }?.trim()?.trim('"', '\'', '*', '#')?.lines()?.firstOrNull()?.trim()
        // the chat may have been deleted while the title was on its way; a new chat opened meanwhile is no reason to drop it
        if (!title.isNullOrBlank() && db.conversations().get(cid) != null) { db.conversations().rename(cid, title.take(80)); pushChat(cid) }
    }

    suspend fun exportConversation(cid: String): String = withContext(Dispatchers.IO) {
        val conv = db.conversations().get(cid) ?: return@withContext ""
        val sb = StringBuilder("# ${conv.title}\n\n")
        for (m in db.messages().list(cid)) {
            sb.append(if (m.role == "user") "## You\n\n" else "## Assistant\n\n")
            if (m.think.isNotBlank()) sb.append("<details><summary>Thinking</summary>\n\n").append(m.think).append("\n\n</details>\n\n")
            sb.append(m.content).append("\n\n")
        }
        sb.toString()
    }

    override fun onCleared() {
        bargeIn.stop()
        liveJobs.forEach { it.cancel() }
        voice.shutdown()
        streamJob?.cancel()
        super.onCleared()
    }
    companion object {
        /** Attachment names that came from the screen, so the overlay knows they are already added. */
        const val SCREEN_PREFIX = "Screen · "
    }
}

/** Parse stored stats; null when the message has none. */
fun MessageEntity.stats(): MessageStats? =
    statsJson.takeIf { it.isNotBlank() }?.let { runCatching { ChatRequest.json.decodeFromString<MessageStats>(it) }.getOrNull() }

/** Awaits the first settings emission; used where a suspend caller needs the live value. */
suspend fun StateFlow<Settings>.current(): Settings = first()
