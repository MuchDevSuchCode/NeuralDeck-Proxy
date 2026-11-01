package com.neuraldeck.chat.ui

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaPlayer
import android.util.Base64
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.outlined.Pause
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import com.neuraldeck.chat.data.db.ToolCall
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.net.ImageProgress
import com.neuraldeck.chat.tools.DeckTool
import kotlinx.coroutines.delay
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull

/** How the chat reaches files the deck made: the deck's address and session, its cookie-bearing client, and what a tap does. */
data class DeckLinks(val base: String, val session: String, val client: okhttp3.OkHttpClient?, val onOpen: (String) -> Unit) {
    fun absolute(url: String): String = if (url.startsWith("/")) base.trimEnd('/') + url else url
}

val LocalDeckLinks = compositionLocalOf { DeckLinks("", "", null) {} }

private val lenient = Json { ignoreUnknownKeys = true; isLenient = true }

/** A tool result's fields, when it is JSON with a generated-file URL. */
class MediaResult(val url: String, val filename: String, val bytes: Long?, val size: String?, val seed: String?, val source: String?, val strength: String?)

fun mediaResult(call: ToolCall): MediaResult? {
    if (call.status != "done" || call.name !in DeckTool.MEDIA_TOOLS) return null
    val o = runCatching { lenient.parseToJsonElement(call.result ?: "") as? JsonObject }.getOrNull() ?: return null
    fun s(k: String) = (o[k] as? JsonPrimitive)?.contentOrNull
    val url = s("url")?.takeIf { DeckApi.GENERATED.matches(it) } ?: return null
    return MediaResult(url, s("filename") ?: DeckApi.publicName(url), (o["bytes"] as? JsonPrimitive)?.doubleOrNull?.toLong(),
        s("size"), s("seed"), s("source"), s("strength"))
}

fun fmtBytes(n: Long): String = when {
    n >= 1L shl 20 -> String.format("%.1f MB", n / (1024.0 * 1024))
    n >= 1024 -> String.format("%.0f KB", n / 1024.0)
    else -> "$n B"
}

/** What a media tool made, under its call row, unless the reply itself shows it. */
@Composable
fun ToolMedia(call: ToolCall, content: String) {
    val r = remember(call.result, call.status) { mediaResult(call) } ?: return
    if (content.contains(r.url)) return
    val links = LocalDeckLinks.current
    Column(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        when {
            call.name == "generate_image" -> {
                GeneratedImage(r.url)
                val bits = buildList {
                    r.size?.let { add(it) }; r.seed?.let { add("seed $it") }
                    when (r.source) { "img2img" -> add("from image, strength ${r.strength ?: ""}".trim()); "edit" -> add("edited from image") }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(bits.joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline, modifier = Modifier.weight(1f))
                    Text("download", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.clickable { links.onOpen(r.url) }.padding(4.dp))
                }
            }
            call.name == "speak" -> AudioChip(r.url)
            else -> FileChip(r.filename, r.bytes) { links.onOpen(r.url) }
        }
    }
}

/** A picture a tool made, loaded through the deck with its cookie; a tap downloads it. */
@Composable
fun GeneratedImage(url: String) {
    val links = LocalDeckLinks.current
    AsyncImage(
        model = links.absolute(url), contentDescription = "generated image", contentScale = ContentScale.Fit,
        modifier = Modifier.fillMaxWidth().heightIn(max = 420.dp).clip(RoundedCornerShape(14.dp))
            .background(MaterialTheme.colorScheme.surfaceContainerHigh).clickable { links.onOpen(url) },
    )
}

@Composable
fun FileChip(name: String, bytes: Long?, onClick: () -> Unit) {
    Row(
        Modifier.clip(RoundedCornerShape(12.dp)).background(MaterialTheme.colorScheme.secondaryContainer).clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.Description, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSecondaryContainer)
        Spacer(Modifier.width(8.dp))
        Column(Modifier.widthIn(max = 260.dp)) {
            Text(name, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSecondaryContainer, maxLines = 1)
            Text(listOfNotNull(bytes?.let(::fmtBytes), "tap to download").joinToString(" · "), style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSecondaryContainer.copy(alpha = 0.75f))
        }
        Spacer(Modifier.width(8.dp))
        Icon(Icons.Outlined.Download, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSecondaryContainer)
    }
}

/** A clip the speak tool made: play and pause, streamed from the deck with the cookie. */
@Composable
fun AudioChip(url: String) {
    val links = LocalDeckLinks.current
    val context = LocalContext.current
    var playing by remember(url) { mutableStateOf(false) }
    var loading by remember(url) { mutableStateOf(false) }
    val player = remember(url) { MediaPlayer() }
    var prepared by remember(url) { mutableStateOf(false) }
    DisposableEffect(url) { onDispose { runCatching { player.release() } } }
    fun toggle() {
        if (playing) { player.pause(); playing = false; return }
        if (prepared) { player.start(); playing = true; return }
        loading = true
        runCatching {
            player.reset()
            // MediaPlayer does its own HTTP, so the session cookie goes in as a header
            val headers = if (links.session.isNotBlank()) mapOf("Cookie" to (DeckApi.SESSION_COOKIE + "=" + links.session)) else emptyMap()
            player.setDataSource(context, android.net.Uri.parse(links.absolute(url)), headers)
            player.setOnPreparedListener { prepared = true; loading = false; it.start(); playing = true }
            player.setOnCompletionListener { playing = false }
            player.setOnErrorListener { _, _, _ -> loading = false; playing = false; prepared = false; true }
            player.prepareAsync()
        }.onFailure { loading = false }
    }
    Row(
        Modifier.clip(RoundedCornerShape(24.dp)).background(MaterialTheme.colorScheme.secondaryContainer).padding(start = 4.dp, end = 14.dp, top = 2.dp, bottom = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = { toggle() }, enabled = !loading) {
            if (loading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            else Icon(if (playing) Icons.Outlined.Pause else Icons.Outlined.PlayArrow, if (playing) "Pause" else "Play", tint = MaterialTheme.colorScheme.onSecondaryContainer)
        }
        Text(if (playing) "Playing…" else "Listen", style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSecondaryContainer)
        Spacer(Modifier.width(10.dp))
        Text("download", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.primary, modifier = Modifier.clickable { links.onOpen(url) })
    }
}

/**
 * The image-generation animation: sd-server's latent preview sharpening
 * up with a step counter, in the picture's own aspect ratio.
 */
@Composable
fun ImageGenProgress(p: ImageProgress?, aspect: Float, startedAt: Long) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while (true) { delay(1000); now = System.currentTimeMillis() } }
    val secs = ((now - startedAt) / 1000).coerceAtLeast(0)
    val bmp: Bitmap? = remember(p?.previewB64) {
        p?.previewB64?.let { b -> runCatching { Base64.decode(b, Base64.DEFAULT) }.getOrNull()?.let { BitmapFactory.decodeByteArray(it, 0, it.size) } }
    }
    val sharp = (p?.progress ?: 0f) >= 0.6f
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp)) {
        Box(
            Modifier.fillMaxWidth().heightIn(max = 320.dp).aspectRatio(aspect.coerceIn(0.4f, 2.5f)).clip(RoundedCornerShape(12.dp))
                .background(MaterialTheme.colorScheme.surfaceContainerHighest),
            contentAlignment = Alignment.Center,
        ) {
            if (bmp != null) Image(bmp.asImageBitmap(), null, Modifier.fillMaxSize().alpha(if (sharp) 1f else 0.85f), contentScale = ContentScale.Crop)
            else CircularProgressIndicator(Modifier.size(28.dp), strokeWidth = 3.dp)
        }
        Spacer(Modifier.height(6.dp))
        val text = when {
            p != null && p.busy && p.steps > 0 -> if (p.progress >= 1f) "decoding · ${secs}s" else "step ${p.step} of ${p.steps} · ${secs}s"
            p?.status == "completed" || bmp != null -> "finishing · ${secs}s"
            else -> "warming up · ${secs}s"
        }
        if (p != null && p.busy && p.steps > 0) LinearProgressIndicator(progress = { p.progress }, modifier = Modifier.fillMaxWidth())
        else LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
        Text(text, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
    }
}
