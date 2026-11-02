package com.neuraldeck.chat.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.imePadding
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.DisposableEffect
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Build
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.ChatBubbleOutline
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.Cloud
import androidx.compose.material.icons.outlined.MyLocation
import androidx.compose.material.icons.outlined.Palette
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material.icons.outlined.RecordVoiceOver
import androidx.compose.material.icons.outlined.Storage
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.data.Effort
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ThemeMode
import com.neuraldeck.chat.voice.PhoneVoice
import com.neuraldeck.chat.voice.VoiceEngine
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale

/** The pages of Settings, in the order the hub lists them. */
private enum class Page(val title: String, val icon: ImageVector, val blurb: String) {
    ME("About me", Icons.Outlined.Person, "Your name, birthday and address, if you want Lumen to know them"),
    ACCOUNT("Account", Icons.Outlined.Cloud, "The proxy, the deck and your sign-in"),
    CHAT("Chat", Icons.Outlined.ChatBubbleOutline, "Instructions, reasoning, chat titles, photos"),
    VOICE("Voice", Icons.Outlined.RecordVoiceOver, "Spoken questions and replies, the assistant gesture"),
    TOOLS("Tools", Icons.Outlined.Build, "What Lumen may do beyond answering"),
    APPEARANCE("Appearance", Icons.Outlined.Palette, "Theme, and what each reply shows"),
    ADVANCED("Advanced", Icons.Outlined.Tune, "Sampling, penalties and raw request options"),
    DATA("Data", Icons.Outlined.Storage, "Reset settings, delete chats"),
}

/** The titles of the fields on the open page that hold something unusable; Save waits while there are any. */
private val LocalFormErrors = compositionLocalOf<MutableState<Set<String>>?> { null }

/** What a page gets: the draft it edits, the editor, and a save that runs something once the store has the edits. */
private class Form(val d: Settings, val edit: ((Settings) -> Settings) -> Unit, val saveThen: (() -> Unit) -> Unit)

/**
 * Settings as a hub of pages, as the Gemini app lays its own out. Each
 * page is a form: edits collect in a draft, Save writes them, Back asks
 * what to do with unsaved changes. Only the fields the page changed are
 * written, so a sign-in or a tool switch made meanwhile is not undone.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(vm: ChatViewModel, onBack: () -> Unit) {
    val live by vm.settings.collectAsStateWithLifecycle()
    val connection by vm.connection.collectAsStateWithLifecycle()
    val deckState by vm.deckState.collectAsStateWithLifecycle()
    var page by rememberSaveable { mutableStateOf<Page?>(null) }
    var base by remember { mutableStateOf(live) }
    var draft by remember { mutableStateOf(live) }
    var askDiscard by remember { mutableStateOf(false) }
    val errors = remember { mutableStateOf(setOf<String>()) }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val dirty = draft != base
    val canSave = dirty && errors.value.isEmpty()

    fun open(p: Page) { base = live; draft = live; errors.value = emptySet(); page = p }
    fun saveThen(then: () -> Unit) {
        val b = base; val d = draft
        base = d
        vm.saveSettings(b, d) { then() }
    }
    fun save() { if (canSave) { saveThen { }; scope.launch { snackbar.showSnackbar("Saved") } } }
    fun leave() { if (dirty) askDiscard = true else page = null }
    BackHandler(enabled = page != null) { leave() }

    Scaffold(
        modifier = Modifier.imePadding(),
        containerColor = MaterialTheme.colorScheme.background,
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text(page?.title ?: "Settings") },
                navigationIcon = { IconButton(onClick = { if (page != null) leave() else onBack() }) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") } },
                actions = { if (page != null && page != Page.DATA) TextButton(onClick = ::save, enabled = canSave) { Text("Save") } },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
    ) { padding ->
        when (val p = page) {
            null -> LazyColumn(Modifier.fillMaxSize().padding(padding), contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
                item {
                    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(MaterialTheme.colorScheme.surfaceContainerLow)) {
                        for (pg in Page.entries) {
                            val status = when (pg) {
                                Page.ME -> live.meName.trim().ifBlank { null }?.let { "Hi, $it" }
                                Page.ACCOUNT -> when (connection) {
                                    is Connection.Ok -> "Connected · " + when (val d = deckState) {
                                        is DeckState.SignedIn -> if (d.user.auth) "deck: ${d.user.name}" else "deck connected"
                                        is DeckState.Connecting -> "deck connecting…"
                                        is DeckState.SignedOut -> "not signed in to the deck"
                                    }
                                    is Connection.Connecting -> "Connecting…"
                                    is Connection.Error -> "Not connected"
                                }
                                Page.APPEARANCE -> live.theme.label + " theme"
                                Page.VOICE -> if (!live.voiceReplies) "Replies are not read aloud" else when (live.voiceEngine) {
                                    VoiceEngine.PHONE -> "Phone voice"; VoiceEngine.SERVER -> "Server voice"; VoiceEngine.AUTO -> "Server voice when it is there"
                                }
                                Page.TOOLS -> if (live.toolsEnabled) null else "Tools are off"
                                else -> null
                            }
                            HubRow(pg.icon, pg.title, status ?: pg.blurb) { open(pg) }
                        }
                    }
                    Spacer(Modifier.height(24.dp))
                    Text("Lumen · a native client for the NeuralDeck proxy and deck", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.outline, modifier = Modifier.padding(horizontal = 8.dp))
                }
            }
            else -> CompositionLocalProvider(LocalFormErrors provides errors) { Column(Modifier.fillMaxSize().padding(padding).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp)) {
                val form = Form(
                    // MCP servers connect and disconnect as they are added, so their list is the store's copy
                    if (p == Page.TOOLS) draft.copy(mcpServers = live.mcpServers) else draft,
                    edit = { f -> draft = f(draft) },
                    saveThen = ::saveThen,
                )
                when (p) {
                    Page.ME -> AboutMePage(vm, form)
                    Page.ACCOUNT -> AccountPage(vm, form)
                    Page.CHAT -> ChatPage(form)
                    Page.VOICE -> VoicePage(vm, form)
                    Page.TOOLS -> Group { ToolsSettings(vm, form.d, form.edit) }
                    Page.APPEARANCE -> AppearancePage(form)
                    Page.ADVANCED -> AdvancedPage(vm, form)
                    Page.DATA -> DataPage(vm, live)
                }
                if (p != Page.DATA) {
                    Spacer(Modifier.height(24.dp))
                    Button(onClick = ::save, enabled = canSave, modifier = Modifier.fillMaxWidth()) {
                        Text(when { errors.value.isNotEmpty() -> "Fix " + errors.value.joinToString(", ") + " to save"; dirty -> "Save"; else -> "Saved" })
                    }
                }
                Spacer(Modifier.height(40.dp))
            } }
        }
    }
    if (askDiscard) AlertDialog(
        onDismissRequest = { askDiscard = false },
        title = { Text("Unsaved changes") },
        text = { Text("Save what you changed on this page, or leave it as it was?") },
        confirmButton = { Button(onClick = { askDiscard = false; save(); page = null }) { Text("Save") } },
        dismissButton = {
            Row {
                TextButton(onClick = { askDiscard = false }) { Text("Keep editing") }
                TextButton(onClick = { askDiscard = false; draft = base; page = null }) { Text("Discard") }
            }
        },
    )
}

/** One line of the hub: an icon in a circle, the page's name, its state or blurb, a chevron. */
@Composable
private fun HubRow(icon: ImageVector, title: String, subtitle: String, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(40.dp).clip(CircleShape).background(MaterialTheme.colorScheme.surfaceContainerHighest), contentAlignment = Alignment.Center) {
            Icon(icon, null, Modifier.size(22.dp), tint = MaterialTheme.colorScheme.primary)
        }
        Spacer(Modifier.width(16.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2)
        }
        Icon(Icons.Outlined.ChevronRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

// ── pages ─────────────────────────────────────────────────────────────────

@Composable
private fun AboutMePage(vm: ChatViewModel, f: Form) {
    val d = f.d
    val scope = rememberCoroutineScope()
    Text(
        "Everything here is optional. What you fill in is added to Lumen's instructions, so it can call you by name, plan around your birthday or give directions from home. It is kept on this phone and goes only to your own server, with each request.",
        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 8.dp, start = 6.dp, end = 6.dp),
    )
    Group("Who you are") {
        TextRow("Preferred name", d.meName, help = "How Lumen addresses you; also the greeting on a new chat.", capitalize = true) { v -> f.edit { it.copy(meName = v) } }
        val presets = listOf("", "she/her", "he/him", "they/them")
        var custom by remember { mutableStateOf(d.mePronouns.isNotBlank() && d.mePronouns !in presets) }
        EnumRow("Pronouns", presets + "…", if (custom) "…" else d.mePronouns, { when (it) { "" -> "Not set"; "…" -> "Other"; else -> it } }) { v ->
            if (v == "…") { custom = true; f.edit { it.copy(mePronouns = "") } } else { custom = false; f.edit { it.copy(mePronouns = v) } }
        }
        if (custom) TextRow("Your pronouns", d.mePronouns, placeholder = "ze/zir") { v -> f.edit { it.copy(mePronouns = v) } }
        DateRow("Birthday", d.meBirthday, help = "Lumen also works out your age from it.") { v -> f.edit { it.copy(meBirthday = v) } }
        TextRow("Occupation", d.meOccupation, placeholder = "network engineer") { v -> f.edit { it.copy(meOccupation = v) } }
    }
    Group("Where you live") {
        TextRow("Home address", d.meAddress, multiline = true, help = "For directions, weather, deliveries and anything local.") { v -> f.edit { it.copy(meAddress = v) } }
        var locating by remember { mutableStateOf(false) }
        ButtonRow("Use my location", if (locating) "Finding the address…" else "Fill in the address from where the phone is now.", label = "Locate",
            icon = Icons.Outlined.MyLocation, enabled = !locating) {
            scope.launch {
                locating = true
                vm.currentAddress()?.let { a -> f.edit { it.copy(meAddress = a) } }
                locating = false
            }
        }
    }
    Group("Anything else") {
        TextRow("More about you", d.meNotes, multiline = true, placeholder = "Household, pets, diet, how you like answers written…", capitalize = true) { v -> f.edit { it.copy(meNotes = v) } }
    }
}

@Composable
private fun AccountPage(vm: ChatViewModel, f: Form) {
    val d = f.d
    val connection by vm.connection.collectAsStateWithLifecycle()
    Group("Proxy", help = "The NeuralDeck proxy, or any llama-server, that serves the models. The token comes from the deck's Settings → Proxy Auth Tokens; Sign in… on the chat screen can test one for you.") {
        TextRow("Server address", d.serverUrl, placeholder = Settings.DEFAULT_SERVER, keyboard = KeyboardType.Uri) { v -> f.edit { it.copy(serverUrl = v) } }
        TextRow("API key", d.apiKey, secret = true) { v -> f.edit { it.copy(apiKey = v) } }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
            val (label, color) = when (val c = connection) {
                is Connection.Connecting -> "Connecting…" to MaterialTheme.colorScheme.onSurfaceVariant
                is Connection.Ok -> "Connected, ${c.models} model${if (c.models == 1) "" else "s"}" to MaterialTheme.colorScheme.primary
                is Connection.Error -> c.message to MaterialTheme.colorScheme.error
            }
            Text(label, color = color, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
            FilledTonalButton(onClick = { f.saveThen { vm.refreshModels() } }) { Text("Save & test") }
        }
    }
    Group("Deck", help = "The dashboard: its tool pack (web search, documents, pictures, Python…), image generation, the speech server and chats kept per account.") {
        DeckSettings(vm, f)
    }
}

/** Deck address, account sign-in, and the two switches that depend on it. */
@Composable
private fun DeckSettings(vm: ChatViewModel, f: Form) {
    val d = f.d
    val state by vm.deckState.collectAsStateWithLifecycle()
    var user by remember(d.deckUser) { mutableStateOf(d.deckUser) }
    var password by remember { mutableStateOf("") }
    TextRow("Deck address", d.deckUrl, placeholder = d.deckBase,
        help = "Blank means the proxy's host on port 8770, or the proxy address itself when it has no port (one ngrok URL for both).",
        keyboard = KeyboardType.Uri) { v -> f.edit { it.copy(deckUrl = v) } }
    when (val st = state) {
        is DeckState.SignedIn -> {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                Column(Modifier.weight(1f)) {
                    Text(if (st.user.auth) "Signed in as ${st.user.name}" else "Connected; this deck has sign-in off", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodyMedium)
                    if (st.user.auth) Text(if (st.user.isAdmin) "admin" else "access: " + st.user.access.joinToString(", "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (st.user.auth) OutlinedButton(onClick = vm::deckLogout) { Text("Sign out") }
                else FilledTonalButton(onClick = { f.saveThen { vm.deckRefresh() } }) { Text("Test") }
            }
        }
        else -> {
            TextRow("User name", user) { v -> user = v }
            TextRow("Password", password, secret = true) { v -> password = v }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                val (label, color) = when (st) {
                    is DeckState.Connecting -> "Connecting…" to MaterialTheme.colorScheme.onSurfaceVariant
                    is DeckState.SignedOut -> (st.message ?: "Not signed in") to (if (st.message == null) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error)
                    else -> "" to MaterialTheme.colorScheme.onSurfaceVariant
                }
                Text(label, color = color, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                FilledTonalButton(onClick = { f.saveThen { vm.deckLogin(user, password) } }, enabled = st !is DeckState.Connecting && user.isNotBlank()) { Text("Sign in") }
            }
        }
    }
    SwitchRow("Deck tools", "Offer the deck's built-in tools to the model. Each one can be set to Off, Ask or Allow under Tools.", d.deckTools) { v -> f.edit { it.copy(deckTools = v) } }
    SwitchRow("Keep chats on the deck", "Mirror conversations with your deck account, so the web Chat tab, scheduled tasks and this phone share one history.", d.deckSyncChats) { v -> f.edit { it.copy(deckSyncChats = v) } }
    if (d.deckSyncChats && state is DeckState.SignedIn) {
        ButtonRow("Sync chats now", "Normally runs at sign-in, when the app comes to the front, and after every change.", label = "Sync") { vm.syncChats(quiet = false) }
    }
}

@Composable
private fun ChatPage(f: Form) {
    val d = f.d
    Group("Instructions") {
        TextRow("System message", d.systemMessage, multiline = true, help = "How the model should behave. Blank gives a short default that explains the tools.", capitalize = true) { v -> f.edit { it.copy(systemMessage = v) } }
        SwitchRow("Suggest follow-ups", "After each reply, offer three next questions to tap. One small extra request.", d.followUps) { v -> f.edit { it.copy(followUps = v) } }
        SwitchRow("Tell the model today's date", "The date only: a clock would change every minute and make the server re-read the whole conversation each message.", d.injectDateTime) { v -> f.edit { it.copy(injectDateTime = v) } }
        EnumRow("Reasoning effort", Effort.entries, d.reasoningEffort, { it.label },
            help = "Default leaves thinking to the model's template; Off disables it; Low, Medium and High set a thinking budget.") { v -> f.edit { it.copy(reasoningEffort = v) } }
    }
    Group("Chat titles") {
        SwitchRow("Use the first line", "Name a new chat after the first line of your first message.", d.titleUseFirstLine) { v -> f.edit { it.copy(titleUseFirstLine = v) } }
        SwitchRow("Ask the model", "After the first exchange, ask for a short title. One extra request.", d.titleUseLlm) { v -> f.edit { it.copy(titleUseLlm = v) } }
        if (d.titleUseLlm) TextRow("Title prompt", d.titlePrompt, multiline = true, help = "{{USER}} and {{ASSISTANT}} are filled in.") { v -> f.edit { it.copy(titlePrompt = v) } }
    }
    Group("Photos") {
        val sizes = listOf(0.0, 0.5, 1.0, 2.0, 4.0, 8.0)
        EnumRow("Largest size sent", sizes, sizes.minByOrNull { kotlin.math.abs(it - d.maxImageMPixels) } ?: 2.0,
            { if (it == 0.0) "As taken" else "${fmt(it)} megapixel${if (it == 1.0) "" else "s"}" },
            help = "Photos larger than this are downscaled before sending.") { v -> f.edit { it.copy(maxImageMPixels = v) } }
    }
}

@Composable
private fun VoicePage(vm: ChatViewModel, f: Form) {
    val d = f.d
    Group("Speaking", help = "The microphone in the composer uses the phone's speech recogniser.") {
        SwitchRow("Read replies aloud", "When you spoke the question, the answer is spoken back.", d.voiceReplies) { v -> f.edit { it.copy(voiceReplies = v) } }
        SwitchRow("Hands-free turns", "After a spoken reply, listen again for the next question. Say nothing to end the conversation.", d.voiceHandsFree, enabled = d.voiceReplies) { v -> f.edit { it.copy(voiceHandsFree = v) } }
        SwitchRow("Live: interrupt by talking", "In Live, start speaking to cut a reply short. Tapping the screen always works.", d.liveInterrupt) { v -> f.edit { it.copy(liveInterrupt = v) } }
    }
    Group("The voice") {
        SegmentedRow("Read by", VoiceEngine.entries, d.voiceEngine, { it.label },
            help = "Server is the deck's speech model, rendered a sentence at a time while the last one plays. Phone is Android's engine. Auto takes the server when it is there and the phone otherwise.") { v -> f.edit { it.copy(voiceEngine = v) } }
        val serverVoices by vm.serverVoices.collectAsStateWithLifecycle()
        val serverVoicesError by vm.serverVoicesError.collectAsStateWithLifecycle()
        if (d.voiceEngine != VoiceEngine.PHONE) {
            LaunchedEffect(Unit) { if (serverVoices == null) vm.refreshServerVoices() }
            val names = serverVoices.orEmpty()
            EnumRow("Server voice", listOf("") + names, if (d.serverVoice in names) d.serverVoice else "", { it.ifBlank { "Server default" } },
                help = when {
                    serverVoicesError != null -> "No speech backend answers behind the proxy: $serverVoicesError"
                    serverVoices != null && names.isEmpty() -> "The server lists no voices; its default is used."
                    serverVoices == null -> "Asking the server…"
                    else -> null
                }) { v -> f.edit { it.copy(serverVoice = v) } }
            val tts by vm.ttsService.collectAsStateWithLifecycle()
            val ttsBusy by vm.ttsServiceBusy.collectAsStateWithLifecycle()
            val deckSt by vm.deckState.collectAsStateWithLifecycle()
            LaunchedEffect(deckSt) { vm.refreshTtsService() }
            val t = tts
            ButtonRow(
                "Speech server on the deck",
                when {
                    deckSt !is DeckState.SignedIn -> "Sign in to the deck to start or stop it."
                    t == null -> "The deck offers none: it needs Docker for Kokoro, or a tts_cmd."
                    ttsBusy && t.up -> "Stopping…"
                    ttsBusy -> "Starting… the first start downloads the Kokoro image, which takes a few minutes."
                    t.up -> "${t.label} is running on port ${t.port}."
                    else -> "${t.label} is stopped."
                },
                label = if (t?.up == true) "Stop" else "Start",
                enabled = t != null && deckSt is DeckState.SignedIn && !ttsBusy && (t.up || t.canStart),
                onClick = vm::toggleTtsService,
            )
        }
        if (d.voiceEngine != VoiceEngine.SERVER) {
            var phoneVoices by remember { mutableStateOf<List<PhoneVoice>>(emptyList()) }
            LaunchedEffect(Unit) { phoneVoices = vm.phoneVoices() }
            val best = PhoneVoice("", "Best installed")
            EnumRow("Phone voice", listOf(best) + phoneVoices, phoneVoices.firstOrNull { it.name == d.phoneVoice } ?: best, { it.label },
                help = "Voices marked online need the engine's own account or a download; the ones on the phone always work.") { v -> f.edit { it.copy(phoneVoice = v.name) } }
        }
        SliderRow("Speed", d.voiceSpeed.toFloat(), 0.5f..2f, steps = 14, format = { "%.1f×".format(it) }) { v -> f.edit { it.copy(voiceSpeed = (Math.round(v * 10) / 10.0)) } }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
            FilledTonalButton(onClick = { f.saveThen { vm.previewVoice() } }) { Text("Hear it") }
            Spacer(Modifier.width(8.dp))
            TextButton(onClick = vm::refreshServerVoices) { Text("Refresh voices") }
        }
    }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    Group("Assistant", help = "Pick Lumen as the digital assistant and the assistant gesture (a swipe from a bottom corner) opens Lumen as a sheet over the app you are in, listening, with “Add this screen” to ask about what is showing. Turn on “Use text from screen” and “Use screenshot” in that same Android page for it. A quick-settings tile and a home-screen widget open the same sheet.") {
        SwitchRow("Include the screen", "When the gesture opens Lumen, the screen's text goes with your first question, and a screenshot too for a model that can see pictures. They show above the composer, so you can remove them before sending.", d.assistScreen) { v -> f.edit { it.copy(assistScreen = v) } }
        SwitchRow("Use on the lock screen", "The gesture, the tile and the widget work without unlocking. Those chats run with tools off, and opening the full app asks to unlock.", d.lockScreenAssist) { v -> f.edit { it.copy(lockScreenAssist = v) } }
        ButtonRow("Make Lumen the assistant app", "Opens the phone's digital assistant setting.", label = "Open") {
            val open = listOf(android.provider.Settings.ACTION_VOICE_INPUT_SETTINGS, android.provider.Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS, android.provider.Settings.ACTION_SETTINGS)
            for (a in open) if (runCatching { ctx.startActivity(android.content.Intent(a).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess) break
        }
    }
}

@Composable
private fun AppearancePage(f: Form) {
    val d = f.d
    Group("Theme") {
        SegmentedRow("Theme", ThemeMode.entries, d.theme, { it.label }, help = "System follows your phone.") { v -> f.edit { it.copy(theme = v) } }
    }
    Group("Replies") {
        SwitchRow("Generation statistics", "Tokens per second, token count and duration under each reply.", d.showMessageStats) { v -> f.edit { it.copy(showMessageStats = v) } }
        SwitchRow("Thought in progress", "Expand the thinking block while the model reasons.", d.showThoughtInProgress) { v -> f.edit { it.copy(showThoughtInProgress = v) } }
        SwitchRow("Thinking as Markdown", null, d.renderThinkingMarkdown) { v -> f.edit { it.copy(renderThinkingMarkdown = v) } }
        SwitchRow("Your messages as Markdown", null, d.renderUserMarkdown) { v -> f.edit { it.copy(renderUserMarkdown = v) } }
        SwitchRow("System message at the top", "Shown above the first message of each conversation.", d.showSystemMessage) { v -> f.edit { it.copy(showSystemMessage = v) } }
        SwitchRow("Continue button", "Ask the model to keep writing the last reply.", d.enableContinue) { v -> f.edit { it.copy(enableContinue = v) } }
    }
    Group("Model picker") {
        SwitchRow("Quantization", "Q4_K_M and friends next to model names.", d.showModelQuant) { v -> f.edit { it.copy(showModelQuant = v) } }
        SwitchRow("Capability icons", "Vision, reasoning and tool icons next to model names.", d.showModelTags) { v -> f.edit { it.copy(showModelTags = v) } }
    }
}

@Composable
private fun AdvancedPage(vm: ChatViewModel, f: Form) {
    val d = f.d
    val selected by vm.selectedModel.collectAsStateWithLifecycle()
    val defaults = selected?.caps?.defaults ?: emptyMap()
    Group("Sampling", help = "Blank fields use the server's defaults, shown as placeholders.") {
        NumRow("Temperature", d.temperature, defaults["temperature"]) { v -> f.edit { it.copy(temperature = v) } }
        NumRow("Dynamic temperature range", d.dynatempRange, defaults["dynatemp_range"]) { v -> f.edit { it.copy(dynatempRange = v) } }
        NumRow("Dynamic temperature exponent", d.dynatempExponent, defaults["dynatemp_exponent"]) { v -> f.edit { it.copy(dynatempExponent = v) } }
        IntRow("Top K", d.topK, defaults["top_k"]) { v -> f.edit { it.copy(topK = v) } }
        NumRow("Top P", d.topP, defaults["top_p"]) { v -> f.edit { it.copy(topP = v) } }
        NumRow("Min P", d.minP, defaults["min_p"]) { v -> f.edit { it.copy(minP = v) } }
        NumRow("XTC probability", d.xtcProbability, defaults["xtc_probability"]) { v -> f.edit { it.copy(xtcProbability = v) } }
        NumRow("XTC threshold", d.xtcThreshold, defaults["xtc_threshold"]) { v -> f.edit { it.copy(xtcThreshold = v) } }
        NumRow("Typical P", d.typP, defaults["typical_p"]) { v -> f.edit { it.copy(typP = v) } }
        IntRow("Max tokens", d.maxTokens, defaults["n_predict"] ?: "-1", help = "-1 or 0 for no limit.") { v -> f.edit { it.copy(maxTokens = v) } }
        TextRow("Samplers", d.samplers, placeholder = "top_k;typ_p;top_p;min_p;temperature", help = "Sampler order, separated by semicolons.", mono = true) { v -> f.edit { it.copy(samplers = v) } }
        SwitchRow("Backend sampling", "Run supported samplers on the accelerator.", d.backendSampling) { v -> f.edit { it.copy(backendSampling = v) } }
    }
    Group("Penalties") {
        IntRow("Repeat last N", d.repeatLastN, defaults["repeat_last_n"]) { v -> f.edit { it.copy(repeatLastN = v) } }
        NumRow("Repeat penalty", d.repeatPenalty, defaults["repeat_penalty"]) { v -> f.edit { it.copy(repeatPenalty = v) } }
        NumRow("Presence penalty", d.presencePenalty, defaults["presence_penalty"]) { v -> f.edit { it.copy(presencePenalty = v) } }
        NumRow("Frequency penalty", d.frequencyPenalty, defaults["frequency_penalty"]) { v -> f.edit { it.copy(frequencyPenalty = v) } }
        NumRow("DRY multiplier", d.dryMultiplier, defaults["dry_multiplier"]) { v -> f.edit { it.copy(dryMultiplier = v) } }
        NumRow("DRY base", d.dryBase, defaults["dry_base"]) { v -> f.edit { it.copy(dryBase = v) } }
        IntRow("DRY allowed length", d.dryAllowedLength, defaults["dry_allowed_length"]) { v -> f.edit { it.copy(dryAllowedLength = v) } }
        IntRow("DRY penalty last N", d.dryPenaltyLastN, defaults["dry_penalty_last_n"]) { v -> f.edit { it.copy(dryPenaltyLastN = v) } }
    }
    Group("Requests") {
        SwitchRow("Disable reasoning parsing", "Send reasoning_format=none so thinking arrives inline.", d.disableReasoningParsing) { v -> f.edit { it.copy(disableReasoningParsing = v) } }
        SwitchRow("Exclude reasoning from context", "Strip earlier thinking before sending; otherwise it goes back as reasoning_content.", d.excludeReasoningFromContext) { v -> f.edit { it.copy(excludeReasoningFromContext = v) } }
        TextRow("Custom JSON", d.customJson, placeholder = "{\"n_probs\": 0}", help = "Merged into every request body.", multiline = true, mono = true,
            validate = { t -> if (t.isBlank()) null else runCatching { kotlinx.serialization.json.Json.parseToJsonElement(t) as? kotlinx.serialization.json.JsonObject ?: error("") }.fold({ null }, { "Not a JSON object" }) }) { v -> f.edit { it.copy(customJson = v) } }
    }
    selected?.caps?.build?.takeIf { it.isNotBlank() }?.let {
        Text("Server build: $it", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.outline, modifier = Modifier.padding(top = 16.dp, start = 6.dp))
    }
}

@Composable
private fun DataPage(vm: ChatViewModel, s: Settings) {
    var confirmReset by remember { mutableStateOf(false) }
    var confirmWipe by remember { mutableStateOf(false) }
    Group("Settings") {
        ButtonRow("Reset settings", "Everything returns to its default except the server, your sign-in and About me.", label = "Reset") { confirmReset = true }
    }
    Group("Chats") {
        ButtonRow("Delete all chats", (if (s.deckSyncChats && vm.deckSignedIn) "On this phone and in your deck account." else "On this phone.") + " Locked chats stay.", label = "Delete", danger = true) { confirmWipe = true }
    }
    if (confirmReset) AlertDialog(onDismissRequest = { confirmReset = false }, title = { Text("Reset settings?") },
        text = { Text("Everything except the server address, API key, deck sign-in and About me returns to its default.") },
        confirmButton = { TextButton(onClick = { vm.resetSettings(); confirmReset = false }) { Text("Reset") } },
        dismissButton = { TextButton(onClick = { confirmReset = false }) { Text("Cancel") } })
    if (confirmWipe) AlertDialog(onDismissRequest = { confirmWipe = false }, title = { Text("Delete all chats?") },
        text = { Text(if (s.deckSyncChats && vm.deckSignedIn) "Every conversation on this device and in your deck account is removed. This cannot be undone." else "Every conversation on this device is removed. This cannot be undone.") },
        confirmButton = { Button(onClick = { vm.deleteAllConversations(); confirmWipe = false }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { confirmWipe = false }) { Text("Cancel") } })
}

// ── building blocks ───────────────────────────────────────────────────────

/** A rounded card of rows, with an optional title above and a note below. */
@Composable
internal fun Group(title: String? = null, help: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.padding(top = 16.dp)) {
        if (title != null) Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(start = 6.dp, bottom = 8.dp))
        Column(
            Modifier.fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(MaterialTheme.colorScheme.surfaceContainerLow)
                .padding(horizontal = 16.dp, vertical = 8.dp),
            content = content,
        )
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(start = 6.dp, top = 8.dp))
    }
}

/** A title with a line under it, for the rows that put a control beside or below it. */
@Composable
private fun RowTitle(title: String, help: String?, modifier: Modifier = Modifier) {
    Column(modifier) {
        Text(title, style = MaterialTheme.typography.bodyLarge)
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** A row with a title, a line under it and a button at the right. */
@Composable
internal fun ButtonRow(title: String, help: String?, label: String, danger: Boolean = false, enabled: Boolean = true, icon: ImageVector? = null, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        RowTitle(title, help, Modifier.weight(1f))
        Spacer(Modifier.width(12.dp))
        val content: @Composable () -> Unit = {
            if (icon != null) { Icon(icon, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)) }
            Text(label)
        }
        if (danger) OutlinedButton(onClick = onClick, enabled = enabled, colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) { content() }
        else FilledTonalButton(onClick = onClick, enabled = enabled) { content() }
    }
}

@Composable
internal fun SwitchRow(title: String, help: String?, checked: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        RowTitle(title, help, Modifier.weight(1f))
        Spacer(Modifier.width(12.dp))
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

/** A few choices at a glance: a full-width segmented control under the title. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun <T> SegmentedRow(title: String, options: List<T>, value: T, label: (T) -> String, help: String? = null, onChange: (T) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
        Text(title, style = MaterialTheme.typography.bodyLarge)
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(top = 8.dp)) {
            options.forEachIndexed { i, o ->
                SegmentedButton(selected = value == o, onClick = { onChange(o) }, shape = SegmentedButtonDefaults.itemShape(i, options.size), icon = {},
                    label = { Text(label(o), style = MaterialTheme.typography.labelMedium, maxLines = 1) })
            }
        }
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 6.dp))
    }
}

/** A value on a range: the number at the right, a slider under the title. */
@Composable
internal fun SliderRow(title: String, value: Float, range: ClosedFloatingPointRange<Float>, steps: Int, help: String? = null, format: (Float) -> String, onChange: (Float) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
            Text(format(value), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.primary)
        }
        Slider(value = value.coerceIn(range), onValueChange = onChange, valueRange = range, steps = steps)
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** A date kept as ISO (YYYY-MM-DD), shown in words, picked from a calendar. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun DateRow(title: String, iso: String, help: String? = null, onChange: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val date = runCatching { LocalDate.parse(iso) }.getOrNull()
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        RowTitle(title, date?.format(DateTimeFormatter.ofPattern("d MMMM yyyy", Locale.getDefault())) ?: help, Modifier.weight(1f))
        Spacer(Modifier.width(12.dp))
        if (date != null) IconButton(onClick = { onChange("") }) { Icon(Icons.Outlined.Close, "Clear") }
        FilledTonalButton(onClick = { open = true }) {
            Icon(Icons.Outlined.CalendarMonth, null, Modifier.size(18.dp)); Spacer(Modifier.width(6.dp)); Text(if (date == null) "Pick" else "Change")
        }
    }
    if (open) {
        val state = rememberDatePickerState(
            initialSelectedDateMillis = date?.atStartOfDay(ZoneOffset.UTC)?.toInstant()?.toEpochMilli(),
            yearRange = 1900..LocalDate.now().year,
        )
        DatePickerDialog(
            onDismissRequest = { open = false },
            confirmButton = {
                TextButton(onClick = {
                    state.selectedDateMillis?.let { ms -> onChange(LocalDate.ofEpochDay(ms / 86_400_000L).toString()) }
                    open = false
                }) { Text("OK") }
            },
            dismissButton = { TextButton(onClick = { open = false }) { Text("Cancel") } },
        ) { DatePicker(state = state, showModeToggle = true) }
    }
}

/** Tells the page's Save button whether this field holds something it cannot keep. */
@Composable
private fun ReportError(title: String, bad: Boolean) {
    val errors = LocalFormErrors.current ?: return
    LaunchedEffect(bad) { errors.value = if (bad) errors.value + title else errors.value - title }
    DisposableEffect(title) { onDispose { errors.value = errors.value - title } }
}

/** A text field that commits on every change but keeps its own cursor state; `validate` returns a complaint or null. */
@Composable
internal fun TextRow(
    title: String, value: String, placeholder: String? = null, help: String? = null, multiline: Boolean = false,
    secret: Boolean = false, mono: Boolean = false, capitalize: Boolean = false, keyboard: KeyboardType = KeyboardType.Text,
    validate: ((String) -> String?)? = null, onChange: (String) -> Unit,
) {
    var local by remember { mutableStateOf(value) }
    var focused by remember { mutableStateOf(false) }
    // the stored value arrives back a beat after each keystroke; while the field has focus, what was typed wins
    LaunchedEffect(value, focused) { if (!focused && value != local) local = value }
    val complaint = validate?.invoke(local)
    ReportError(title, complaint != null)
    OutlinedTextField(
        value = local, onValueChange = { local = it; onChange(it) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } },
        supportingText = (complaint ?: help)?.let { { Text(it) } }, isError = complaint != null,
        singleLine = !multiline, minLines = if (multiline) 2 else 1, maxLines = if (multiline) 8 else 1,
        visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(
            keyboardType = if (secret) KeyboardType.Password else keyboard,
            capitalization = if (capitalize) androidx.compose.ui.text.input.KeyboardCapitalization.Sentences else androidx.compose.ui.text.input.KeyboardCapitalization.None,
            autoCorrectEnabled = !secret && !mono && keyboard == KeyboardType.Text,
        ),
        textStyle = if (mono) MaterialTheme.typography.bodyMedium.copy(fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace) else MaterialTheme.typography.bodyLarge,
        shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp).onFocusChanged { focused = it.isFocused },
    )
}

@Composable
internal fun NumRow(title: String, value: Double?, placeholder: String? = null, help: String? = null, onChange: (Double?) -> Unit) {
    var local by remember { mutableStateOf(value?.let(::fmt) ?: "") }
    LaunchedEffect(value) { if (value == null && local.toDoubleOrNull() != null) local = "" else if (value != null && local.toDoubleOrNull() != value) local = fmt(value) }
    val bad = local.isNotBlank() && local.toDoubleOrNull() == null
    ReportError(title, bad)
    OutlinedTextField(
        value = local, onValueChange = { t -> local = t; if (t.isBlank()) onChange(null) else t.toDoubleOrNull()?.let(onChange) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } }, supportingText = (if (bad) "Not a number" else help)?.let { { Text(it) } },
        singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
        isError = bad, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}

@Composable
internal fun IntRow(title: String, value: Int?, placeholder: String? = null, help: String? = null, onChange: (Int?) -> Unit) {
    var local by remember { mutableStateOf(value?.toString() ?: "") }
    LaunchedEffect(value) { if (value == null && local.toIntOrNull() != null) local = "" else if (value != null && local.toIntOrNull() != value) local = value.toString() }
    val bad = local.isNotBlank() && local.toIntOrNull() == null
    ReportError(title, bad)
    OutlinedTextField(
        value = local, onValueChange = { t -> local = t; if (t.isBlank()) onChange(null) else t.toIntOrNull()?.let(onChange) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } }, supportingText = (if (bad) "Not a whole number" else help)?.let { { Text(it) } },
        singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        isError = bad, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}

/** A longer list of choices: a button that opens a menu. */
@Composable
internal fun <T> EnumRow(title: String, options: List<T>, value: T, label: (T) -> String, help: String? = null, onChange: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        RowTitle(title, help, Modifier.weight(1f))
        Spacer(Modifier.width(12.dp))
        Box {
            FilledTonalButton(onClick = { open = true }) { Text(label(value), maxLines = 1) }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }, shape = MaterialTheme.shapes.medium,
                containerColor = MaterialTheme.colorScheme.surfaceContainer) {
                for (o in options) DropdownMenuItem(text = { Text(label(o)) }, onClick = { open = false; onChange(o) })
            }
        }
    }
}

private fun fmt(d: Double): String = if (d == d.toLong().toDouble()) d.toLong().toString() else d.toString()
