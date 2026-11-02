package com.neuraldeck.chat.ui

import android.net.Uri
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.AttachFile
import androidx.compose.material.icons.outlined.AutoAwesome
import androidx.compose.material.icons.outlined.Build
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.outlined.Image
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.VolumeOff
import com.neuraldeck.chat.voice.VoiceState
import androidx.compose.material.icons.outlined.Stop
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import com.neuraldeck.chat.data.db.Attachment
import kotlinx.coroutines.flow.MutableStateFlow
import java.io.File

/**
 * The composer as the Gemini app draws it: one rounded card low on the
 * page with the text on top and a row of controls beneath it: attach,
 * the Tools and Image chips, and the round send (or stop) button.
 */
@Composable
fun Composer(
    attachments: List<Attachment>, streaming: Boolean, canSend: Boolean, vision: Boolean,
    sharedText: MutableStateFlow<String?>,
    toolsAvailable: Boolean, toolsOn: Boolean, onToggleTools: () -> Unit,
    imageTool: Boolean,
    voice: VoiceState, onMic: () -> Unit, onStopVoice: () -> Unit,
    onRemoveAttachment: (Int) -> Unit, onAttachImage: (Uri) -> Unit, onAttachFile: (Uri) -> Unit,
    onSend: (String) -> Unit, onStop: () -> Unit,
    /** Live: shown in place of the send button while there is nothing to send, as Gemini does. */
    onLive: (() -> Unit)? = null,
    /** Open with the keyboard up (the widget's text pill). */
    autoFocus: Boolean = false,
) {
    // a TextFieldValue, so text put in from outside (a suggestion, a share, the Image chip) leaves the cursor at its end
    var field by rememberSaveable(stateSaver = TextFieldValue.Saver) { mutableStateOf(TextFieldValue("")) }
    val text = field.text
    val focus = remember { FocusRequester() }
    fun setText(t: String, takeFocus: Boolean = true) {
        field = TextFieldValue(t, selection = TextRange(t.length))
        if (takeFocus) runCatching { focus.requestFocus() }
    }
    var attachMenu by remember { mutableStateOf(false) }
    LaunchedEffect(autoFocus) { if (autoFocus) runCatching { focus.requestFocus() } }
    LaunchedEffect(Unit) {
        sharedText.collect { shared -> if (shared != null) { setText(shared); sharedText.value = null } }
    }
    val pickImage = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri -> uri?.let(onAttachImage) }
    val pickFile = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> uri?.let(onAttachFile) }
    val imageMode = text.startsWith("/image")

    Surface(color = MaterialTheme.colorScheme.background) {
        Column(Modifier.navigationBarsPadding().padding(start = 12.dp, end = 12.dp, top = 4.dp, bottom = 10.dp)) {
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(28.dp)).background(MaterialTheme.colorScheme.surfaceContainer)
                    .padding(start = 8.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
            ) {
                if (attachments.isNotEmpty()) {
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(start = 8.dp, top = 6.dp, bottom = 4.dp)) {
                        itemsIndexed(attachments) { i, a ->
                            Box {
                                if (a.kind == "image") {
                                    AsyncImage(model = File(a.data), contentDescription = a.name, contentScale = ContentScale.Crop,
                                        modifier = Modifier.size(76.dp).clip(RoundedCornerShape(16.dp)))
                                } else {
                                    Row(
                                        Modifier.heightIn(min = 44.dp).clip(RoundedCornerShape(16.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh)
                                            .padding(start = 12.dp, end = 30.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Icon(Icons.Outlined.Description, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                                        Spacer(Modifier.width(6.dp))
                                        Text(a.name, style = MaterialTheme.typography.labelMedium, maxLines = 1)
                                    }
                                }
                                IconButton(onClick = { onRemoveAttachment(i) }, modifier = Modifier.align(Alignment.TopEnd).size(24.dp)) {
                                    Icon(Icons.Outlined.Close, "Remove", Modifier.size(18.dp).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainerHighest).padding(2.dp))
                                }
                            }
                        }
                    }
                }
                Box(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 10.dp)) {
                    val listening = voice as? VoiceState.Listening
                    if (listening != null) Row(verticalAlignment = Alignment.CenterVertically) {
                        LumenSpark(size = 18.dp, thinking = true)
                        Spacer(Modifier.width(10.dp))
                        Text(listening.partial.ifBlank { "Listening…" }, style = MaterialTheme.typography.bodyLarge,
                            color = if (listening.partial.isBlank()) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                            maxLines = 4)
                    } else if (voice is VoiceState.Speaking && text.isEmpty()) Text("Speaking…",
                        color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyLarge)
                    else if (text.isEmpty()) Text(if (imageTool) "Ask Lumen, or /image a picture" else "Ask Lumen",
                        color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyLarge)
                    if (listening == null) BasicTextField(
                        value = field, onValueChange = { field = it },
                        modifier = Modifier.fillMaxWidth().heightIn(max = 180.dp).focusRequester(focus),
                        textStyle = LocalTextStyle.current.merge(MaterialTheme.typography.bodyLarge).copy(color = MaterialTheme.colorScheme.onSurface),
                        cursorBrush = SolidColor(MaterialTheme.colorScheme.primary),
                        keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                        maxLines = 8,
                    )
                }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Box {
                        IconButton(onClick = { attachMenu = true }, enabled = !streaming) { Icon(Icons.Outlined.Add, contentDescription = "Attach") }
                        DropdownMenu(expanded = attachMenu, onDismissRequest = { attachMenu = false }, shape = MaterialTheme.shapes.medium,
                            containerColor = MaterialTheme.colorScheme.surfaceContainerHigh) {
                            DropdownMenuItem(
                                text = { Text(if (vision) "Photo" else "Photo (model has no vision)") },
                                leadingIcon = { Icon(Icons.Outlined.Image, null) },
                                onClick = { attachMenu = false; pickImage.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                            )
                            DropdownMenuItem(
                                text = { Text("File") }, leadingIcon = { Icon(Icons.Outlined.AttachFile, null) },
                                onClick = { attachMenu = false; pickFile.launch(arrayOf("*/*")) },
                            )
                        }
                    }
                    if (toolsAvailable) ComposerChip("Tools", Icons.Outlined.Build, selected = toolsOn, enabled = !streaming, onClick = onToggleTools)
                    if (imageTool) ComposerChip("Image", Icons.Outlined.AutoAwesome, selected = imageMode, enabled = !streaming) {
                        setText(if (imageMode) text.removePrefix("/image").trimStart() else "/image " + text.trimStart())
                    }
                    Spacer(Modifier.weight(1f))
                    when (voice) {
                        is VoiceState.Listening -> FilledIconButton(onClick = onStopVoice, modifier = Modifier.size(40.dp),
                            colors = IconButtonDefaults.filledIconButtonColors(containerColor = MaterialTheme.colorScheme.primaryContainer, contentColor = MaterialTheme.colorScheme.onPrimaryContainer)) {
                            Icon(Icons.Outlined.Stop, contentDescription = "Stop listening", Modifier.size(20.dp))
                        }
                        is VoiceState.Speaking -> FilledIconButton(onClick = onStopVoice, modifier = Modifier.size(40.dp),
                            colors = IconButtonDefaults.filledIconButtonColors(containerColor = MaterialTheme.colorScheme.onSurface, contentColor = MaterialTheme.colorScheme.surface)) {
                            Icon(Icons.Outlined.VolumeOff, contentDescription = "Stop speaking", Modifier.size(20.dp))
                        }
                        VoiceState.Idle -> if (!streaming && text.isBlank() && attachments.isEmpty()) {
                            IconButton(onClick = onMic, enabled = canSend) { Icon(Icons.Outlined.Mic, contentDescription = "Speak") }
                        }
                    }
                    if (streaming) {
                        FilledIconButton(onClick = onStop, modifier = Modifier.size(40.dp),
                            colors = IconButtonDefaults.filledIconButtonColors(containerColor = MaterialTheme.colorScheme.onSurface, contentColor = MaterialTheme.colorScheme.surface)) {
                            Icon(Icons.Outlined.Stop, contentDescription = "Stop", Modifier.size(20.dp))
                        }
                    } else {
                        val ready = canSend && (text.isNotBlank() || attachments.isNotEmpty())
                        if (!ready && onLive != null && voice == VoiceState.Idle && text.isBlank() && attachments.isEmpty()) {
                            FilledIconButton(onClick = onLive, modifier = Modifier.size(40.dp),
                                colors = IconButtonDefaults.filledIconButtonColors(containerColor = MaterialTheme.colorScheme.primaryContainer, contentColor = MaterialTheme.colorScheme.onPrimaryContainer)) {
                                Icon(Icons.Outlined.GraphicEq, contentDescription = "Live", Modifier.size(20.dp))
                            }
                        } else FilledIconButton(onClick = { val t = text; setText("", takeFocus = false); onSend(t) }, enabled = ready, modifier = Modifier.size(40.dp),
                            colors = IconButtonDefaults.filledIconButtonColors(
                                containerColor = MaterialTheme.colorScheme.primary, contentColor = MaterialTheme.colorScheme.onPrimary,
                                disabledContainerColor = MaterialTheme.colorScheme.surfaceContainerHighest, disabledContentColor = MaterialTheme.colorScheme.outline)) {
                            Icon(Icons.AutoMirrored.Outlined.Send, contentDescription = "Send", Modifier.size(20.dp))
                        }
                    }
                }
            }
        }
    }
}

/** A pill under the text, lit when on: the Gemini app's toggles for its modes. */
@Composable
private fun ComposerChip(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, selected: Boolean, enabled: Boolean, onClick: () -> Unit) {
    FilterChip(
        selected = selected, onClick = onClick, enabled = enabled,
        label = { Text(label, style = MaterialTheme.typography.labelLarge) },
        leadingIcon = { Icon(icon, null, Modifier.size(18.dp)) },
        shape = CircleShape,
        border = null,
        colors = FilterChipDefaults.filterChipColors(
            containerColor = MaterialTheme.colorScheme.surfaceContainer,
            labelColor = MaterialTheme.colorScheme.onSurfaceVariant, iconColor = MaterialTheme.colorScheme.onSurfaceVariant,
            selectedContainerColor = MaterialTheme.colorScheme.primaryContainer,
            selectedLabelColor = MaterialTheme.colorScheme.onPrimaryContainer, selectedLeadingIconColor = MaterialTheme.colorScheme.onPrimaryContainer,
        ),
    )
}
