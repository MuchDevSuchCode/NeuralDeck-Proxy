package com.neuraldeck.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.OpenInFull
import androidx.compose.material.icons.outlined.Screenshot
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.assist.ScreenContext

/**
 * The overlay's sheet: a header with Live, the full app and Close, the
 * exchange so far, an "Add this screen" chip when Android passed the
 * screen over, and the same composer as the app.
 */
@Composable
fun OverlayPanel(vm: ChatViewModel, locked: Boolean, typeFirst: Boolean, autoScreen: Boolean, onClose: () -> Unit, onOpenApp: () -> Unit) {
    val messages by vm.messages.collectAsStateWithLifecycle()
    val streaming by vm.streaming.collectAsStateWithLifecycle()
    val toolAsk by vm.toolAsk.collectAsStateWithLifecycle()
    val pending by vm.pendingAttachments.collectAsStateWithLifecycle()
    val settings by vm.settings.collectAsStateWithLifecycle()
    val selected by vm.selectedModel.collectAsStateWithLifecycle()
    val connection by vm.connection.collectAsStateWithLifecycle()
    val deckTools by vm.deckTools.collectAsStateWithLifecycle()
    val chatToolsOff by vm.chatToolsOff.collectAsStateWithLifecycle()
    val voiceState by vm.voiceState.collectAsStateWithLifecycle()
    val followUps by vm.followUps.collectAsStateWithLifecycle()
    val screen by ScreenContext.state.collectAsStateWithLifecycle()
    val clipboard = LocalClipboardManager.current
    val snackbar = remember { SnackbarHostState() }
    LaunchedEffect(Unit) { vm.toasts.collect { snackbar.showSnackbar(it) } }
    val imageTool = deckTools.tools.any { it.name == "generate_image" }
    val toolsAvailable = settings.toolsEnabled && (selected?.caps?.tools ?: true)
    val listState = rememberLazyListState()
    LaunchedEffect(messages.size, streaming?.content?.length) { if (messages.isNotEmpty()) listState.scrollToItem(messages.size) }

    BoxWithConstraints(
        Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.32f))
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClose),
    ) {
        val maxList = maxHeight * 0.55f
        Column(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().imePadding()
                .clip(RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp))
                .background(MaterialTheme.colorScheme.background)
                .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null) {},
        ) {
          // the sheet is not a Surface, so text and icons get the theme's colour here rather than black
          androidx.compose.runtime.CompositionLocalProvider(androidx.compose.material3.LocalContentColor provides MaterialTheme.colorScheme.onBackground) {
            Box(Modifier.fillMaxWidth().padding(top = 8.dp), contentAlignment = Alignment.Center) {
                Box(Modifier.size(width = 32.dp, height = 4.dp).clip(CircleShape).background(MaterialTheme.colorScheme.outlineVariant))
            }
            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                LumenSpark(size = 20.dp, thinking = streaming != null)
                Spacer(Modifier.width(10.dp))
                Text("Lumen", style = MaterialTheme.typography.titleMedium)
                if (locked) {
                    Spacer(Modifier.width(8.dp))
                    Icon(Icons.Outlined.Lock, "On the lock screen", Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Spacer(Modifier.weight(1f))
                IconButton(onClick = vm::startLive) { Icon(Icons.Outlined.GraphicEq, "Live") }
                IconButton(onClick = onOpenApp) { Icon(Icons.Outlined.OpenInFull, "Open Lumen") }
                IconButton(onClick = onClose) { Icon(Icons.Outlined.Close, "Close") }
            }
            if (messages.isNotEmpty()) {
                LazyColumn(state = listState, modifier = Modifier.fillMaxWidth().heightIn(max = maxList).padding(horizontal = 16.dp)) {
                    items(messages.size, key = { messages[it].id }) { i ->
                        val m = messages[i]
                        val live = streaming?.takeIf { it.messageId == m.id }
                        if (m.role == "user") {
                            UserMessage(message = m, renderMarkdown = settings.renderUserMarkdown, enabled = streaming == null,
                                onCopy = { clipboard.setText(AnnotatedString(m.content)) }, onEdit = { vm.editAndResend(m, it) }, onDelete = { vm.deleteMessage(m) })
                        } else {
                            AssistantMessage(message = m, live = live, settings = settings, isLast = i == messages.lastIndex, enabled = streaming == null,
                                toolAsk = toolAsk, onToolAnswer = vm::answerToolAsk,
                                onCopy = { clipboard.setText(AnnotatedString(it)) }, onRegenerate = { vm.regenerate(m) },
                                onContinue = { vm.continueMessage(m) }, onDelete = { vm.deleteMessage(m) })
                        }
                        Spacer(Modifier.height(12.dp))
                    }
                    val fu = followUps
                    if (streaming == null && fu != null && fu.first == messages.last().id) item(key = "followups") {
                        FollowUpChips(fu.second) { vm.send(it) }
                        Spacer(Modifier.height(12.dp))
                    }
                }
            } else {
                Text(if (locked) "Ask anything. Tools stay off on the lock screen." else "How can I help?",
                    style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
            }
            val s = screen
            // offered once per call: after it has gone into a message it is part of the chat
            var screenUsed by remember(s?.at) { mutableStateOf(false) }
            // called by the gesture: the screen goes with the first question by itself, the picture only to a model that can see
            LaunchedEffect(s?.at) {
                if (!autoScreen || s == null) return@LaunchedEffect
                kotlinx.coroutines.delay(700)          // the text and the screenshot arrive separately
                val now = ScreenContext.state.value ?: return@LaunchedEffect
                if (screenUsed || vm.messages.value.isNotEmpty() || (now.text.isBlank() && now.shot == null)) return@LaunchedEffect
                screenUsed = true
                vm.addScreen(now, includeShot = vm.selectedModel.value?.caps?.vision != false)
            }
            // the chip stays on offer until the screen has actually been sent, so removing the attachment can be undone
            val screenSent = messages.any { m -> m.role == "user" && m.attachmentsJson.contains(ChatViewModel.SCREEN_PREFIX) }
            if (s != null && !screenSent && (s.text.isNotBlank() || s.shot != null) && pending.none { it.name.startsWith(ChatViewModel.SCREEN_PREFIX) }) {
                Row(
                    Modifier.padding(start = 16.dp, top = 4.dp).clip(RoundedCornerShape(12.dp))
                        .background(MaterialTheme.colorScheme.primaryContainer).clickable { screenUsed = true; vm.addScreen(s) }
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Outlined.Screenshot, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onPrimaryContainer)
                    Spacer(Modifier.width(8.dp))
                    Text(if (s.app.isNotBlank()) "Add this screen · ${s.app}" else "Add this screen",
                        style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onPrimaryContainer, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            SnackbarHost(snackbar)
            Composer(
                attachments = pending, streaming = streaming != null,
                canSend = (selected != null && connection !is Connection.Connecting) || imageTool,
                vision = selected?.caps?.vision ?: true, sharedText = vm.sharedText,
                toolsAvailable = toolsAvailable && !locked, toolsOn = !chatToolsOff, onToggleTools = vm::toggleChatTools,
                imageTool = imageTool && !locked,
                voice = voiceState, onMic = vm::startVoice, onStopVoice = vm::stopVoice,
                onRemoveAttachment = vm::removeAttachment, onAttachImage = vm::addImage, onAttachFile = vm::addFile,
                onSend = vm::send, onStop = { vm.stopVoice(); vm.stop() },
                onLive = vm::startLive, autoFocus = typeFirst,
            )
          }
        }
    }
}
