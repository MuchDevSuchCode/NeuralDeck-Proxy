package com.neuraldeck.chat.tools

import android.app.Application
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.net.CatalogEntry
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.net.DeckException
import com.neuraldeck.chat.net.ModelInfo
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.JsonArray

/** A labelled set of tools for the Settings screen. */
data class ToolGroup(val label: String, val tools: List<Tool>, val mcpServerId: String? = null)

/** What the deck said about its tool pack the last time it was asked. */
data class DeckToolsState(
    /** The deck's master switch (Settings → Chat Tools → Universal Tool Calls). */
    val enabled: Boolean = true,
    val tools: List<Tool> = emptyList(),
    val catalog: List<CatalogEntry> = emptyList(),
    /** Why the list could not be fetched, if it could not. */
    val error: String? = null,
    val fetched: Boolean = false,
)

/**
 * Every tool the assistant can offer: the deck's built-in pack, the phone's
 * own built-ins, llama-server's tools, and whatever the configured MCP
 * servers export. Settings decide which are on and whether they ask first;
 * the model is only sent the active ones, with duplicate names dropped
 * (first source wins, and the deck's pack comes first).
 */
class ToolRegistry(private val app: Application, private val deck: DeckApi) {
    val builtins: List<Tool> = listOf(
        // Web
        WebSearchTool(), FetchUrlTool(),
        // Utilities
        DateTimeTool(), CalculateTool(), RunJavascriptTool(), WeatherTool(),
        // Memory
        RememberTool(), ForgetTool(), ListMemoriesTool(), SearchConversationsTool(),
        // Device
        DeviceInfoTool(), LocationTool(), OpenUrlTool(), OpenAppTool(), OpenMapTool(),
        SetAlarmTool(), SetTimerTool(), ReminderTool(), ClipboardWriteTool(), ClipboardReadTool(), FlashlightTool(),
        // Communication
        DialTool(), ComposeSmsTool(), ComposeEmailTool(), ShareTool(),
        // Calendar & contacts
        CalendarListTool(), CalendarCreateTool(), ContactsSearchTool(),
    )

    val mcp = McpManager()
    private val server = LlamaServerTools()

    private val _serverTools = MutableStateFlow<List<Tool>>(emptyList())
    val serverTools: StateFlow<List<Tool>> = _serverTools.asStateFlow()

    private val _deckTools = MutableStateFlow(DeckToolsState())
    val deckTools: StateFlow<DeckToolsState> = _deckTools.asStateFlow()

    suspend fun refreshServerTools(s: Settings) {
        _serverTools.value = if (s.serverTools) server.list(s.baseUrl, s.apiKey) else emptyList()
    }

    /** Asks the deck for its tool pack; a failure keeps the last list but records why. */
    suspend fun refreshDeckTools(): DeckToolsState {
        val st = try {
            val d = deck.tools()
            DeckToolsState(d.enabled, d.tools.map { DeckTool(it, deck) }.filter { it.name.isNotEmpty() }, d.catalog, null, true)
        } catch (e: DeckException) {
            _deckTools.value.copy(error = e.message, fetched = true)
        } catch (e: Exception) {
            _deckTools.value.copy(error = e.message ?: e.javaClass.simpleName, fetched = true)
        }
        _deckTools.value = st
        return st
    }

    fun clearDeckTools() { _deckTools.value = DeckToolsState() }

    /** Connect every enabled MCP server that is not connected yet (or all, when forced). */
    suspend fun connectMcp(s: Settings, force: Boolean = false) {
        val live = mcp.states.value
        for (srv in s.mcpServers) {
            if (!srv.enabled) { mcp.forget(srv.id); continue }
            if (force || live[srv.id] == null || live[srv.id]?.status == "error") mcp.connect(srv)
        }
        for (id in live.keys) if (s.mcpServers.none { it.id == id }) mcp.forget(id)
    }

    fun policy(t: Tool, s: Settings): ToolPolicy = s.toolPolicy[t.key] ?: t.defaultPolicy

    /** The deck's pack first, then the phone's built-ins by group, llama-server's, then one group per connected MCP server. */
    fun groups(s: Settings): List<ToolGroup> {
        val out = ArrayList<ToolGroup>()
        val d = _deckTools.value
        if (s.deckTools && d.enabled && d.tools.isNotEmpty()) out.add(ToolGroup(DeckTool.GROUP, d.tools))
        for ((label, tools) in builtins.groupBy { it.group }) out.add(ToolGroup(label, tools))
        if (_serverTools.value.isNotEmpty()) out.add(ToolGroup("llama-server built-in", _serverTools.value))
        val states = mcp.states.value
        for (srv in s.mcpServers) {
            val st = states[srv.id] ?: continue
            if (!srv.enabled || st.tools.isEmpty()) continue
            val label = mcp.displayName(srv)
            out.add(ToolGroup(label, st.tools.map { McpTool(srv, it, mcp, label) }, srv.id))
        }
        return out
    }

    /** The tools a request may carry: active by policy, unique by name, unless this chat has them off. */
    fun active(s: Settings, model: ModelInfo?, chatOff: Boolean = false): List<Tool> {
        if (!s.toolsEnabled || chatOff) return emptyList()
        if (model?.caps != null && !model.caps.tools) return emptyList()   // the chat template cannot express calls
        val seen = HashSet<String>()
        return groups(s).flatMap { it.tools }.filter { policy(it, s) != ToolPolicy.OFF && seen.add(it.name) }
    }

    /** Keys of enabled tools whose name another source already took, so they are never offered. */
    fun shadowed(s: Settings): Set<String> {
        val seen = HashSet<String>()
        val out = HashSet<String>()
        for (t in groups(s).flatMap { it.tools }) {
            if (policy(t, s) == ToolPolicy.OFF) continue
            if (!seen.add(t.name)) out.add(t.key)
        }
        return out
    }

    fun definitions(tools: List<Tool>): JsonArray = JsonArray(tools.map { it.definition() })
}
