package com.neuraldeck.chat.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.data.McpServer
import com.neuraldeck.chat.data.SearchProvider
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.tools.Tool

/** The Tools section of Settings: master switches, providers, per-tool policies, MCP servers, memories. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ToolsSettings(vm: ChatViewModel, s: Settings, up: ((Settings) -> Settings) -> Unit) {
    val mcpStates by vm.mcpStates.collectAsStateWithLifecycle()
    val serverTools by vm.serverTools.collectAsStateWithLifecycle()
    val deckTools by vm.deckTools.collectAsStateWithLifecycle()
    val deckState by vm.deckState.collectAsStateWithLifecycle()
    val memories by vm.memories.collectAsStateWithLifecycle()
    val groups = remember(s.toolsEnabled, s.deckTools, s.mcpServers, mcpStates, serverTools, deckTools) { vm.tools.groups(s) }
    val shadowed = remember(groups, s.toolPolicy) { vm.tools.shadowed(s) }
    var showMemories by remember { mutableStateOf(false) }
    var addMcp by remember { mutableStateOf(false) }

    SwitchRow("Enable tools", "Send the active tools with every request to models whose template supports calls.", s.toolsEnabled) { v -> up { it.copy(toolsEnabled = v) } }
    if (!s.toolsEnabled) return

    IntRow("Agentic turns", s.agenticMaxTurns, "10", help = "How many tool rounds one message may take before stopping.") { v -> up { it.copy(agenticMaxTurns = v ?: 10) } }
    SwitchRow("Tell the model today's date", "Adds today's date to the system message. The date only: a clock there would change every minute and make the server re-read the whole conversation each message.", s.injectDateTime) { v -> up { it.copy(injectDateTime = v) } }
    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text("Memories", style = MaterialTheme.typography.bodyLarge)
            Text("Facts saved with the remember tool, shown to the model in every chat. ${memories.size} saved.", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(12.dp))
        FilledTonalButton(onClick = { showMemories = true }) { Text("Manage") }
        Spacer(Modifier.width(8.dp))
        Switch(checked = s.useMemories, onCheckedChange = { v -> up { it.copy(useMemories = v) } })
    }
    EnumRow("Web search provider", SearchProvider.entries, s.searchProvider, { it.label },
        help = "DuckDuckGo needs no key. SearXNG needs an instance with JSON output enabled. Brave needs an API key.") { v -> up { it.copy(searchProvider = v) } }
    if (s.searchProvider == SearchProvider.SEARXNG) TextRow("SearXNG URL", s.searxngUrl, placeholder = "https://searx.example.com", keyboard = KeyboardType.Uri) { v -> up { it.copy(searxngUrl = v) } }
    if (s.searchProvider == SearchProvider.BRAVE) TextRow("Brave Search API key", s.braveApiKey, secret = true) { v -> up { it.copy(braveApiKey = v) } }
    SwitchRow("llama-server built-in tools", "Offer the tools llama-server exposes on /tools when it runs with --tools (web search, fetch).", s.serverTools) { v -> up { it.copy(serverTools = v) } }

    if (groups.none { it.label == com.neuraldeck.chat.tools.DeckTool.GROUP }) {
        Text(com.neuraldeck.chat.tools.DeckTool.GROUP, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 16.dp, bottom = 4.dp))
        Text(when {
            !s.deckTools -> "Off (NeuralDeck deck → Deck tools)."
            deckState !is DeckState.SignedIn -> "Sign in to the deck (Settings → NeuralDeck deck) to get its tool pack: web search, news, Wikipedia, documents, spreadsheets, pictures, Python, GitHub, the deck itself, scheduled tasks and more."
            !deckTools.enabled -> "The deck has tool calls off for everyone (deck Settings → Chat Tools → Universal Tool Calls)."
            deckTools.error != null -> "Could not load the deck's tools: ${deckTools.error}"
            else -> "The deck offers no tools to this account right now."
        }, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    for (g in groups) {
        Text(g.label, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 16.dp, bottom = 4.dp))
        if (g.label == com.neuraldeck.chat.tools.DeckTool.GROUP) Text("Run on the deck; keys and files stay there. A deck tool with the same name as a phone tool takes its place.",
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        for (t in g.tools) ToolRow(t, vm.tools.policy(t, s), shadowed = t.key in shadowed) { p -> vm.setToolPolicy(t.key, if (p == t.defaultPolicy) null else p) }
    }

    Text("MCP servers", style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 20.dp, bottom = 4.dp))
    Text("Model Context Protocol servers (Streamable HTTP) whose tools the model may call. Each tool asks first until you set it to Allow.",
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    for (srv in s.mcpServers) {
        val st = mcpStates[srv.id]
        Card(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
            Column(Modifier.padding(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = srv.enabled, onCheckedChange = { vm.updateMcpServer(srv.copy(enabled = it)) })
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text(vm.tools.mcp.displayName(srv), style = MaterialTheme.typography.bodyLarge)
                        Text(srv.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
                        val (label, color) = when {
                            !srv.enabled -> "Disabled" to MaterialTheme.colorScheme.onSurfaceVariant
                            st == null || st.status == "connecting" -> "Connecting…" to MaterialTheme.colorScheme.onSurfaceVariant
                            st.status == "ok" -> "Connected · ${st.tools.size} tool${if (st.tools.size == 1) "" else "s"}" to MaterialTheme.colorScheme.primary
                            else -> (st.error ?: "Error") to MaterialTheme.colorScheme.error
                        }
                        Text(label, style = MaterialTheme.typography.labelSmall, color = color)
                    }
                    IconButton(onClick = { vm.reconnectMcp(srv.id) }) { Icon(Icons.Outlined.Refresh, "Reconnect") }
                    IconButton(onClick = { vm.removeMcpServer(srv.id) }) { Icon(Icons.Outlined.Delete, "Remove") }
                }
            }
        }
    }
    OutlinedButton(onClick = { addMcp = true }, modifier = Modifier.padding(vertical = 8.dp)) { Text("Add MCP server") }
    IntRow("MCP request timeout (seconds)", s.mcpTimeoutSeconds, "300") { v -> up { it.copy(mcpTimeoutSeconds = v ?: 300) } }

    if (addMcp) {
        var url by remember { mutableStateOf("") }
        var name by remember { mutableStateOf("") }
        var headers by remember { mutableStateOf("") }
        AlertDialog(
            onDismissRequest = { addMcp = false },
            title = { Text("Add MCP server") },
            text = {
                Column {
                    OutlinedTextField(url, { url = it }, label = { Text("URL") }, placeholder = { Text("https://example.com/mcp") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(name, { name = it }, label = { Text("Name (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(headers, { headers = it }, label = { Text("Headers JSON (optional)") }, placeholder = { Text("{\"Authorization\": \"Bearer …\"}") },
                        minLines = 2, textStyle = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace), modifier = Modifier.fillMaxWidth())
                }
            },
            confirmButton = { Button(enabled = url.startsWith("http"), onClick = { vm.addMcpServer(url, name, headers); addMcp = false }) { Text("Add") } },
            dismissButton = { TextButton(onClick = { addMcp = false }) { Text("Cancel") } },
        )
    }
    if (showMemories) MemoriesDialog(vm, onClose = { showMemories = false })
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ToolRow(t: Tool, policy: ToolPolicy, shadowed: Boolean = false, onChange: (ToolPolicy) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).padding(end = 6.dp)) {
                Text(t.name, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace))
                if (shadowed) Text("not offered: another source has a tool of this name", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.tertiary)
            }
            SingleChoiceSegmentedButtonRow(Modifier.height(30.dp).width(174.dp)) {
                ToolPolicy.entries.forEachIndexed { i, p ->
                    SegmentedButton(selected = policy == p, onClick = { onChange(p) },
                        shape = SegmentedButtonDefaults.itemShape(i, ToolPolicy.entries.size), icon = {},
                        label = { Text(p.label, style = MaterialTheme.typography.labelSmall, maxLines = 1) })
                }
            }
        }
        Text(t.description, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3)
    }
}

@Composable
private fun MemoriesDialog(vm: ChatViewModel, onClose: () -> Unit) {
    val memories by vm.memories.collectAsStateWithLifecycle()
    var newText by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Memories") },
        text = {
            Column {
                if (memories.isEmpty()) Text("Nothing is remembered yet. Ask the assistant to remember something, or add a fact below.",
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                LazyColumn(Modifier.weight(1f, fill = false)) {
                    items(memories, key = { it.id }) { m ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(m.text, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                            IconButton(onClick = { vm.deleteMemory(m.id) }) { Icon(Icons.Outlined.Delete, "Forget") }
                        }
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(newText, { newText = it }, placeholder = { Text("Add a fact…") }, singleLine = true, modifier = Modifier.weight(1f))
                    TextButton(enabled = newText.isNotBlank(), onClick = { vm.addMemory(newText); newText = "" }) { Text("Add") }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("Done") } },
        dismissButton = { if (memories.isNotEmpty()) TextButton(onClick = { vm.clearMemories() }) { Text("Forget all") } },
    )
}
