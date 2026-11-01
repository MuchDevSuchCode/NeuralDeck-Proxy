package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.ToolPolicy
import com.neuraldeck.chat.net.DeckApi
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * One of the deck's built-in tools (web search, documents, images, Python,
 * the deck itself…). The definition comes from GET /api/tools; the call
 * runs on the deck through POST /api/tools/run, so API keys and files stay
 * there and the phone only sees what the tool returned.
 */
class DeckTool(val def: JsonObject, private val deck: DeckApi) : Tool() {
    private val fn = def["function"] as? JsonObject
    override val name: String = fn?.get("name")?.jsonPrimitive?.contentOrNull ?: ""
    override val description: String = fn?.get("description")?.jsonPrimitive?.contentOrNull ?: ""
    override val parameters: JsonObject = fn?.get("parameters") as? JsonObject ?: buildJsonObject { put("type", "object") }
    override val group = GROUP
    override val key = "deck:$name"
    /** Reading and making things runs silently; anything that acts on the deck, the house or the mail asks first. */
    override val defaultPolicy: ToolPolicy = if (name in ASK_FIRST) ToolPolicy.ASK else ToolPolicy.ALLOW
    override val timeoutMs: Long = if (name == "generate_image") 930_000L else if (name == "benchmark") 900_000L else 600_000L

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        var a = args
        if (name == "generate_image") {
            // "last" / "attached" / "generated" is resolved here, so the saved call stays small
            val src = args["source_image"]?.jsonPrimitive?.contentOrNull?.trim()
            if (!src.isNullOrEmpty() && !src.startsWith("data:") && !src.startsWith("/api/generated/")) {
                val which = src.lowercase().let { if (it == "attached" || it == "generated") it else "last" }
                val resolved = ctx.lastImage(which)
                    ?: return ToolResult.error("there is no image in this chat to start from: attach one or generate one first")
                a = JsonObject(args + ("source_image" to JsonPrimitive(resolved)))
            }
        }
        val (content, isError) = deck.runTool(name, a)
        return ToolResult(clip(content), isError)
    }

    companion object {
        const val GROUP = "NeuralDeck"
        val ASK_FIRST = setOf("run_python", "launch_model", "stop_model", "benchmark", "schedule_task", "cancel_task",
            "home_assistant", "send_email")
        /** Tools whose result carries a file the chat shows under the call. */
        val FILE_TOOLS = setOf("create_document", "create_spreadsheet", "write_file")
        val MEDIA_TOOLS = FILE_TOOLS + setOf("generate_image", "speak")
    }
}
