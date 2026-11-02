package com.neuraldeck.chat.voice

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.max
import kotlin.math.sqrt

/**
 * Hears the user start talking over Lumen's own voice, for Live. The
 * speech recogniser cannot run during playback without beeping and
 * hearing the reply, so this listens to the microphone's level instead,
 * through the echo canceller: it learns how loud the reply sounds in the
 * first half second, then calls `onSpeech` when something stays clearly
 * louder for about a quarter of a second.
 */
class BargeIn(private val ctx: Context) {
    private var job: Job? = null

    fun start(scope: CoroutineScope, onSpeech: () -> Unit) {
        stop()
        if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return
        job = scope.launch(Dispatchers.IO) {
            val rate = 16_000
            val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
            @Suppress("MissingPermission")
            val rec = runCatching {
                AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, rate, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, max(min, rate / 5 * 2))
            }.getOrNull() ?: return@launch
            if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); return@launch }
            val aec = if (AcousticEchoCanceler.isAvailable()) runCatching { AcousticEchoCanceler.create(rec.audioSessionId)?.apply { enabled = true } }.getOrNull() else null
            val ns = if (NoiseSuppressor.isAvailable()) runCatching { NoiseSuppressor.create(rec.audioSessionId)?.apply { enabled = true } }.getOrNull() else null
            try {
                rec.startRecording()
                val buf = ShortArray(rate / 50)        // 20 ms frames
                var frames = 0
                var floor = 0.0
                var loud = 0
                while (isActive) {
                    val n = rec.read(buf, 0, buf.size)
                    if (n <= 0) continue
                    var sum = 0.0
                    for (i in 0 until n) { val v = buf[i].toDouble(); sum += v * v }
                    val rms = sqrt(sum / n)
                    if (++frames <= 25) { floor = max(floor, rms); continue }   // the reply's own level, as the mic hears it
                    if (rms > max(floor * 3.0, 900.0)) {
                        if (++loud >= 12) { withContext(Dispatchers.Main) { onSpeech() }; break }
                    } else {
                        loud = max(0, loud - 1)
                        floor = floor * 0.98 + rms * 0.02
                    }
                }
            } finally {
                runCatching { rec.stop() }; rec.release()
                aec?.release(); ns?.release()
            }
        }
    }

    fun stop() { job?.cancel(); job = null }
}
