package com.neuraldeck.chat.ui

import androidx.compose.foundation.layout.Column
import com.neuraldeck.chat.voice.PhoneVoice
import com.neuraldeck.chat.voice.VoiceEngine
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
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
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.data.Effort
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ThemeMode

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(vm: ChatViewModel, onBack: () -> Unit) {
    val s by vm.settings.collectAsStateWithLifecycle()
    val selected by vm.selectedModel.collectAsStateWithLifecycle()
    val connection by vm.connection.collectAsStateWithLifecycle()
    val defaults = selected?.caps?.defaults ?: emptyMap()
    val up = vm::updateSettings
    var confirmReset by remember { mutableStateOf(false) }
    var confirmWipe by remember { mutableStateOf(false) }

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(title = { Text("Settings") }, navigationIcon = {
                IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "Back") }
            }, colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background))
        },
    ) { padding ->
        LazyColumn(Modifier.fillMaxSize().padding(padding), contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
            item { Section("Server") }
            item {
                TextRow("Server address", s.serverUrl, placeholder = Settings.DEFAULT_SERVER,
                    help = "The NeuralDeck proxy (or any llama-server) that serves /v1/chat/completions.",
                    keyboard = KeyboardType.Uri) { v -> up { it.copy(serverUrl = v) } }
                TextRow("API key", s.apiKey, help = "A proxy auth token (deck Settings → Proxy Auth Tokens). Required once any token exists.", secret = true) { v -> up { it.copy(apiKey = v) } }
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                    val (label, color) = when (val c = connection) {
                        is Connection.Connecting -> "Connecting…" to MaterialTheme.colorScheme.onSurfaceVariant
                        is Connection.Ok -> "Connected, ${c.models} model(s)" to MaterialTheme.colorScheme.primary
                        is Connection.Error -> c.message to MaterialTheme.colorScheme.error
                    }
                    Text(label, color = color, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                    FilledTonalButton(onClick = vm::refreshModels) { Text("Test") }
                }
            }

            item { Section("NeuralDeck deck", "The dashboard: its tool pack (web search, documents, pictures, Python…), image generation and chats kept per account.") }
            item { DeckSettings(vm, s, up) }

            item { Section("General") }
            item {
                TextRow("System message", s.systemMessage, help = "The starting message that defines how the model should behave.", multiline = true) { v -> up { it.copy(systemMessage = v) } }
                Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Theme", style = MaterialTheme.typography.bodyLarge)
                        Text("System follows your device.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Spacer(Modifier.width(12.dp))
                    SingleChoiceSegmentedButtonRow {
                        ThemeMode.entries.forEachIndexed { i, m ->
                            SegmentedButton(selected = s.theme == m, onClick = { up { it.copy(theme = m) } },
                                shape = SegmentedButtonDefaults.itemShape(i, ThemeMode.entries.size), icon = {},
                                label = { Text(m.label, style = MaterialTheme.typography.labelMedium, maxLines = 1) })
                        }
                    }
                }
                EnumRow("Reasoning effort", Effort.entries, s.reasoningEffort, { it.label },
                    help = "Default leaves thinking to the model's template; Off disables it; Low/Medium/High set a thinking budget.") { v -> up { it.copy(reasoningEffort = v) } }
                SwitchRow("Use first line for titles", "Name a new chat after the first non-empty line of your first message.", s.titleUseFirstLine) { v -> up { it.copy(titleUseFirstLine = v) } }
                SwitchRow("Generate titles with the model", "After the first exchange, ask the model for a short title (one extra request).", s.titleUseLlm) { v -> up { it.copy(titleUseLlm = v) } }
                if (s.titleUseLlm) TextRow("Title prompt", s.titlePrompt, help = "{{USER}} and {{ASSISTANT}} are filled in.", multiline = true) { v -> up { it.copy(titlePrompt = v) } }
                NumRow("Max image resolution (megapixels)", s.maxImageMPixels, placeholder = "0 = original", help = "Photos are downscaled before sending. 0 disables.") { v -> up { it.copy(maxImageMPixels = v ?: 0.0) } }
            }

            item { Section("Voice", "The microphone in the composer uses the phone's speech recogniser. Replies are read by the deck's text-to-speech through the proxy, or by the phone's own voice.") }
            item {
                SwitchRow("Read replies aloud", "When you spoke the question, the answer is spoken back.", s.voiceReplies) { v -> up { it.copy(voiceReplies = v) } }
                SwitchRow("Hands-free turns", "After a spoken reply, listen again for the next question. Say nothing to end the conversation.", s.voiceHandsFree && s.voiceReplies) { v -> up { it.copy(voiceHandsFree = v) } }
                EnumRow("Voice", VoiceEngine.entries, s.voiceEngine, { it.label },
                    help = "Server is the deck's speech model, rendered a sentence at a time while the last one plays. Phone is Android's engine, which also steps in when the server has none.") { v -> up { it.copy(voiceEngine = v) } }
                val serverVoices by vm.serverVoices.collectAsStateWithLifecycle()
                val serverVoicesError by vm.serverVoicesError.collectAsStateWithLifecycle()
                if (s.voiceEngine != VoiceEngine.PHONE) {
                    LaunchedEffect(Unit) { if (serverVoices == null) vm.refreshServerVoices() }
                    val names = serverVoices.orEmpty()
                    EnumRow("Server voice", listOf("") + names, if (s.serverVoice in names) s.serverVoice else "", { it.ifBlank { "Server default" } },
                        help = when {
                            serverVoicesError != null -> "No speech backend answers behind the proxy: $serverVoicesError"
                            serverVoices != null && names.isEmpty() -> "The server lists no voices; its default is used."
                            serverVoices == null -> "Asking the server…"
                            else -> null
                        }) { v -> up { it.copy(serverVoice = v) } }
                }
                if (s.voiceEngine != VoiceEngine.PHONE) {
                    val tts by vm.ttsService.collectAsStateWithLifecycle()
                    val ttsBusy by vm.ttsServiceBusy.collectAsStateWithLifecycle()
                    val deckSt by vm.deckState.collectAsStateWithLifecycle()
                    LaunchedEffect(deckSt) { vm.refreshTtsService() }
                    val t = tts
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("Speech server on the deck", style = MaterialTheme.typography.bodyLarge)
                            Text(
                                when {
                                    deckSt !is DeckState.SignedIn -> "Sign in to the deck to start or stop it."
                                    t == null -> "The deck offers none: it needs Docker for Kokoro, or a tts_cmd."
                                    ttsBusy && t.up -> "Stopping…"
                                    ttsBusy -> "Starting… the first start downloads the Kokoro image, which takes a few minutes."
                                    t.up -> "${t.label} is running on port ${t.port}."
                                    else -> "${t.label} is stopped."
                                },
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Spacer(Modifier.width(12.dp))
                        if (t != null && deckSt is DeckState.SignedIn) FilledTonalButton(onClick = vm::toggleTtsService, enabled = !ttsBusy && (t.up || t.canStart)) {
                            Text(if (t.up) "Stop" else "Start")
                        }
                    }
                }
                if (s.voiceEngine != VoiceEngine.SERVER) {
                    var phoneVoices by remember { mutableStateOf<List<PhoneVoice>>(emptyList()) }
                    LaunchedEffect(Unit) { phoneVoices = vm.phoneVoices() }
                    val best = PhoneVoice("", "Best installed")
                    EnumRow("Phone voice", listOf(best) + phoneVoices, phoneVoices.firstOrNull { it.name == s.phoneVoice } ?: best, { it.label },
                        help = "Google's \u201conline\u201d voices sound far more natural than the offline ones.") { v -> up { it.copy(phoneVoice = v.name) } }
                }
                NumRow("Speed", s.voiceSpeed, placeholder = "1", help = "1 is normal speed; 0.5 to 2.") { v -> up { it.copy(voiceSpeed = (v ?: 1.0).coerceIn(0.5, 2.0)) } }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(onClick = vm::previewVoice) { Text("Hear it") }
                    Spacer(Modifier.width(8.dp))
                    TextButton(onClick = vm::refreshServerVoices) { Text("Refresh voices") }
                }
                val ctx = androidx.compose.ui.platform.LocalContext.current
                OutlinedButton(onClick = {
                    val open = listOf(android.provider.Settings.ACTION_VOICE_INPUT_SETTINGS, android.provider.Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS, android.provider.Settings.ACTION_SETTINGS)
                    for (a in open) if (runCatching { ctx.startActivity(android.content.Intent(a).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess) break
                }, modifier = Modifier.padding(vertical = 4.dp)) { Text("Make Lumen the assistant app") }
                Text("Pick Lumen as the digital assistant and the assistant gesture (a swipe from a bottom corner, or the side key when it is set to the assistant) opens it listening. \u201cHey Google, open Lumen\u201d works as well.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            item { Section("Tools", "What the assistant may do beyond answering. Ask means a card in the chat asks you first; Allow runs silently.") }
            item { ToolsSettings(vm, s, up) }

            item { Section("Display") }
            item {
                SwitchRow("Show generation statistics", "Tokens per second, token count and duration under each reply.", s.showMessageStats) { v -> up { it.copy(showMessageStats = v) } }
                SwitchRow("Show thought in progress", "Expand the thinking block while the model reasons.", s.showThoughtInProgress) { v -> up { it.copy(showThoughtInProgress = v) } }
                SwitchRow("Render thinking as Markdown", null, s.renderThinkingMarkdown) { v -> up { it.copy(renderThinkingMarkdown = v) } }
                SwitchRow("Render your messages as Markdown", null, s.renderUserMarkdown) { v -> up { it.copy(renderUserMarkdown = v) } }
                SwitchRow("Show system message", "At the top of each conversation.", s.showSystemMessage) { v -> up { it.copy(showSystemMessage = v) } }
                SwitchRow("Show model quantization", "Q4_K_M and friends next to model names.", s.showModelQuant) { v -> up { it.copy(showModelQuant = v) } }
                SwitchRow("Show model capability icons", "Vision, reasoning and tool icons next to model names.", s.showModelTags) { v -> up { it.copy(showModelTags = v) } }
                SwitchRow("Enable \"Continue\" button", "Ask the model to keep writing the last reply.", s.enableContinue) { v -> up { it.copy(enableContinue = v) } }
            }

            item { Section("Sampling", "Blank fields use the server's defaults, shown as placeholders.") }
            item {
                NumRow("Temperature", s.temperature, defaults["temperature"]) { v -> up { it.copy(temperature = v) } }
                NumRow("Dynamic temperature range", s.dynatempRange, defaults["dynatemp_range"]) { v -> up { it.copy(dynatempRange = v) } }
                NumRow("Dynamic temperature exponent", s.dynatempExponent, defaults["dynatemp_exponent"]) { v -> up { it.copy(dynatempExponent = v) } }
                IntRow("Top K", s.topK, defaults["top_k"]) { v -> up { it.copy(topK = v) } }
                NumRow("Top P", s.topP, defaults["top_p"]) { v -> up { it.copy(topP = v) } }
                NumRow("Min P", s.minP, defaults["min_p"]) { v -> up { it.copy(minP = v) } }
                NumRow("XTC probability", s.xtcProbability, defaults["xtc_probability"]) { v -> up { it.copy(xtcProbability = v) } }
                NumRow("XTC threshold", s.xtcThreshold, defaults["xtc_threshold"]) { v -> up { it.copy(xtcThreshold = v) } }
                NumRow("Typical P", s.typP, defaults["typical_p"]) { v -> up { it.copy(typP = v) } }
                IntRow("Max tokens", s.maxTokens, defaults["n_predict"] ?: "-1", help = "-1 or 0 for no limit.") { v -> up { it.copy(maxTokens = v) } }
                TextRow("Samplers", s.samplers, placeholder = "top_k;typ_p;top_p;min_p;temperature", help = "Sampler order, separated by semicolons.") { v -> up { it.copy(samplers = v) } }
                SwitchRow("Backend sampling", "Run supported samplers on the accelerator.", s.backendSampling) { v -> up { it.copy(backendSampling = v) } }
            }

            item { Section("Penalties") }
            item {
                IntRow("Repeat last N", s.repeatLastN, defaults["repeat_last_n"]) { v -> up { it.copy(repeatLastN = v) } }
                NumRow("Repeat penalty", s.repeatPenalty, defaults["repeat_penalty"]) { v -> up { it.copy(repeatPenalty = v) } }
                NumRow("Presence penalty", s.presencePenalty, defaults["presence_penalty"]) { v -> up { it.copy(presencePenalty = v) } }
                NumRow("Frequency penalty", s.frequencyPenalty, defaults["frequency_penalty"]) { v -> up { it.copy(frequencyPenalty = v) } }
                NumRow("DRY multiplier", s.dryMultiplier, defaults["dry_multiplier"]) { v -> up { it.copy(dryMultiplier = v) } }
                NumRow("DRY base", s.dryBase, defaults["dry_base"]) { v -> up { it.copy(dryBase = v) } }
                IntRow("DRY allowed length", s.dryAllowedLength, defaults["dry_allowed_length"]) { v -> up { it.copy(dryAllowedLength = v) } }
                IntRow("DRY penalty last N", s.dryPenaltyLastN, defaults["dry_penalty_last_n"]) { v -> up { it.copy(dryPenaltyLastN = v) } }
            }

            item { Section("Developer") }
            item {
                SwitchRow("Disable reasoning parsing", "Send reasoning_format=none so thinking arrives inline.", s.disableReasoningParsing) { v -> up { it.copy(disableReasoningParsing = v) } }
                SwitchRow("Exclude reasoning from context", "Strip earlier thinking before sending; otherwise it goes back as reasoning_content.", s.excludeReasoningFromContext) { v -> up { it.copy(excludeReasoningFromContext = v) } }
                TextRow("Custom JSON", s.customJson, placeholder = "{\"n_probs\": 0}", help = "Merged into every request body.", multiline = true, mono = true) { v -> up { it.copy(customJson = v) } }
            }

            item { Section("Data") }
            item {
                Row(horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(12.dp), modifier = Modifier.padding(vertical = 8.dp)) {
                    OutlinedButton(onClick = { confirmReset = true }) { Text("Reset settings") }
                    OutlinedButton(onClick = { confirmWipe = true }, colors = androidx.compose.material3.ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error)) { Text("Delete all chats") }
                }
                Spacer(Modifier.height(24.dp))
                Text("Lumen · a native client for the NeuralDeck proxy and deck", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.outline)
                selected?.caps?.build?.takeIf { it.isNotBlank() }?.let { Text("Server: $it", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.outline) }
                Spacer(Modifier.height(32.dp))
            }
        }
    }
    if (confirmReset) AlertDialog(onDismissRequest = { confirmReset = false }, title = { Text("Reset settings?") },
        text = { Text("Everything except the server address and API key returns to its default.") },
        confirmButton = { TextButton(onClick = { vm.resetSettings(); confirmReset = false }) { Text("Reset") } },
        dismissButton = { TextButton(onClick = { confirmReset = false }) { Text("Cancel") } })
    if (confirmWipe) AlertDialog(onDismissRequest = { confirmWipe = false }, title = { Text("Delete all chats?") },
        text = { Text(if (s.deckSyncChats && vm.deckSignedIn) "Every conversation on this device and in your deck account is removed. This cannot be undone." else "Every conversation on this device is removed. This cannot be undone.") },
        confirmButton = { Button(onClick = { vm.deleteAllConversations(); confirmWipe = false }) { Text("Delete") } },
        dismissButton = { TextButton(onClick = { confirmWipe = false }) { Text("Cancel") } })
}

/** Deck address, account sign-in, and the two switches that depend on it. */
@Composable
private fun DeckSettings(vm: ChatViewModel, s: Settings, up: ((Settings) -> Settings) -> Unit) {
    val state by vm.deckState.collectAsStateWithLifecycle()
    var user by remember(s.deckUser) { mutableStateOf(s.deckUser) }
    var password by remember { mutableStateOf("") }
    TextRow("Deck address", s.deckUrl, placeholder = s.deckBase,
        help = "The dashboard's URL. Blank means the proxy's host on port 8770, or the proxy address itself when it has no port (one ngrok URL for both).",
        keyboard = KeyboardType.Uri) { v -> up { it.copy(deckUrl = v) } }
    when (val st = state) {
        is DeckState.SignedIn -> {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                Column(Modifier.weight(1f)) {
                    Text(if (st.user.auth) "Signed in as ${st.user.name}" else "Connected; this deck has sign-in off", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.bodyMedium)
                    if (st.user.auth) Text(if (st.user.isAdmin) "admin" else "access: " + st.user.access.joinToString(", "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (st.user.auth) OutlinedButton(onClick = vm::deckLogout) { Text("Sign out") }
                else FilledTonalButton(onClick = vm::deckRefresh) { Text("Test") }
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
                FilledTonalButton(onClick = { vm.deckLogin(user, password) }, enabled = st !is DeckState.Connecting) { Text("Sign in") }
            }
        }
    }
    SwitchRow("Deck tools", "Offer the deck's built-in tools to the model. Each one can be set to Off, Ask or Allow under Tools.", s.deckTools) { v -> up { it.copy(deckTools = v) } }
    SwitchRow("Keep chats on the deck", "Mirror conversations with your deck account, so the web Chat tab, scheduled tasks and this phone share one history.", s.deckSyncChats) { v -> up { it.copy(deckSyncChats = v) } }
    if (s.deckSyncChats && state is DeckState.SignedIn) {
        OutlinedButton(onClick = { vm.syncChats(quiet = false) }, modifier = Modifier.padding(vertical = 4.dp)) { Text("Sync chats now") }
    }
}

@Composable
internal fun Section(title: String, help: String? = null) {
    Column(Modifier.padding(top = 28.dp, bottom = 6.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
        if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 2.dp))
    }
}

@Composable
internal fun SwitchRow(title: String, help: String?, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(12.dp))
        Switch(checked = checked, onCheckedChange = onChange)
    }
}

/** A text field that commits on every change but keeps its own cursor state. */
@Composable
internal fun TextRow(
    title: String, value: String, placeholder: String? = null, help: String? = null, multiline: Boolean = false,
    secret: Boolean = false, mono: Boolean = false, keyboard: KeyboardType = KeyboardType.Text, onChange: (String) -> Unit,
) {
    var local by remember { mutableStateOf(value) }
    var focused by remember { mutableStateOf(false) }
    // the stored value arrives back a beat after each keystroke; while the field has focus, what was typed wins
    LaunchedEffect(value, focused) { if (!focused && value != local) local = value }
    OutlinedTextField(
        value = local, onValueChange = { local = it; onChange(it) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } },
        supportingText = help?.let { { Text(it) } },
        singleLine = !multiline, minLines = if (multiline) 2 else 1, maxLines = if (multiline) 8 else 1,
        visualTransformation = if (secret) PasswordVisualTransformation() else androidx.compose.ui.text.input.VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = if (secret) KeyboardType.Password else keyboard),
        textStyle = if (mono) MaterialTheme.typography.bodyMedium.copy(fontFamily = androidx.compose.ui.text.font.FontFamily.Monospace) else MaterialTheme.typography.bodyLarge,
        shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp).onFocusChanged { focused = it.isFocused },
    )
}

@Composable
internal fun NumRow(title: String, value: Double?, placeholder: String? = null, help: String? = null, onChange: (Double?) -> Unit) {
    var local by remember { mutableStateOf(value?.let(::fmt) ?: "") }
    LaunchedEffect(value) { if (value == null && local.toDoubleOrNull() != null) local = "" else if (value != null && local.toDoubleOrNull() != value) local = fmt(value) }
    OutlinedTextField(
        value = local, onValueChange = { t -> local = t; if (t.isBlank()) onChange(null) else t.toDoubleOrNull()?.let(onChange) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } }, supportingText = help?.let { { Text(it) } },
        singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
        isError = local.isNotBlank() && local.toDoubleOrNull() == null, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}

@Composable
internal fun IntRow(title: String, value: Int?, placeholder: String? = null, help: String? = null, onChange: (Int?) -> Unit) {
    var local by remember { mutableStateOf(value?.toString() ?: "") }
    LaunchedEffect(value) { if (value == null && local.toIntOrNull() != null) local = "" else if (value != null && local.toIntOrNull() != value) local = value.toString() }
    OutlinedTextField(
        value = local, onValueChange = { t -> local = t; if (t.isBlank()) onChange(null) else t.toIntOrNull()?.let(onChange) },
        label = { Text(title) }, placeholder = placeholder?.let { { Text(it) } }, supportingText = help?.let { { Text(it) } },
        singleLine = true, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        isError = local.isNotBlank() && local.toIntOrNull() == null, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
    )
}

@Composable
internal fun <T> EnumRow(title: String, options: List<T>, value: T, label: (T) -> String, help: String? = null, onChange: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            if (help != null) Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        androidx.compose.foundation.layout.Box {
            FilledTonalButton(onClick = { open = true }) { Text(label(value)) }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }, shape = MaterialTheme.shapes.medium,
                containerColor = MaterialTheme.colorScheme.surfaceContainer) {
                for (o in options) DropdownMenuItem(text = { Text(label(o)) }, onClick = { open = false; onChange(o) })
            }
        }
    }
}

private fun fmt(d: Double): String = if (d == d.toLong().toDouble()) d.toLong().toString() else d.toString()
