package com.neuraldeck.chat.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AddComment
import androidx.compose.material.icons.outlined.ArrowDownward
import androidx.compose.material.icons.outlined.HelpOutline
import androidx.compose.material.icons.outlined.Login
import androidx.compose.material.icons.outlined.Logout
import androidx.compose.material.icons.outlined.Menu
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.CenterAlignedTopAppBar
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.net.ModelInfo
import kotlinx.coroutines.launch

@Composable
fun AppRoot(vm: ChatViewModel) {
    var showSettings by rememberSaveable { mutableStateOf(false) }
    val settings by vm.settings.collectAsStateWithLifecycle()
    val links = remember(settings.deckBase, settings.deckSession) {
        DeckLinks(settings.deckBase, settings.deckSession, vm.deck.client, vm::openGenerated)
    }
    CompositionLocalProvider(LocalDeckLinks provides links) {
        val live by vm.live.collectAsStateWithLifecycle()
        if (showSettings) {
            BackHandler { showSettings = false }
            SettingsScreen(vm, onBack = { showSettings = false })
        } else {
            ChatScreen(vm, onOpenSettings = { showSettings = true })
        }
        if (live != null) LiveScreen(vm)
    }
}

/**
 * The chat, in the shape of the Gemini app: a quiet top bar with the model
 * in the middle and the account circle at the right, replies as plain text
 * under the spark, your messages in soft bubbles, and the rounded composer.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(vm: ChatViewModel, onOpenSettings: () -> Unit) {
    val settings by vm.settings.collectAsStateWithLifecycle()
    val conversations by vm.conversations.collectAsStateWithLifecycle()
    val currentId by vm.currentId.collectAsStateWithLifecycle()
    val messages by vm.messages.collectAsStateWithLifecycle()
    val models by vm.models.collectAsStateWithLifecycle()
    val selected by vm.selectedModel.collectAsStateWithLifecycle()
    val streaming by vm.streaming.collectAsStateWithLifecycle()
    val toolAsk by vm.toolAsk.collectAsStateWithLifecycle()
    val connection by vm.connection.collectAsStateWithLifecycle()
    val pending by vm.pendingAttachments.collectAsStateWithLifecycle()
    val chatToolsOff by vm.chatToolsOff.collectAsStateWithLifecycle()
    val deckState by vm.deckState.collectAsStateWithLifecycle()
    val deckTools by vm.deckTools.collectAsStateWithLifecycle()
    val voiceState by vm.voiceState.collectAsStateWithLifecycle()
    val followUps by vm.followUps.collectAsStateWithLifecycle()

    val drawerState = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val context = androidx.compose.ui.platform.LocalContext.current
    val snackbar = remember { SnackbarHostState() }
    val clipboard = LocalClipboardManager.current
    val listState = rememberLazyListState()
    var accountMenu by remember { mutableStateOf(false) }
    var showHelp by rememberSaveable { mutableStateOf(false) }
    var showSignIn by rememberSaveable { mutableStateOf(false) }

    LaunchedEffect(Unit) { vm.toasts.collect { snackbar.showSnackbar(it) } }

    // Stick to the bottom while generating, unless the reader scrolled up.
    val atBottom by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull() ?: return@derivedStateOf true
            last.index >= info.totalItemsCount - 1 && last.offset + last.size <= info.viewportEndOffset + 48
        }
    }
    // A finger drag releases the follow; reaching the bottom again re-arms it.
    var follow by remember { mutableStateOf(true) }
    val dragged by listState.interactionSource.collectIsDraggedAsState()
    LaunchedEffect(dragged) { if (dragged) follow = false }
    LaunchedEffect(atBottom) { if (atBottom) follow = true }
    val showSystem = settings.showSystemMessage && settings.systemMessage.isNotBlank()
    val showFollowUps = streaming == null && messages.isNotEmpty() && followUps?.first == messages.last().id
    val itemCount = messages.size + 1 + (if (showSystem) 1 else 0) + (if (showFollowUps) 1 else 0)
    val tail = streaming?.content?.length ?: 0
    val tailThink = streaming?.think?.length ?: 0
    val tailTools = streaming?.toolCalls?.joinToString { it.status } ?: ""
    LaunchedEffect(messages.size, tail, tailThink, tailTools, toolAsk?.call?.id, currentId, streaming?.progress, streaming?.imageProgress?.step, showFollowUps) {
        if (follow && messages.isNotEmpty()) listState.scrollToItem(itemCount - 1)
    }
    LaunchedEffect(currentId) { follow = true }

    BackHandler(enabled = drawerState.isOpen) { scope.launch { drawerState.close() } }

    val imageTool = deckTools.tools.any { it.name == "generate_image" }
    val toolsAvailable = settings.toolsEnabled && (selected?.caps?.tools ?: true)
    val userName = settings.meName.trim().ifBlank { null } ?: (deckState as? DeckState.SignedIn)?.user?.takeIf { it.auth }?.name

    ModalNavigationDrawer(
        drawerState = drawerState,
        drawerContent = {
            ConversationDrawer(
                conversations = conversations, currentId = currentId, connection = connection,
                open = drawerState.isOpen, onDeck = vm.deckSignedIn && settings.deckSyncChats,
                onNew = { vm.newChat(); scope.launch { drawerState.close() } },
                onOpen = { vm.openConversation(it); scope.launch { drawerState.close() } },
                onDelete = vm::deleteConversation, onRename = vm::renameConversation, onPin = vm::pinConversation,
                onFavorite = vm::favoriteConversation, onLock = vm::lockConversation,
                onFavoriteMany = vm::favoriteConversations, onLockMany = vm::lockConversations,
                onShare = { id ->
                    scope.launch {
                        val md = vm.exportConversation(id)
                        if (md.isNotBlank()) {
                            val send = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                                type = "text/plain"
                                putExtra(android.content.Intent.EXTRA_TEXT, md)
                                putExtra(android.content.Intent.EXTRA_SUBJECT, md.lineSequence().first().removePrefix("# ").trim())
                            }
                            context.startActivity(android.content.Intent.createChooser(send, "Share chat"))
                        }
                    }
                },
                onDeleteMany = vm::deleteConversations, onPinMany = vm::pinConversations, onDeleteAll = vm::deleteAllConversations,
                onRefresh = { vm.refreshModels(); vm.syncChats(quiet = false) },
                onSettings = { scope.launch { drawerState.close() }; onOpenSettings() },
            )
        },
    ) {
        Scaffold(
            modifier = Modifier.imePadding(),
            containerColor = MaterialTheme.colorScheme.background,
            topBar = {
                CenterAlignedTopAppBar(
                    title = {
                        ModelPickerBar(models = models, selected = selected, settings = settings,
                            onSelect = vm::selectModel, onEffort = vm::setEffort, onRefresh = vm::refreshModels)
                    },
                    navigationIcon = {
                        IconButton(onClick = { scope.launch { drawerState.open() } }) {
                            Icon(Icons.Outlined.Menu, contentDescription = "Chats")
                        }
                    },
                    actions = {
                        IconButton(onClick = vm::newChat, enabled = currentId != null || pending.isNotEmpty()) {
                            Icon(Icons.Outlined.AddComment, contentDescription = "New chat")
                        }
                        Box(Modifier.padding(end = 8.dp)) {
                            AccountCircle(name = userName, onClick = { accountMenu = true })
                            DropdownMenu(
                                expanded = accountMenu, onDismissRequest = { accountMenu = false },
                                shape = MaterialTheme.shapes.medium, containerColor = MaterialTheme.colorScheme.surfaceContainer,
                            ) {
                                Text(
                                    when (val d = deckState) {
                                        is DeckState.SignedIn -> if (d.user.auth) "Signed in to the deck as ${d.user.name}" else "Connected to the deck"
                                        is DeckState.Connecting -> "Connecting to the deck…"
                                        is DeckState.SignedOut -> "Not signed in to the deck"
                                    },
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                                )
                                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                                DropdownMenuItem(
                                    text = { Text("Tools for this chat") },
                                    leadingIcon = { Checkbox(checked = !chatToolsOff, onCheckedChange = null) },
                                    enabled = toolsAvailable,
                                    onClick = { accountMenu = false; vm.toggleChatTools() },
                                )
                                DropdownMenuItem(text = { Text("Tool help") }, leadingIcon = { Icon(Icons.Outlined.HelpOutline, null) },
                                    onClick = { accountMenu = false; showHelp = true })
                                DropdownMenuItem(text = { Text("Sign in…") }, leadingIcon = { Icon(Icons.Outlined.Login, null) },
                                    onClick = { accountMenu = false; showSignIn = true })
                                (deckState as? DeckState.SignedIn)?.takeIf { it.user.auth }?.let {
                                    DropdownMenuItem(text = { Text("Sign out of the deck") }, leadingIcon = { Icon(Icons.Outlined.Logout, null) },
                                        onClick = { accountMenu = false; vm.deckLogout() })
                                }
                                DropdownMenuItem(text = { Text("Settings") }, leadingIcon = { Icon(Icons.Outlined.Settings, null) },
                                    onClick = { accountMenu = false; onOpenSettings() })
                            }
                        }
                    },
                    colors = TopAppBarDefaults.centerAlignedTopAppBarColors(
                        containerColor = MaterialTheme.colorScheme.background,
                        scrolledContainerColor = MaterialTheme.colorScheme.background,
                    ),
                )
            },
            bottomBar = {
                Composer(
                    attachments = pending, streaming = streaming != null,
                    canSend = (selected != null && connection !is Connection.Connecting) || imageTool,
                    vision = selected?.caps?.vision ?: true,
                    sharedText = vm.sharedText,
                    toolsAvailable = toolsAvailable, toolsOn = !chatToolsOff, onToggleTools = vm::toggleChatTools,
                    imageTool = imageTool,
                    voice = voiceState, onMic = vm::startVoice, onStopVoice = vm::stopVoice,
                    onRemoveAttachment = vm::removeAttachment, onAttachImage = vm::addImage, onAttachFile = vm::addFile,
                    onSend = vm::send, onStop = { vm.stopVoice(); vm.stop() },
                    onLive = vm::startLive,
                )
            },
            snackbarHost = { SnackbarHost(snackbar) },
        ) { padding ->
            Box(Modifier.fillMaxSize().padding(padding)) {
                if (messages.isEmpty()) {
                    EmptyState(
                        connection = connection, model = selected, deckState = deckState, userName = userName, imageTool = imageTool,
                        onSuggest = { vm.sharedText.value = it }, onRetry = vm::refreshModels, onSettings = onOpenSettings, onSignIn = { showSignIn = true },
                    )
                } else {
                    LazyColumn(
                        state = listState, modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
                    ) {
                        if (showSystem) {
                            item(key = "system") { SystemMessageCard(settings.systemMessage) }
                        }
                        items(messages.size, key = { messages[it].id }) { i ->
                            val m = messages[i]
                            val live = streaming?.takeIf { it.messageId == m.id }
                            val isLast = m.id == messages.last().id
                            if (m.role == "user") {
                                UserMessage(
                                    message = m, renderMarkdown = settings.renderUserMarkdown,
                                    enabled = streaming == null,
                                    onCopy = { clipboard.setText(AnnotatedString(m.content)) },
                                    onEdit = { vm.editAndResend(m, it) }, onDelete = { vm.deleteMessage(m) },
                                )
                            } else {
                                // a tool's reply often shows the picture in the next message; then the card does not repeat it
                                val later = remember(messages, i) { messages.drop(i).filter { it.role == "assistant" }.joinToString("\n") { it.content } }
                                AssistantMessage(
                                    message = m, live = live, settings = settings, isLast = isLast,
                                    enabled = streaming == null,
                                    toolAsk = toolAsk, onToolAnswer = vm::answerToolAsk, laterText = later,
                                    onCopy = { clipboard.setText(AnnotatedString(it)) },
                                    onRegenerate = { vm.regenerate(m) }, onContinue = { vm.continueMessage(m) },
                                    onDelete = { vm.deleteMessage(m) },
                                )
                            }
                            Spacer(Modifier.height(16.dp))
                        }
                        val fu = followUps
                        if (streaming == null && fu != null && fu.first == messages.last().id) item(key = "followups") {
                            FollowUpChips(fu.second) { vm.send(it) }
                            Spacer(Modifier.height(16.dp))
                        }
                        item(key = "tail") { Spacer(Modifier.height(8.dp)) }
                    }
                    AnimatedVisibility(
                        visible = !atBottom && messages.isNotEmpty(),
                        enter = fadeIn(), exit = fadeOut(),
                        modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp),
                    ) {
                        Box(
                            Modifier.shadow(2.dp, CircleShape).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainerHigh)
                                .clickable { follow = true; scope.launch { listState.animateScrollToItem(itemCount - 1) } }
                                .size(40.dp),
                            contentAlignment = Alignment.Center,
                        ) { Icon(Icons.Outlined.ArrowDownward, contentDescription = "Scroll to bottom", Modifier.size(20.dp)) }
                    }
                }
            }
        }
    }
    if (showHelp) ToolHelpDialog(vm, onClose = { showHelp = false }, onSettings = onOpenSettings)
    if (showSignIn) SignInDialog(vm, onClose = { showSignIn = false })
}

/**
 * An empty chat: the gradient greeting low on the page, a row of
 * suggestions that fill the composer, and one quiet line on the state of
 * the connection with a way to fix it.
 */
@Composable
private fun EmptyState(
    connection: Connection, model: ModelInfo?, deckState: DeckState, userName: String?, imageTool: Boolean,
    onSuggest: (String) -> Unit, onRetry: () -> Unit, onSettings: () -> Unit, onSignIn: () -> Unit,
) {
    Column(Modifier.fillMaxSize().padding(horizontal = 20.dp, vertical = 16.dp)) {
        Spacer(Modifier.weight(1f))
        val greeting = if (userName != null) "Hello, ${userName.replaceFirstChar { it.uppercase() }}" else "Hello"
        GradientText(greeting, MaterialTheme.typography.headlineLarge)
        Text(
            when {
                connection is Connection.Error -> "The server is out of reach."
                connection is Connection.Ok && model == null -> "No model is loaded yet."
                else -> "How can I help you today?"
            },
            style = MaterialTheme.typography.headlineMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(top = 2.dp),
        )
        Spacer(Modifier.height(20.dp))
        when (connection) {
            is Connection.Connecting -> StatusLine("Connecting to the server…")
            is Connection.Error -> {
                StatusLine(connection.message, error = true)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                    FilledTonalButton(onClick = onRetry) { Text("Retry") }
                    if (connection.message.startsWith("The proxy needs a token")) TextButton(onClick = onSignIn) { Text("Sign in") }
                    TextButton(onClick = onSettings) { Text("Server settings") }
                }
            }
            is Connection.Ok -> {
                if (model == null) {
                    StatusLine("The proxy is up but no model is running. Start one from the deck's Models panel.")
                    TextButton(onClick = onRetry, modifier = Modifier.padding(top = 4.dp)) { Text("Check again") }
                } else {
                    val suggestions = buildList {
                        add("Explain a topic simply")
                        add("Write a short poem about ")
                        add("Help me plan ")
                        if (imageTool) add("/image a watercolor of ")
                        if (model.caps?.vision == true) add("Describe a photo I attach")
                        add("Summarize this: ")
                    }
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        for (s in suggestions) Suggestion(s.trimEnd(), onClick = { onSuggest(s) })
                    }
                }
            }
        }
        if (deckState is DeckState.SignedOut) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 12.dp)) {
                Text("Sign in to the deck for web search, pictures and documents.", style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
                TextButton(onClick = onSignIn) { Text("Sign in") }
            }
        }
        Spacer(Modifier.height(8.dp))
    }
}

@Composable
private fun StatusLine(text: String, error: Boolean = false) {
    Text(text, style = MaterialTheme.typography.bodyMedium,
        color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
}

@Composable
private fun Suggestion(text: String, onClick: () -> Unit) {
    Row(
        Modifier.clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainer).clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (text.startsWith("/image")) { LumenSpark(size = 16.dp); Spacer(Modifier.width(8.dp)) }
        Text(text.removePrefix("/image ").replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurface)
    }
}
