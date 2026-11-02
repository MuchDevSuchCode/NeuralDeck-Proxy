package com.neuraldeck.chat.assist

import android.app.assist.AssistContent
import android.app.assist.AssistStructure
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognitionService
import android.speech.SpeechRecognizer
import android.service.voice.VoiceInteractionService
import android.service.voice.VoiceInteractionSession
import android.service.voice.VoiceInteractionSessionService
import com.neuraldeck.chat.OverlayActivity
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.io.File
import java.io.FileOutputStream
import java.lang.ref.WeakReference

/** What was on screen when the assistant was called: the app, its visible text, a screenshot. */
data class Screen(val app: String, val text: String, val shot: String?, val at: Long)

/**
 * The screen the user called Lumen over. Android hands it to the session
 * a moment after the overlay opens, so the overlay watches this.
 */
object ScreenContext {
    private val _state = MutableStateFlow<Screen?>(null)
    val state: StateFlow<Screen?> = _state.asStateFlow()

    fun clear() { _state.value = null }

    internal fun put(app: String? = null, text: String? = null, shot: String? = null) {
        val cur = _state.value ?: Screen("", "", null, System.currentTimeMillis())
        _state.value = cur.copy(app = app ?: cur.app, text = text ?: cur.text, shot = shot ?: cur.shot)
    }
}

/**
 * The assistant service Android binds when Lumen is the digital assistant
 * app. The gesture opens a session (below); from the lock screen it opens
 * the overlay listening.
 */
class AssistService : VoiceInteractionService() {
    override fun onLaunchVoiceAssistFromKeyguard() {
        startActivity(Intent(this, OverlayActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(OverlayActivity.EXTRA_MODE, OverlayActivity.MODE_VOICE))
    }
}

class AssistSessionService : VoiceInteractionSessionService() {
    override fun onNewSession(args: Bundle?): VoiceInteractionSession = AssistSession(this)
}

/**
 * One press of the assistant gesture. It draws nothing itself: it opens the
 * overlay activity on top of the app in use, and passes on the screen's
 * text and screenshot when Android delivers them.
 */
class AssistSession(ctx: Context) : VoiceInteractionSession(ctx) {
    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        // the session's own window draws nothing but sits above everything: let touches and focus through to the overlay
        window?.window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or android.view.WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        current = WeakReference(this)
        ScreenContext.clear()
        startAssistantActivity(Intent(context, OverlayActivity::class.java).putExtra(OverlayActivity.EXTRA_MODE, OverlayActivity.MODE_ASSIST))
    }

    @Deprecated("Deprecated in Java")
    override fun onHandleAssist(data: Bundle?, structure: AssistStructure?, content: AssistContent?) {
        val pkg = structure?.activityComponent?.packageName
        val app = pkg?.let { p ->
            runCatching { context.packageManager.getApplicationLabel(context.packageManager.getApplicationInfo(p, 0)).toString() }.getOrNull() ?: p
        } ?: ""
        val text = structure?.let { screenText(it) } ?: ""
        val web = content?.webUri?.toString()
        ScreenContext.put(app = app, text = if (web != null) "Address: $web\n$text" else text)
    }

    override fun onHandleScreenshot(screenshot: Bitmap?) {
        val bmp = screenshot ?: return
        val f = File(context.cacheDir, "screen-${System.currentTimeMillis()}.jpg")
        runCatching { FileOutputStream(f).use { bmp.compress(Bitmap.CompressFormat.JPEG, 85, it) } }
            .onSuccess { ScreenContext.put(shot = f.absolutePath) }
    }

    override fun onHide() {
        super.onHide()
        if (current?.get() === this) current = null
    }

    companion object {
        @Volatile var current: WeakReference<AssistSession>? = null

        /** The visible text of every window, top to bottom, without repeats, capped for a prompt. */
        fun screenText(s: AssistStructure, max: Int = 6000): String {
            val out = StringBuilder()
            var last = ""
            fun walk(n: AssistStructure.ViewNode) {
                if (out.length >= max) return
                if (n.visibility == android.view.View.VISIBLE) {
                    val t = (n.text?.toString() ?: n.contentDescription?.toString())?.trim()
                    if (!t.isNullOrEmpty() && t != last && t.length > 1) { out.append(t).append('\n'); last = t }
                    for (i in 0 until n.childCount) walk(n.getChildAt(i))
                }
            }
            for (w in 0 until s.windowNodeCount) s.getWindowNodeAt(w).rootViewNode?.let(::walk)
            return out.toString().take(max).trim()
        }
    }
}

/** The speech recogniser to use: the phone's own, never Lumen's relay below. */
object Recognizers {
    private val PREFERRED = listOf("com.google.android.tts", "com.google.android.googlequicksearchbox", "com.google.android.as")

    fun external(ctx: Context): ComponentName? {
        val list = ctx.packageManager.queryIntentServices(Intent(RecognitionService.SERVICE_INTERFACE), 0)
            .map { ComponentName(it.serviceInfo.packageName, it.serviceInfo.name) }
            .filter { it.packageName != ctx.packageName }
        return list.minByOrNull { c -> PREFERRED.indexOf(c.packageName).let { if (it < 0) PREFERRED.size else it } }
    }
}

/**
 * An assistant app must name a speech recogniser, and choosing the app
 * makes that recogniser the phone's default. This one hands every request
 * to the phone's own recogniser, so dictation everywhere keeps working.
 */
class LumenRecognitionService : RecognitionService() {
    private var inner: SpeechRecognizer? = null

    override fun onStartListening(intent: Intent, cb: Callback) {
        inner?.destroy()
        val comp = Recognizers.external(this) ?: run { runCatching { cb.error(SpeechRecognizer.ERROR_CLIENT) }; return }
        val r = SpeechRecognizer.createSpeechRecognizer(this, comp)
        inner = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) { runCatching { cb.readyForSpeech(params ?: Bundle()) } }
            override fun onBeginningOfSpeech() { runCatching { cb.beginningOfSpeech() } }
            override fun onRmsChanged(rmsdB: Float) { runCatching { cb.rmsChanged(rmsdB) } }
            override fun onBufferReceived(buffer: ByteArray?) { buffer?.let { runCatching { cb.bufferReceived(it) } } }
            override fun onEndOfSpeech() { runCatching { cb.endOfSpeech() } }
            override fun onError(error: Int) { runCatching { cb.error(error) } }
            override fun onResults(results: Bundle?) { runCatching { cb.results(results ?: Bundle()) } }
            override fun onPartialResults(partialResults: Bundle?) { runCatching { cb.partialResults(partialResults ?: Bundle()) } }
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(intent)
    }

    override fun onStopListening(cb: Callback) { inner?.stopListening() }
    override fun onCancel(cb: Callback) { inner?.cancel() }
    override fun onDestroy() { inner?.destroy(); inner = null; super.onDestroy() }
}
