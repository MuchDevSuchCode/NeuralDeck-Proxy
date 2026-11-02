package com.neuraldeck.chat.voice

import android.app.Application
import android.content.Intent
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale
import kotlin.coroutines.resume

/** What the microphone and the speaker are doing, for the composer. */
sealed interface VoiceState {
    data object Idle : VoiceState
    /** The recogniser is open; `partial` is what it has made out so far. */
    data class Listening(val partial: String) : VoiceState
    data object Speaking : VoiceState
}

/** Which voice reads a reply. */
enum class VoiceEngine(val label: String) {
    /** The server's voice when the proxy has a speech backend, the phone's otherwise. */
    AUTO("Auto"),
    SERVER("Server"),
    PHONE("Phone"),
}

/** How a reply should be read. */
data class SpeakOptions(
    val engine: VoiceEngine = VoiceEngine.AUTO,
    /** A voice name from the server's list; blank for its default. */
    val serverVoice: String = "",
    /** A phone voice's name; blank for the best one installed. */
    val phoneVoice: String = "",
    val speed: Float = 1f,
)

/** One phone voice, for the picker. */
data class PhoneVoice(val name: String, val label: String)

/**
 * Listening and speaking for a spoken turn. Listening is the phone's own
 * recogniser. Speaking is either the server's text-to-speech through the
 * proxy (`synth`, set by the view model: a neural voice on the deck), played
 * sentence by sentence while the next piece renders, or the phone's engine.
 * Both Android services want the main thread, so every entry point hops
 * there.
 */
class Voice(private val app: Application, private val scope: CoroutineScope) {
    private val _state = MutableStateFlow<VoiceState>(VoiceState.Idle)
    val state: StateFlow<VoiceState> = _state.asStateFlow()
    private val main = Handler(Looper.getMainLooper())

    /**
     * Renders one piece of text on the server: the audio bytes and their
     * content type, or null when the server has no speech backend. Throws on
     * a failed request; the phone's voice then takes over.
     */
    var synth: (suspend (text: String, voice: String, speed: Float) -> Pair<ByteArray, String>?)? = null
    /** A line for the user when the server voice could not be used. */
    var onFallback: ((String) -> Unit)? = null

    val recognitionAvailable: Boolean get() = SpeechRecognizer.isRecognitionAvailable(app)

    init {
        // clips a killed process left behind
        scope.launch(Dispatchers.IO) { app.cacheDir.listFiles { f -> f.name.startsWith("tts-") }?.forEach { it.delete() } }
    }

    // ── listening ─────────────────────────────────────────────────────────

    private var recognizer: SpeechRecognizer? = null
    private var onHeard: ((String?) -> Unit)? = null

    /**
     * Opens the microphone. `onHeard` gets the best transcript, or null when
     * nothing was said, the user cancelled, or the recogniser failed
     * (`onError` gets a line for the failures worth showing).
     */
    fun listen(onHeard: (String?) -> Unit, onError: (String) -> Unit) = main.post {
        stopSpeakingNow()
        cancelListening()
        if (!recognitionAvailable) { onError("This phone has no speech recogniser"); onHeard(null); return@post }
        this.onHeard = onHeard
        val r = com.neuraldeck.chat.assist.Recognizers.external(app)?.let { SpeechRecognizer.createSpeechRecognizer(app, it) }
            ?: SpeechRecognizer.createSpeechRecognizer(app)
        recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { _state.value = VoiceState.Listening("") }
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onPartialResults(partialResults: Bundle?) {
                val best = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull() ?: return
                if (best.isNotBlank()) _state.value = VoiceState.Listening(best)
            }
            override fun onResults(results: Bundle?) {
                val best = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim()
                finish(best?.takeIf { it.isNotEmpty() })
            }
            override fun onError(error: Int) {
                when (error) {
                    SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT, SpeechRecognizer.ERROR_CLIENT -> {}
                    SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> onError("Lumen needs the microphone permission to listen")
                    SpeechRecognizer.ERROR_NETWORK, SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> onError("Speech recognition needs a network connection")
                    SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> onError("The speech recogniser is busy; try again")
                    SpeechRecognizer.ERROR_AUDIO -> onError("Could not open the microphone")
                    else -> onError("Speech recognition failed ($error)")
                }
                finish(null)
            }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        _state.value = VoiceState.Listening("")
        r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, app.packageName)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        })
    }

    /** Ends the current listen as "nothing heard": the user tapped stop. */
    fun stopListening() = main.post { if (recognizer != null) finish(null) }

    private fun finish(text: String?) {
        val cb = onHeard
        onHeard = null
        cancelListening()
        if (_state.value is VoiceState.Listening) _state.value = VoiceState.Idle
        cb?.invoke(text)
    }

    private fun cancelListening() {
        recognizer?.let { runCatching { it.cancel() }; runCatching { it.destroy() } }
        recognizer = null
    }

    // ── speaking ──────────────────────────────────────────────────────────

    private var onSpoken: (() -> Unit)? = null
    private var speakJob: Job? = null
    private var player: MediaPlayer? = null

    /** Sound is coming out right now (not just "a reply is on its way"): Live shows Speaking and listens for interruptions only then. */
    private val _audible = MutableStateFlow(false)
    val audible: StateFlow<Boolean> = _audible.asStateFlow()

    // ── streaming speech, for Live: sentences are spoken as the reply arrives ──

    private var stream: Channel<String>? = null
    private var streamKey = ""
    private var streamText = ""
    private var streamUsed = 0
    private var streamDone: (() -> Unit)? = null

    /** Opens a stream: what `feed` hands over is spoken in order until `endStream`. */
    fun beginStream(opts: SpeakOptions) = main.post {
        stopSpeakingNow()
        cancelListening()
        val ch = Channel<String>(Channel.UNLIMITED)
        stream = ch; streamKey = ""; streamText = ""; streamUsed = 0; streamDone = null
        _state.value = VoiceState.Speaking
        speakJob = scope.launch {
            try { consume(ch, opts) } catch (e: CancellationException) { return@launch }
            main.post {
                releasePlayer(); _audible.value = false
                if (stream === ch) stream = null
                val cb = streamDone; streamDone = null
                if (_state.value is VoiceState.Speaking) _state.value = VoiceState.Idle
                cb?.invoke()
            }
        }
    }

    /** The reply so far (Markdown, growing); `key` names the message, which changes between tool rounds. */
    fun feed(key: String, text: String) = main.post {
        val ch = stream ?: return@post
        if (key != streamKey) { flushRest(ch); streamKey = key; streamText = ""; streamUsed = 0 }
        streamText = text
        val cut = sentenceCut(text, streamUsed)
        if (cut > streamUsed) { send(ch, text.substring(streamUsed, cut)); streamUsed = cut }
    }

    /** The reply is complete: speak what is left, then call `onDone` once the last word has been said. */
    fun endStream(key: String, finalText: String, onDone: () -> Unit) = main.post {
        val ch = stream ?: run { onDone(); return@post }
        if (key != streamKey) { flushRest(ch); streamKey = key; streamUsed = 0 }
        streamText = finalText
        flushRest(ch)
        streamDone = onDone
        ch.close()
    }

    private fun flushRest(ch: Channel<String>) {
        if (streamUsed < streamText.length) send(ch, streamText.substring(streamUsed))
        streamUsed = streamText.length
    }

    private fun send(ch: Channel<String>, md: String) {
        val plain = spokenText(md)
        if (plain.isNotBlank()) ch.trySend(plain)
    }

    /**
     * The end of the last whole sentence after `from`, or `from` when there is
     * none yet. A fenced code block still open is never cut into.
     */
    private fun sentenceCut(t: String, from: Int): Int {
        var cut = from
        var i = t.length - 2
        while (i >= from) {
            val c = t[i]
            if ((c == '.' || c == '!' || c == '?' || c == ':' || c == '\n') && t[i + 1].isWhitespace()) { cut = i + 1; break }
            i--
        }
        if (cut - from < 12 && !(cut > from && t[cut - 1] == '\n')) return from
        val fences = Regex("```").findAll(t.substring(0, cut)).count()
        if (fences % 2 == 1) cut = minOf(cut, t.lastIndexOf("```", cut))
        return maxOf(cut, from)
    }

    /** Speaks the stream's pieces in order; the server renders the next one while this one plays. */
    private suspend fun consume(ch: Channel<String>, opts: SpeakOptions) = coroutineScope {
        val server = synth?.takeIf { opts.engine != VoiceEngine.PHONE }
        var useServer = server != null
        val clips = Channel<Pair<String, Deferred<Pair<ByteArray, String>?>?>>(2)
        launch {
            for (piece in ch) {
                val d = if (useServer && server != null) async(Dispatchers.IO) {
                    try { server(piece, opts.serverVoice, opts.speed) } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
                } else null
                clips.send(piece to d)
            }
            clips.close()
        }
        for ((piece, d) in clips) {
            val clip = d?.await()
            _audible.value = true
            if (clip != null) {
                val file = withContext(Dispatchers.IO) { File(app.cacheDir, "tts-${System.nanoTime()}.${ext(clip.second)}").apply { writeBytes(clip.first) } }
                play(file)
            } else {
                if (d != null) useServer = false     // the server failed: the rest goes to the phone
                speakOnPhone(piece, opts)
            }
        }
        _audible.value = false
    }

    /** Reads `text` (a reply, Markdown and all) aloud; `onDone` runs when it ends or is stopped. */
    fun speak(text: String, opts: SpeakOptions = SpeakOptions(), onDone: () -> Unit) = main.post {
        stopSpeakingNow()
        cancelListening()
        val plain = spokenText(text)
        if (plain.isBlank()) { onDone(); return@post }
        onSpoken = onDone
        _state.value = VoiceState.Speaking
        val server = synth?.takeIf { opts.engine != VoiceEngine.PHONE }
        speakJob = scope.launch {
            var spokenByServer = false
            try {
                _audible.value = true
                if (server != null) spokenByServer = speakFromServer(plain, opts, server)
                if (!spokenByServer) speakOnPhone(plain, opts)
            } catch (e: CancellationException) {
                return@launch
            } finally {
                main.post { releasePlayer(); _audible.value = false; if (_state.value is VoiceState.Speaking) spoken() }
            }
        }
    }

    fun stopSpeaking() = main.post { stopSpeakingNow() }

    /** The stop itself, for code already on the main thread: a posted stop would land after what it was meant to precede. */
    private fun stopSpeakingNow() {
        speakJob?.cancel(); speakJob = null
        stream?.close(); stream = null; streamDone = null
        _audible.value = false
        releasePlayer()
        runCatching { tts?.stop() }
        if (_state.value is VoiceState.Speaking) {
            onSpoken = null
            _state.value = VoiceState.Idle
        }
    }

    private fun spoken() {
        val cb = onSpoken
        onSpoken = null
        if (_state.value is VoiceState.Speaking) _state.value = VoiceState.Idle
        cb?.invoke()
    }

    // ── the server's voice ────────────────────────────────────────────────

    /**
     * Sentence groups go to the server one after another, each rendering
     * while the one before plays, so the first words come quickly and the
     * rest never waits. True when at least one piece played; false means
     * the server has no speech backend or the first piece failed.
     */
    private suspend fun speakFromServer(
        plain: String, opts: SpeakOptions, server: suspend (String, String, Float) -> Pair<ByteArray, String>?,
    ): Boolean {
        val pieces = chunk(plain, 280)
        var next = scope.async(Dispatchers.IO) { server(pieces[0], opts.serverVoice, opts.speed) }
        var played = 0
        for ((i, _) in pieces.withIndex()) {
            val clip = try {
                next.await()
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                onFallback?.invoke("Server voice failed (${e.message ?: e.javaClass.simpleName}); using the phone's voice")
                if (played == 0) return false
                speakOnPhone(pieces.drop(i).joinToString(" "), opts); return true
            } ?: run {
                if (played == 0) {
                    if (opts.engine == VoiceEngine.SERVER) onFallback?.invoke("The proxy has no speech backend; using the phone's voice")
                    return false
                }
                speakOnPhone(pieces.drop(i).joinToString(" "), opts); return true
            }
            if (i + 1 < pieces.size) next = scope.async(Dispatchers.IO) { server(pieces[i + 1], opts.serverVoice, opts.speed) }
            val file = withContext(Dispatchers.IO) {
                File(app.cacheDir, "tts-${System.nanoTime()}.${ext(clip.second)}").apply { writeBytes(clip.first) }
            }
            play(file)
            played++
        }
        return true
    }

    private fun ext(contentType: String) = when {
        "wav" in contentType -> "wav"; "ogg" in contentType || "opus" in contentType -> "ogg"
        "aac" in contentType || "mp4" in contentType -> "m4a"; "flac" in contentType -> "flac"; else -> "mp3"
    }

    /** Plays one clip to the end, or until cancelled. */
    private suspend fun play(file: File) = suspendCancellableCoroutine { cont ->
        main.post {
            // cancelled before this ran: nothing to play, and the file is ours to drop
            if (!cont.isActive) { file.delete(); return@post }
            releasePlayer()
            val mp = MediaPlayer()
            player = mp
            playingFile = file
            try {
                mp.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                mp.setDataSource(file.path)
                mp.setOnCompletionListener { if (cont.isActive) cont.resume(Unit) }
                mp.setOnErrorListener { _, _, _ -> if (cont.isActive) cont.resume(Unit); true }
                mp.prepare()
                mp.start()
            } catch (e: Exception) {
                if (cont.isActive) cont.resume(Unit)
            }
        }
        cont.invokeOnCancellation { main.post { releasePlayer() } }
    }

    private var playingFile: File? = null

    /** Lets go of the player, then of its clip file: the file is only deleted once nothing reads it. */
    private fun releasePlayer() {
        player?.let { runCatching { if (it.isPlaying) it.stop() }; runCatching { it.release() } }
        player = null
        playingFile?.delete(); playingFile = null
    }

    // ── the phone's voice ─────────────────────────────────────────────────

    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var ttsWaiters = ArrayList<(Boolean) -> Unit>()
    private var utterance = 0
    /** Runs when the current utterance ends; true means the engine reported an error. */
    private var utteranceDone: ((Boolean) -> Unit)? = null

    private fun engine(ready: (Boolean) -> Unit) {
        if (ttsReady) { ready(true); return }
        ttsWaiters += ready
        if (tts != null) return
        tts = TextToSpeech(app) { status ->
            main.post {
                ttsReady = status == TextToSpeech.SUCCESS
                if (ttsReady) {
                    tts?.language = Locale.getDefault()
                    tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                        override fun onStart(utteranceId: String?) {}
                        override fun onDone(utteranceId: String?) { main.post { if (utteranceId == "lumen-$utterance") utteranceDone?.invoke(false) } }
                        @Deprecated("Deprecated in Java")
                        override fun onError(utteranceId: String?) { main.post { if (utteranceId == "lumen-$utterance") utteranceDone?.invoke(true) } }
                        override fun onError(utteranceId: String?, errorCode: Int) { main.post { if (utteranceId == "lumen-$utterance") utteranceDone?.invoke(true) } }
                    })
                }
                val w = ttsWaiters; ttsWaiters = ArrayList()
                w.forEach { it(ttsReady) }
            }
        }
    }

    /** The installed voices for the phone's language, best first. */
    suspend fun phoneVoices(): List<PhoneVoice> = suspendCancellableCoroutine { cont ->
        main.post {
            engine { ok ->
                if (!ok || tts == null) { cont.resume(emptyList()); return@engine }
                val lang = Locale.getDefault().language
                val list = runCatching { tts!!.voices }.getOrNull().orEmpty()
                    .filter { it.locale.language == lang && !it.features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED) }
                    .sortedWith(compareBy<android.speech.tts.Voice> { it.isNetworkConnectionRequired }.thenByDescending { it.quality }.thenBy { it.name })
                    .map { PhoneVoice(it.name, phoneVoiceLabel(it)) }
                cont.resume(list)
            }
        }
    }

    private fun phoneVoiceLabel(v: android.speech.tts.Voice): String {
        val q = when {
            v.quality >= android.speech.tts.Voice.QUALITY_VERY_HIGH -> "very high"
            v.quality >= android.speech.tts.Voice.QUALITY_HIGH -> "high"
            v.quality >= android.speech.tts.Voice.QUALITY_NORMAL -> "normal"
            else -> "low"
        }
        return "${v.name} · ${v.locale.displayName} · $q${if (v.isNetworkConnectionRequired) " · online" else ""}"
    }

    private suspend fun speakOnPhone(plain: String, opts: SpeakOptions) = suspendCancellableCoroutine { cont ->
        main.post {
            engine { ok ->
                val t = tts
                if (!ok || t == null) { if (cont.isActive) cont.resume(Unit); return@engine }
                // The chosen voice, else the best one that lives on the phone: an
                // engine's "online" voices rank highest but fail without its
                // account or network, and a voice listed yet not downloaded
                // speaks silence.
                val picked = runCatching {
                    val voices = t.voices.orEmpty().filter { !it.features.contains(TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED) }
                    voices.firstOrNull { it.name == opts.phoneVoice }
                        ?: voices.filter { it.locale.language == Locale.getDefault().language }
                            .maxWithOrNull(compareBy<android.speech.tts.Voice> { !it.isNetworkConnectionRequired }.thenBy { it.quality })
                }.getOrNull()
                if (picked != null) runCatching { t.voice = picked }
                t.setSpeechRate(opts.speed.coerceIn(0.5f, 2f))
                val max = TextToSpeech.getMaxSpeechInputLength() - 1
                val chunks = chunk(plain, max)
                fun say(): Boolean {
                    val id = "lumen-${++utterance}"
                    var rc = TextToSpeech.ERROR
                    for ((i, c) in chunks.withIndex()) {
                        // only the last chunk carries the id the listener waits for
                        rc = t.speak(c, if (i == 0) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD, null, if (i == chunks.lastIndex) id else "lumen-part")
                    }
                    return rc == TextToSpeech.SUCCESS
                }
                var retried = false
                utteranceDone = { failed ->
                    if (failed && !retried && picked != null) {
                        // the chosen voice could not render: once more with the engine's own default
                        retried = true
                        runCatching { t.voice = t.defaultVoice }
                        if (!say()) { utteranceDone = null; if (cont.isActive) cont.resume(Unit) }
                    } else {
                        utteranceDone = null
                        if (cont.isActive) cont.resume(Unit)
                    }
                }
                if (!say()) utteranceDone?.invoke(true)
            }
        }
        cont.invokeOnCancellation { main.post { runCatching { tts?.stop() } } }
    }

    fun shutdown() = main.post {
        stopSpeakingNow()
        cancelListening()
        runCatching { tts?.shutdown() }
        tts = null; ttsReady = false
        _state.value = VoiceState.Idle
    }

    companion object {
        private val FENCE = Regex("```.*?```", RegexOption.DOT_MATCHES_ALL)
        private val IMAGE = Regex("!\\[[^\\]]*]\\([^)]*\\)")
        private val LINK = Regex("\\[([^\\]]+)]\\([^)]*\\)")
        private val TAG = Regex("<[^>]{1,80}>")
        private val HEADING = Regex("(?m)^#{1,6}\\s*")
        private val BULLET = Regex("(?m)^\\s*(?:[-*+]|\\d+[.)])\\s+")
        private val TABLE_RULE = Regex("(?m)^\\s*\\|?\\s*:?-{2,}:?\\s*(\\|\\s*:?-{2,}:?\\s*)*\\|?\\s*$")
        private val EMPHASIS = Regex("(\\*{1,3}|_{1,3}|~~)(?=\\S)(.+?)(?<=\\S)\\1")

        /** Markdown as it should be read: no fences, marks or link targets. */
        fun spokenText(md: String): String = md
            .replace(FENCE, " code omitted. ")
            .replace(IMAGE, "")
            .replace(LINK, "$1")
            .replace(TAG, "")
            .replace(TABLE_RULE, "")
            .replace(HEADING, "")
            .replace(BULLET, "")
            .replace(EMPHASIS, "$2")
            .replace("`", "")
            .replace("|", ", ")
            .replace(Regex("[ \\t]+"), " ")
            .replace(Regex("\\n{2,}"), "\n")
            .trim()

        /** Sentence groups of at most `max` characters, split at sentence ends. */
        fun chunk(s: String, max: Int): List<String> {
            if (s.length <= max) return listOf(s)
            val out = ArrayList<String>()
            var rest = s
            while (rest.length > max) {
                val cut = rest.lastIndexOfAny(charArrayOf('.', '!', '?', '\n'), max - 1).takeIf { it > max / 4 }
                    ?: rest.lastIndexOfAny(charArrayOf(',', ';', ':', ' '), max - 1).takeIf { it > max / 4 }
                    ?: (max - 1)
                out += rest.substring(0, cut + 1).trim()
                rest = rest.substring(cut + 1).trimStart()
            }
            if (rest.isNotBlank()) out += rest
            return out.filter { it.isNotBlank() }
        }
    }
}
