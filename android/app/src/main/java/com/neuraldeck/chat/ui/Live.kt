package com.neuraldeck.chat.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.MicOff
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.voice.VoiceState

/**
 * Live: a full-screen spoken conversation, like Gemini Live. Lumen
 * listens, answers aloud as the reply arrives, and listens again. Talking
 * over it, or tapping anywhere, cuts the reply short; the turns are kept
 * in the chat like any other.
 */
@Composable
fun LiveScreen(vm: ChatViewModel) {
    val live by vm.live.collectAsStateWithLifecycle()
    val l = live ?: return
    val voice by vm.voiceState.collectAsStateWithLifecycle()
    val audible by vm.voiceAudible.collectAsStateWithLifecycle()
    val streaming by vm.streaming.collectAsStateWithLifecycle()
    BackHandler { vm.endLive() }
    // light icons on the dark Live screen, put back as they were when it closes
    val view = androidx.compose.ui.platform.LocalView.current
    androidx.compose.runtime.DisposableEffect(Unit) {
        val window = (view.context as? android.app.Activity)?.window
        val c = window?.let { androidx.core.view.WindowCompat.getInsetsController(it, view) }
        val prevStatus = c?.isAppearanceLightStatusBars
        val prevNav = c?.isAppearanceLightNavigationBars
        c?.isAppearanceLightStatusBars = false
        c?.isAppearanceLightNavigationBars = false
        onDispose {
            prevStatus?.let { c.isAppearanceLightStatusBars = it }
            prevNav?.let { c.isAppearanceLightNavigationBars = it }
        }
    }

    val phase = when {
        l.paused -> "Paused"
        voice is VoiceState.Listening -> "Listening"
        audible -> "Speaking"
        streaming != null || voice is VoiceState.Speaking -> "Thinking"
        else -> "Starting"
    }
    val interruptible = phase == "Speaking" || phase == "Thinking"
    val bg = Color(0xFF0E0F13)
    val fg = Color(0xFFE8EAED)
    val dim = Color(0xFF9AA0A6)

    Box(
        Modifier.fillMaxSize().background(bg)
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {
                when {
                    interruptible -> vm.liveInterrupt()
                    phase == "Paused" -> vm.liveTogglePause()
                }
            },
    ) {
        Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                LumenSpark(size = 18.dp)
                Spacer(Modifier.size(8.dp))
                Text("Live", color = fg, fontSize = 18.sp, fontWeight = FontWeight.Medium)
            }
            Spacer(Modifier.weight(1f))
            Orb(phase)
            Spacer(Modifier.height(36.dp))
            Text(
                when (phase) {
                    "Listening" -> (voice as? VoiceState.Listening)?.partial?.ifBlank { null } ?: "Listening…"
                    "Thinking" -> "Thinking…"
                    "Speaking" -> "Tap or start talking to interrupt"
                    "Paused" -> "Paused. Tap to talk"
                    else -> "Starting…"
                },
                color = if (phase == "Listening" && (voice as? VoiceState.Listening)?.partial?.isNotBlank() == true) fg else dim,
                fontSize = 18.sp, textAlign = TextAlign.Center, maxLines = 4, overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(16.dp))
            val caption = l.reply.takeLast(280).trim()
            if (caption.isNotEmpty() && phase != "Listening") {
                Text((if (l.reply.length > 280) "…" else "") + caption, color = fg.copy(alpha = 0.85f), fontSize = 15.sp,
                    textAlign = TextAlign.Center, maxLines = 6, overflow = TextOverflow.Ellipsis)
            } else if (l.heard.isNotEmpty() && phase != "Listening") {
                Text("“${l.heard}”", color = dim, fontSize = 15.sp, textAlign = TextAlign.Center, maxLines = 3, overflow = TextOverflow.Ellipsis)
            }
            Spacer(Modifier.weight(1f))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly, verticalAlignment = Alignment.CenterVertically) {
                LiveButton(if (l.paused) Icons.Outlined.MicOff else Icons.Outlined.Mic, if (l.paused) "Resume" else "Hold",
                    Color(0xFF2A2B30), fg) { vm.liveTogglePause() }
                LiveButton(Icons.Outlined.Close, "End", Color(0xFFD93025), Color.White) { vm.endLive() }
            }
        }
    }
}

@Composable
private fun LiveButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, bg: Color, fg: Color, onClick: () -> Unit) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(Modifier.size(64.dp).clip(CircleShape).background(bg).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
            Icon(icon, label, tint = fg, modifier = Modifier.size(28.dp))
        }
        Spacer(Modifier.height(8.dp))
        Text(label, color = Color(0xFF9AA0A6), fontSize = 13.sp)
    }
}

/** The glow in the middle: slow while thinking, lively while talking or listening, still when paused. */
@Composable
private fun Orb(phase: String) {
    val t = rememberInfiniteTransition(label = "orb")
    val pulse by t.animateFloat(0f, 1f, infiniteRepeatable(tween(if (phase == "Speaking") 700 else 1600, easing = LinearEasing), RepeatMode.Reverse), label = "pulse")
    val turn by t.animateFloat(0f, 360f, infiniteRepeatable(tween(9000, easing = LinearEasing)), label = "turn")
    val energy by animateFloatAsState(when (phase) { "Speaking" -> 1f; "Listening" -> 0.6f; "Thinking" -> 0.35f; else -> 0.1f }, label = "energy")
    Canvas(Modifier.size(220.dp)) {
        val r = size.minDimension / 2
        val scale = 0.62f + 0.18f * energy * pulse
        val a = Math.toRadians(turn.toDouble())
        val shift = Offset((kotlin.math.cos(a) * r * 0.18).toFloat(), (kotlin.math.sin(a) * r * 0.18).toFloat())
        drawCircle(Brush.radialGradient(listOf(Color(0xFF4285F4).copy(alpha = 0.35f), Color.Transparent), center = center, radius = r), radius = r)
        drawCircle(
            Brush.linearGradient(listOf(Color(0xFF4285F4), Color(0xFF9B72CB), Color(0xFFD96570)), start = center - shift * 3f, end = center + shift * 3f + Offset(r, r)),
            radius = r * scale, center = center + shift * (0.3f * energy),
        )
    }
}
