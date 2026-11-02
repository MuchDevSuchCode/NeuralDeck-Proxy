package com.neuraldeck.chat.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Build
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Edit
import androidx.compose.material.icons.outlined.ExpandLess
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import com.neuraldeck.chat.data.ChatRequest
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.db.Attachment
import com.neuraldeck.chat.data.db.MessageEntity
import com.neuraldeck.chat.data.db.MessageStats
import com.neuraldeck.chat.data.db.ToolCall
import java.io.File

/** The user's bubble: soft grey, rounded, a tight corner at the top right, long-press for Copy / Edit / Delete. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun UserMessage(
    message: MessageEntity, renderMarkdown: Boolean, enabled: Boolean,
    onCopy: () -> Unit, onEdit: (String) -> Unit, onDelete: () -> Unit,
) {
    var menu by remember { mutableStateOf(false) }
    var editing by rememberSaveable { mutableStateOf(false) }
    val atts = remember(message.attachmentsJson) { ChatRequest.attachments(message) }
    Row(Modifier.fillMaxWidth().padding(start = 48.dp), horizontalArrangement = Arrangement.End) {
        Box {
            // the whole message takes the long press, pictures included, so a photo-only message has its menu too;
            // the text is not selectable inline, because selection would eat the gesture: Copy is in the menu
            Column(
                horizontalAlignment = Alignment.End,
                modifier = Modifier.widthIn(max = 560.dp).clip(RoundedCornerShape(20.dp)).combinedClickable(onClick = {}, onLongClick = { menu = true }),
            ) {
                if (atts.isNotEmpty()) AttachmentStrip(atts)
                if (message.content.isNotBlank()) Box(
                    Modifier
                        .clip(RoundedCornerShape(20.dp, 4.dp, 20.dp, 20.dp))
                        .background(MaterialTheme.colorScheme.surfaceContainerHigh)
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                ) {
                    if (renderMarkdown) MarkdownText(message.content, color = MaterialTheme.colorScheme.onSurface, selectable = false)
                    else Text(message.content, color = MaterialTheme.colorScheme.onSurface, style = MaterialTheme.typography.bodyLarge)
                }
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }, shape = MaterialTheme.shapes.medium,
                    containerColor = MaterialTheme.colorScheme.surfaceContainer) {
                    DropdownMenuItem(text = { Text("Copy") }, leadingIcon = { Icon(Icons.Outlined.ContentCopy, null) }, onClick = { menu = false; onCopy() })
                    DropdownMenuItem(text = { Text("Edit") }, leadingIcon = { Icon(Icons.Outlined.Edit, null) }, enabled = enabled, onClick = { menu = false; editing = true })
                    DropdownMenuItem(text = { Text("Delete") }, leadingIcon = { Icon(Icons.Outlined.Delete, null) }, enabled = enabled, onClick = { menu = false; onDelete() })
            }
        }
    }
    if (editing) {
        var text by rememberSaveable { mutableStateOf(message.content) }
        AlertDialog(
            onDismissRequest = { editing = false },
            title = { Text("Edit message") },
            text = {
                OutlinedTextField(value = text, onValueChange = { text = it }, modifier = Modifier.fillMaxWidth(), minLines = 3, maxLines = 12,
                    shape = MaterialTheme.shapes.medium,
                    supportingText = { Text("Later messages are discarded and the reply regenerated.") })
            },
            confirmButton = { Button(onClick = { editing = false; if (text.isNotBlank()) onEdit(text) }) { Text("Resend") } },
            dismissButton = { TextButton(onClick = { editing = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun AttachmentStrip(atts: List<Attachment>) {
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(bottom = 6.dp)) {
        for (a in atts) {
            if (a.kind == "image" && File(a.data).exists()) {
                AsyncImage(
                    model = File(a.data), contentDescription = a.name, contentScale = ContentScale.Crop,
                    modifier = Modifier.size(140.dp).clip(RoundedCornerShape(16.dp)),
                )
            } else {
                Row(
                    Modifier.clip(RoundedCornerShape(16.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh).padding(horizontal = 12.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Outlined.Description, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.width(6.dp))
                    Text(a.name, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurface, maxLines = 1)
                }
            }
        }
    }
}

/**
 * A reply: the spark, then the thinking row, the tool rows, the text as
 * plain Markdown on the page, and a quiet row of actions once it is done.
 */
@Composable
fun AssistantMessage(
    message: MessageEntity, live: Streaming?, settings: Settings, isLast: Boolean, enabled: Boolean,
    toolAsk: ChatViewModel.ToolAsk? = null, onToolAnswer: (String) -> Unit = {},
    /** This reply's text and what follows it: a tool's picture is not shown twice when the reply embeds it. */
    laterText: String = message.content,
    onCopy: (String) -> Unit, onRegenerate: () -> Unit, onContinue: () -> Unit, onDelete: () -> Unit,
) {
    val content = live?.content ?: message.content
    val think = live?.think ?: message.think
    val generating = live != null
    val stats = live?.stats ?: remember(message.statsJson) { message.stats() }
    val stored = remember(message.toolCallsJson) { ChatRequest.toolCalls(message) }
    val calls = live?.toolCalls?.takeIf { it.isNotEmpty() } ?: stored
    val thinkingNow = generating && think.isNotEmpty() && content.isEmpty() && calls.isEmpty()
    /** A round that only called tools: the answer follows in the next message, so keep its footer quiet. */
    val toolOnly = content.isEmpty() && calls.isNotEmpty() && message.error.isBlank()
    val waiting = generating && content.isEmpty() && think.isEmpty() && (calls.isEmpty() || live.status != null)

    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 8.dp)) {
            LumenSpark(size = 22.dp, thinking = generating && content.isEmpty())
            if (waiting) {
                Spacer(Modifier.width(12.dp))
                val p = live.progress
                Text(live.status ?: if (p != null) "Reading the prompt… ${(p * 100).toInt()}%" else "Thinking…",
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (waiting && live.progress != null) {
            LinearProgressIndicator(progress = { live.progress }, modifier = Modifier.fillMaxWidth().padding(bottom = 8.dp, end = 48.dp))
        }
        if (think.isNotBlank()) {
            ThinkingBlock(think, active = thinkingNow, renderMarkdown = settings.renderThinkingMarkdown,
                expandedDefault = settings.showThoughtInProgress && generating)
        }
        for (c in calls) {
            val asking = toolAsk != null && toolAsk.messageId == message.id && toolAsk.call.id == c.id
            val imaging = live != null && live.imageCallId == c.id
            ToolCallCard(c, asking = asking, onAnswer = onToolAnswer,
                imageProgress = if (imaging) live.imageProgress else null, imageStartedAt = if (imaging) live.imageStartedAt else 0L)
            ToolMedia(c, if (generating) content else laterText)
        }
        if (content.isNotEmpty()) {
            MarkdownText(content + if (generating) " ▍" else "", modifier = Modifier.fillMaxWidth())
        }
        if (message.error.isNotBlank() && !generating) {
            Text(message.error, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(top = 4.dp))
        }
        if (!generating && toolOnly) {
            if (settings.showMessageStats && stats != null) {
                Text(statsText(stats), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline,
                    modifier = Modifier.padding(top = 2.dp, bottom = 6.dp))
            }
        } else if (!generating) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
                SmallAction(Icons.Outlined.ContentCopy, "Copy") { onCopy(content) }
                if (isLast) SmallAction(Icons.Outlined.Refresh, "Regenerate", enabled) { onRegenerate() }
                if (isLast && settings.enableContinue && content.isNotEmpty()) SmallAction(Icons.Outlined.PlayArrow, "Continue", enabled) { onContinue() }
                SmallAction(Icons.Outlined.Delete, "Delete", enabled) { onDelete() }
                Spacer(Modifier.width(8.dp))
                if (settings.showMessageStats && stats != null) {
                    Text(statsText(stats), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline)
                }
            }
        } else if (settings.showMessageStats && stats?.predictedPerSecond != null) {
            Text(statsText(stats), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline,
                modifier = Modifier.padding(top = 4.dp))
        }
    }
}

@Composable
private fun SmallAction(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(40.dp)) {
        Icon(icon, contentDescription = label, modifier = Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

fun statsText(s: MessageStats): String {
    val parts = ArrayList<String>()
    s.predictedTokens?.let { parts.add("$it tokens") }
    s.predictedPerSecond?.let { parts.add(String.format("%.1f tok/s", it)) }
    // a cached prompt is "processed" in no time at all, which llama reports as a rate in the millions: not a number worth showing
    s.promptPerSecond?.takeIf { it < 50_000 }?.let { pps -> s.promptTokens?.takeIf { it > 0 }?.let { parts.add("prompt $it @ ${String.format("%.0f", pps)}/s") } }
    s.seconds?.let { parts.add(String.format("%.1fs", it)) }
    return parts.joinToString(" · ") + if (s.estimated) " (est.)" else ""
}

/** "Show thinking": a plain row with a chevron; the thoughts open beneath it along a thin rail. */
@Composable
fun ThinkingBlock(think: String, active: Boolean, renderMarkdown: Boolean, expandedDefault: Boolean) {
    var expanded by rememberSaveable { mutableStateOf(expandedDefault) }
    LaunchedEffect(active) { if (!active && expandedDefault) expanded = false }
    Column(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
        Row(
            Modifier.clip(CircleShape).clickable { expanded = !expanded }.padding(start = 2.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(if (active) "Thinking…" else if (expanded) "Hide thinking" else "Show thinking", style = MaterialTheme.typography.labelLarge,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.width(4.dp))
            if (active) { CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp); Spacer(Modifier.width(4.dp)) }
            Icon(if (expanded) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        AnimatedVisibility(visible = expanded) {
            Row(Modifier.padding(top = 4.dp, bottom = 4.dp).height(IntrinsicSize.Min)) {
                Box(Modifier.width(2.dp).fillMaxHeight().background(MaterialTheme.colorScheme.outlineVariant, CircleShape))
                Spacer(Modifier.width(12.dp))
                Box(Modifier.weight(1f)) {
                    if (renderMarkdown) MarkdownText(think, color = MaterialTheme.colorScheme.onSurfaceVariant, textSizeSp = 14f)
                    else Text(think, style = MaterialTheme.typography.bodyMedium.copy(fontStyle = FontStyle.Italic), color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

private val PrettyJson = kotlinx.serialization.json.Json { prettyPrint = true }

private fun prettyArgs(args: String): String =
    runCatching { PrettyJson.encodeToString(kotlinx.serialization.json.JsonElement.serializer(), PrettyJson.parseToJsonElement(args)) }.getOrDefault(args)

/** The picture's shape from a generate_image call's arguments, for the progress frame. */
private fun imageAspect(args: String): Float {
    val o = runCatching { PrettyJson.parseToJsonElement(args) as? kotlinx.serialization.json.JsonObject }.getOrNull() ?: return 1f
    val w = (o["width"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toFloatOrNull() ?: return 1f
    val h = (o["height"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toFloatOrNull() ?: return 1f
    return if (w > 0 && h > 0) w / h else 1f
}

/** A friendlier name for a tool in the row: `web_search` reads as "Web search". */
private fun toolTitle(name: String): String =
    name.replace('_', ' ').replaceFirstChar { it.uppercase() }

/**
 * One tool call as a soft grey row: what ran and how it went, expandable
 * to the arguments and result, with approval buttons while it asks and
 * the live preview while sd-server renders a picture.
 */
@Composable
fun ToolCallCard(
    call: ToolCall, asking: Boolean, onAnswer: (String) -> Unit,
    imageProgress: com.neuraldeck.chat.net.ImageProgress? = null, imageStartedAt: Long = 0L,
) {
    val imaging = call.name == "generate_image" && call.status == "running"
    var expanded by rememberSaveable(call.id) { mutableStateOf(false) }
    val scheme = MaterialTheme.colorScheme
    val (statusText, statusColor) = when (call.status) {
        "pending" -> "Waiting" to scheme.onSurfaceVariant
        "asking" -> "Needs your approval" to scheme.primary
        "running" -> "Running" to scheme.primary
        "done" -> "Done" to scheme.onSurfaceVariant
        "denied" -> "Denied" to scheme.error
        else -> "Failed" to scheme.error
    }
    Column(
        Modifier.fillMaxWidth().padding(bottom = 8.dp)
            .clip(MaterialTheme.shapes.medium)
            .background(if (asking) scheme.primaryContainer.copy(alpha = 0.35f) else scheme.surfaceContainerLow),
    ) {
        Row(
            Modifier.fillMaxWidth().clickable { expanded = !expanded }.padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Outlined.Build, null, Modifier.size(18.dp), tint = scheme.onSurfaceVariant)
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(toolTitle(call.name), style = MaterialTheme.typography.labelLarge, color = scheme.onSurface)
                Text(listOfNotNull(statusText, call.source).joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = statusColor)
                if (!expanded && (call.status == "error" || call.status == "denied")) {
                    val reason = call.result?.lineSequence()?.firstOrNull { it.isNotBlank() }?.trim()
                    if (!reason.isNullOrEmpty()) Text(reason, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant, maxLines = 3,
                        overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
                }
            }
            if (call.status == "running") { CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp); Spacer(Modifier.width(8.dp)) }
            Icon(if (expanded) Icons.Outlined.ExpandLess else Icons.Outlined.ExpandMore, null, tint = scheme.onSurfaceVariant)
        }
        if (imaging) ImageGenProgress(imageProgress, imageAspect(call.args), if (imageStartedAt > 0) imageStartedAt else System.currentTimeMillis())
        if (asking) {
            Column(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 12.dp)) {
                Text("The model wants to run this with:", style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
                Text(prettyArgs(call.args), style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace), color = scheme.onSurface,
                    modifier = Modifier.padding(vertical = 6.dp), maxLines = 12)
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth()) {
                    TextButton(onClick = { onAnswer("deny") }) { Text("Deny") }
                    Spacer(Modifier.weight(1f))
                    FilledTonalButton(onClick = { onAnswer("always") }) { Text("Always") }
                    Button(onClick = { onAnswer("once") }) { Text("Allow") }
                }
            }
        }
        AnimatedVisibility(visible = expanded && !asking) {
            Column(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 12.dp)) {
                Text(call.name, style = MaterialTheme.typography.labelSmall.copy(fontFamily = FontFamily.Monospace), color = scheme.onSurfaceVariant)
                androidx.compose.foundation.text.selection.SelectionContainer {
                    Text(prettyArgs(call.args), style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace), color = scheme.onSurface)
                }
                if (call.result != null) {
                    Spacer(Modifier.height(8.dp))
                    Text("Result", style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant)
                    androidx.compose.foundation.text.selection.SelectionContainer {
                        Text(call.result.let { if (it.length > 4000) it.take(4000) + "\n…" else it },
                            style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                            color = if (call.status == "error" || call.status == "denied") scheme.error else scheme.onSurface)
                    }
                }
            }
        }
    }
}

@Composable
fun SystemMessageCard(text: String) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().padding(bottom = 12.dp).clip(MaterialTheme.shapes.medium)
            .background(MaterialTheme.colorScheme.surfaceContainerLow).clickable { expanded = !expanded }.padding(14.dp),
    ) {
        Text("System message", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(4.dp))
        Text(text, style = MaterialTheme.typography.bodySmall, maxLines = if (expanded) Int.MAX_VALUE else 2,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
