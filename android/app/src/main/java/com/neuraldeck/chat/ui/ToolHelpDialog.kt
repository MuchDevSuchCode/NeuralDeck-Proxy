package com.neuraldeck.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.tools.DeckTool

/**
 * The "?" panel of the deck's chat: how tool calls work, whether they are
 * on for this chat, and every tool by source with its status and what it
 * needs.
 */
@Composable
fun ToolHelpDialog(vm: ChatViewModel, onClose: () -> Unit, onSettings: () -> Unit) {
    val s by vm.settings.collectAsStateWithLifecycle()
    val deckState by vm.deckState.collectAsStateWithLifecycle()
    val deckTools by vm.deckTools.collectAsStateWithLifecycle()
    val model by vm.selectedModel.collectAsStateWithLifecycle()
    val chatOff by vm.chatToolsOff.collectAsStateWithLifecycle()
    val mcpStates by vm.mcpStates.collectAsStateWithLifecycle()
    val serverTools by vm.serverTools.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { if (vm.deckSignedIn) vm.tools.refreshDeckTools() }
    val groups = vm.tools.groups(s)
    val shadowed = vm.tools.shadowed(s)
    val modelNo = model?.caps?.let { !it.tools } ?: false

    val state = when {
        !s.toolsEnabled -> "Tools are off in this app (Settings → Tools)."
        chatOff -> "Tools are off for this chat; the Tools chip under the composer turns them on."
        modelNo -> "${model?.displayName ?: "This model"} does not support tool calling; pick one with the wrench badge from the Model menu."
        else -> "Tools are on for this chat."
    }
    val deckLine = when (val d = deckState) {
        is DeckState.SignedIn -> if (!deckTools.enabled) "The deck has tool calls off for everyone (deck Settings → Chat Tools → Universal Tool Calls)." else "Signed in to the deck as ${d.user.label}: its tools run there and keys stay there."
        is DeckState.Connecting -> "Connecting to the deck…"
        is DeckState.SignedOut -> "Not signed in to the deck" + (d.message?.let { ": $it" } ?: "") + ". Sign in from the account circle (Sign in… → Username) for web search, documents, images and more."
    }

    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Tools") },
        text = {
            LazyColumn(Modifier.fillMaxWidth()) {
                item {
                    Text(state, style = MaterialTheme.typography.bodyMedium)
                    Spacer(Modifier.height(6.dp))
                    Text(deckLine, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.height(8.dp))
                    Text("The model decides when a tool helps; ask plainly (\"search the web for…\", \"what's the weather in…\", \"run this in Python\") to nudge it. " +
                        "Tools set to Ask show Allow / Always allow / Deny in the chat. Every call shows as a card above the reply: expand it for the arguments and result.\n\n" +
                        "For pictures, /image <prompt> sends your exact words to the generator with no model rewriting them (options: --size 1024x768, --seed 7, --neg text). " +
                        "To restyle a picture, attach it and ask (\"make this a cartoon\"), or attach it with /image cartoon version, bold outlines; --from last reuses the latest image in the chat and --strength 0.3–0.9 sets how far to depart from it.\n\n" +
                        "Ask for \"a PDF\", \"a Word document\", \"a spreadsheet\" or \"a CSV file\" and the model writes it and hands back a download chip.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (deckTools.catalog.isNotEmpty()) {
                    item { GroupHeader(DeckTool.GROUP, "run on the deck, keys stay there") }
                    val offered = deckTools.tools.map { it.name }.toSet()
                    items(deckTools.catalog.size) { i ->
                        val c = deckTools.catalog[i]
                        val key = "deck:" + c.name
                        val policy = s.toolPolicy[key] ?: (if (c.name in DeckTool.ASK_FIRST) ToolPolicy.ASK else ToolPolicy.ALLOW)
                        val (label, kind) = when {
                            !deckTools.enabled || !s.deckTools -> "OFF" to 0
                            c.noAccess -> "NO ACCESS" to 2
                            !c.offered -> "NOT SET UP" to 2
                            policy == ToolPolicy.OFF -> "OFF" to 0
                            key in shadowed -> "SHADOWED" to 0
                            policy == ToolPolicy.ASK -> "ASKS" to 1
                            else -> "READY" to 1
                        }
                        ToolHelpRow(c.name, c.description, label, kind, if (!c.offered && !c.noAccess) "needs ${c.needs}" else if (c.noAccess) "your account lacks the view it needs" else null, c.name in offered)
                    }
                }
                for (g in groups) {
                    if (g.label == DeckTool.GROUP) continue
                    item { GroupHeader(g.label, null) }
                    items(g.tools.size) { i ->
                        val t = g.tools[i]
                        val p = vm.tools.policy(t, s)
                        val (label, kind) = when {
                            p == ToolPolicy.OFF -> "OFF" to 0
                            t.key in shadowed -> "SHADOWED" to 0
                            p == ToolPolicy.ASK -> "ASKS" to 1
                            else -> "READY" to 1
                        }
                        ToolHelpRow(t.name, t.description, label, kind, if (t.key in shadowed) "another source offers a tool of this name" else null, true)
                    }
                }
                if (s.mcpServers.isEmpty()) item { GroupHeader("MCP servers", "none added — Settings → Tools") }
                else if (mcpStates.values.none { it.status == "ok" }) item { GroupHeader("MCP servers", "none connected") }
                if (serverTools.isEmpty()) item { GroupHeader("llama-server built-in", "none; llama-server runs without --tools") }
                item { Spacer(Modifier.height(4.dp)) }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("Close") } },
        dismissButton = { TextButton(onClick = { onClose(); onSettings() }) { Text("Tool settings") } },
    )
}

@Composable
private fun GroupHeader(title: String, sub: String?) {
    Row(Modifier.padding(top = 14.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
        if (sub != null) { Spacer(Modifier.width(6.dp)); Text("· $sub", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.outline) }
    }
}

@Composable
private fun ToolHelpRow(name: String, description: String, status: String, kind: Int, note: String?, offered: Boolean) {
    val scheme = MaterialTheme.colorScheme
    val (bg, fg) = when (kind) {
        1 -> scheme.primaryContainer to scheme.onPrimaryContainer
        2 -> scheme.errorContainer to scheme.onErrorContainer
        else -> scheme.surfaceContainerHighest to scheme.onSurfaceVariant
    }
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(name, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace), modifier = Modifier.weight(1f),
                color = if (offered) scheme.onSurface else scheme.onSurfaceVariant)
            Text(status, style = MaterialTheme.typography.labelSmall, color = fg,
                modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(bg).padding(horizontal = 6.dp, vertical = 2.dp))
        }
        Text(description, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant, maxLines = 3)
        if (note != null) Text(note, style = MaterialTheme.typography.labelSmall, color = if (kind == 2) scheme.error else scheme.outline)
    }
}

@Suppress("unused")
private val Transparent = Color.Transparent
