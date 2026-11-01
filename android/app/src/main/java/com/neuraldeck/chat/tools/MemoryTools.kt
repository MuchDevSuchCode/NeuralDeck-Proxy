package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.data.db.MemoryEntity
import kotlinx.serialization.json.JsonObject
import java.util.UUID

/** remember: a persistent fact about the user, shown to the model in every later conversation. */
class RememberTool : Tool() {
    override val name = "remember"
    override val description = "Save a short fact about the user or their preferences to long-term memory, so it is known in future conversations (e.g. \"User's name is Sam\", \"Prefers metric units\"). Use when the user asks you to remember something or states a lasting preference."
    override val parameters = schema(str("fact", "The fact to remember, one sentence"), required = listOf("fact"))
    override val group = "Memory"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val fact = args.string("fact")?.trim() ?: return ToolResult.error("fact is required")
        if (fact.length > 500) return ToolResult.error("Keep a memory under 500 characters")
        val existing = ctx.db.memories().list()
        if (existing.any { it.text.equals(fact, true) }) return ToolResult("Already remembered: $fact")
        if (existing.size >= 200) return ToolResult.error("Memory is full (200 facts); ask the user to prune memories in Settings → Tools")
        ctx.db.memories().upsert(MemoryEntity(UUID.randomUUID().toString(), fact, System.currentTimeMillis()))
        return ToolResult("Remembered: $fact")
    }
}

class ForgetTool : Tool() {
    override val name = "forget"
    override val description = "Delete a remembered fact. Give the text (or a distinctive part of it) of the memory to remove."
    override val parameters = schema(str("fact", "The memory's text, or a unique part of it"), required = listOf("fact"))
    override val group = "Memory"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val q = args.string("fact")?.trim() ?: return ToolResult.error("fact is required")
        val hits = ctx.db.memories().list().filter { it.text.contains(q, true) }
        return when (hits.size) {
            0 -> ToolResult.error("No memory contains \"$q\"")
            1 -> { ctx.db.memories().delete(hits[0].id); ToolResult("Forgot: ${hits[0].text}") }
            else -> ToolResult("Several memories match; be more specific:\n" + hits.joinToString("\n") { "- ${it.text}" })
        }
    }
}

class ListMemoriesTool : Tool() {
    override val name = "list_memories"
    override val description = "List everything saved to long-term memory about the user."
    override val parameters = schema()
    override val group = "Memory"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val all = ctx.db.memories().list()
        return if (all.isEmpty()) ToolResult("Nothing is remembered yet") else ToolResult(all.joinToString("\n") { "- ${it.text}" })
    }
}

/** search_conversations: look things up in earlier chats on this device. */
class SearchConversationsTool : Tool() {
    override val name = "search_conversations"
    override val description = "Search the user's earlier conversations in this app for a word or phrase and return matching excerpts with the conversation title and date. Use when the user refers to something discussed before."
    override val parameters = schema(str("query", "Word or phrase to look for"), int("max", "Maximum excerpts (default 8)"), required = listOf("query"))
    override val group = "Memory"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val q = args.string("query")?.trim() ?: return ToolResult.error("query is required")
        val max = (args.int("max") ?: 8).coerceIn(1, 30)
        // LIKE wildcards in the query are escaped, so "generate_image" matches that and not "generate image"
        val needle = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        val hits = ctx.db.messages().search(needle, max * 3)
        if (hits.isEmpty()) return ToolResult("Nothing in earlier conversations mentions \"$q\"")
        val titles = HashMap<String, String>()
        val out = StringBuilder()
        var n = 0
        for (m in hits) {
            if (n >= max) break
            val title = titles.getOrPut(m.conversationId) { ctx.db.conversations().get(m.conversationId)?.title ?: "(deleted)" }
            val idx = m.content.indexOf(q, ignoreCase = true).coerceAtLeast(0)
            val from = (idx - 120).coerceAtLeast(0); val to = (idx + q.length + 200).coerceAtMost(m.content.length)
            val excerpt = (if (from > 0) "…" else "") + m.content.substring(from, to).replace('\n', ' ') + (if (to < m.content.length) "…" else "")
            out.append("- [$title, ${m.createdAt.asLocalDateTime()}, ${m.role}] $excerpt\n")
            n++
        }
        return ToolResult(out.toString().trim())
    }
}
