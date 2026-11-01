package com.neuraldeck.chat.data

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * `/image <prompt> [--size WxH] [--seed N] [--neg text] [--from last|attached|generated] [--strength 0.6]`:
 * the user's exact words go to the image model with no chat model rewriting
 * them, as the deck's Chat tab does it.
 */
sealed interface ImageCommand {
    data object NotCommand : ImageCommand
    data class Error(val message: String) : ImageCommand
    data class Run(val prompt: String, val args: JsonObject, val sourceImage: String?) : ImageCommand

    companion object {
        const val USAGE = "usage: /image <prompt> [--size 1024x768] [--seed 7] [--neg text] [--from last|attached|generated] [--strength 0.6] — or attach a picture to restyle it"
        private val BARE = Regex("""^/(?:image|imagine|img)\s*$""", RegexOption.IGNORE_CASE)
        private val HEAD = Regex("""^/(?:image|imagine|img)\s+([\s\S]+)$""", RegexOption.IGNORE_CASE)

        fun parse(text: String): ImageCommand {
            val t = text.trim()
            if (BARE.matches(t)) return Error(USAGE)
            val m = HEAD.find(t) ?: return NotCommand
            var prompt = m.groupValues[1]
            var width: Int? = null; var height: Int? = null; var seed: Long? = null
            var from: String? = null; var strength: Double? = null; var negative: String? = null
            prompt = prompt.replace(Regex("""\s--size\s+(\d{2,4})x(\d{2,4})\b""", RegexOption.IGNORE_CASE)) { width = it.groupValues[1].toInt(); height = it.groupValues[2].toInt(); "" }
                .replace(Regex("""\s--seed\s+(\d+)\b""", RegexOption.IGNORE_CASE)) { seed = it.groupValues[1].toLong(); "" }
                .replace(Regex("""\s--from\s+(last|attached|generated)\b""", RegexOption.IGNORE_CASE)) { from = it.groupValues[1].lowercase(); "" }
                .replace(Regex("""\s--strength\s+(0?\.\d+|1(?:\.0+)?|0)\b""", RegexOption.IGNORE_CASE)) { strength = it.groupValues[1].toDouble(); "" }
                .replace(Regex("""\s--neg(?:ative)?\s+"([^"]+)\"""", RegexOption.IGNORE_CASE)) { negative = it.groupValues[1]; "" }
                .replace(Regex("""\s--neg(?:ative)?\s+([^-][\s\S]*)$""", RegexOption.IGNORE_CASE)) { negative = it.groupValues[1].trim(); "" }
                .trim()
            if (prompt.isEmpty()) return Error("give /image a prompt")
            val args = buildJsonObject {
                put("prompt", prompt)
                width?.let { put("width", it) }; height?.let { put("height", it) }
                seed?.let { put("seed", it) }; strength?.let { put("strength", it) }
                negative?.let { put("negative", it) }
                from?.let { put("source_image", it) }
            }
            return Run(prompt, args, from)
        }
    }
}
