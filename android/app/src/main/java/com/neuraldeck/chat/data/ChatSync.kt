package com.neuraldeck.chat.data

import android.app.Application
import android.util.Base64
import com.neuraldeck.chat.data.db.AppDatabase
import com.neuraldeck.chat.data.db.Attachment
import com.neuraldeck.chat.data.db.ConversationEntity
import com.neuraldeck.chat.data.db.MessageEntity
import com.neuraldeck.chat.data.db.MessageStats
import com.neuraldeck.chat.data.db.ToolCall
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.util.Images
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.util.UUID

/**
 * Conversations mirrored on the deck, per account, in the shape the deck's
 * own Chat tab saves (`id`, `title`, `created`, `updated`, `model`,
 * `messages` with `atts`, `think`, `toolCalls`, `stats`), so a chat started
 * on the phone shows up in the browser and the other way round, and the
 * deck's scheduled tasks land here too. Newer `updated` wins; a conversation
 * that was on the deck once and is gone now was deleted elsewhere.
 */
class ChatSync(private val app: Application, private val db: AppDatabase, private val deck: DeckApi) {
    private val mutex = Mutex()
    private val json = ChatRequest.json

    data class Result(val pulled: Int, val pushed: Int, val removed: Int)

    // ── to the deck's shape ───────────────────────────────────────────────

    fun toJson(c: ConversationEntity, msgs: List<MessageEntity>): JsonObject = buildJsonObject {
        put("id", c.id); put("title", c.title); put("created", c.createdAt); put("updated", c.updatedAt)
        put("model", c.model); put("pinned", c.pinned); if (c.noTools) put("noTools", true)
        if (c.favorite) put("favorite", true); if (c.locked) put("locked", true)
        put("messages", buildJsonArray {
            for (m in msgs) add(buildJsonObject {
                put("id", m.id); put("role", m.role); put("content", m.content)
                if (m.role == "user") {
                    val atts = ChatRequest.attachments(m)
                    if (atts.isNotEmpty()) put("atts", buildJsonArray {
                        for (a in atts) {
                            if (a.kind == "image") {
                                val f = File(a.data)
                                if (!f.exists()) continue
                                add(buildJsonObject { put("kind", "image"); put("name", a.name); put("mime", a.mime.ifBlank { "image/jpeg" }); put("data", Images.dataUrl(f)) })
                            } else add(buildJsonObject { put("kind", "text"); put("name", a.name); put("data", a.data) })
                        }
                    })
                } else {
                    if (m.think.isNotBlank()) put("think", m.think)
                    if (m.model.isNotBlank()) put("model", m.model)
                    if (m.error.isNotBlank()) put("err", m.error)
                    m.stats()?.let { s ->
                        put("stats", buildJsonObject {
                            s.predictedPerSecond?.let { put("tps", it) }; s.predictedTokens?.let { put("n", it) }
                            s.promptPerSecond?.let { put("ptps", it) }; s.seconds?.let { put("secs", it) }
                        })
                    }
                    val calls = ChatRequest.toolCalls(m)
                    if (calls.isNotEmpty()) put("toolCalls", buildJsonArray {
                        for (t in calls) add(buildJsonObject {
                            put("id", t.id); put("name", t.name); put("args", t.args); put("status", t.status)
                            t.result?.let { put("result", it) }; t.source?.let { put("source", it) }
                        })
                    })
                }
            })
        })
    }

    // ── from the deck's shape ─────────────────────────────────────────────

    private fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.contentOrNull
    private fun JsonObject.long(k: String): Long? = (this[k] as? JsonPrimitive)?.let { it.longOrNull ?: it.doubleOrNull?.toLong() }

    /** Writes a data URL's image into app storage; null when it is not one. */
    private fun importDataUrl(data: String, name: String): File? {
        // the header is parsed by hand: a regex over a multi-megabyte payload copies it and burns a core
        if (!data.startsWith("data:image/")) return null
        val comma = data.indexOf(";base64,").takeIf { it > 5 } ?: return null
        val mime = data.substring(5, comma)
        if (!mime.all { it.isLetterOrDigit() || it in "/+.-" }) return null
        val bytes = runCatching { Base64.decode(data.substring(comma + 8), Base64.DEFAULT) }.getOrNull() ?: return null
        val ext = when (mime) { "image/png" -> "png"; "image/webp" -> "webp"; "image/gif" -> "gif"; else -> "jpg" }
        val f = File(Images.dir(app), "${UUID.randomUUID()}.$ext")
        f.writeBytes(bytes)
        return f
    }

    fun fromJson(j: JsonObject): Pair<ConversationEntity, List<MessageEntity>>? {
        val id = j.str("id") ?: return null
        val msgs = j["messages"] as? JsonArray ?: return null
        val now = System.currentTimeMillis()
        val created = j.long("created") ?: now
        val conv = ConversationEntity(
            id = id, title = j.str("title")?.ifBlank { null } ?: "New chat", model = j.str("model") ?: "",
            createdAt = created, updatedAt = j.long("updated") ?: created,
            pinned = (j["pinned"] as? JsonPrimitive)?.booleanOrNull ?: false,
            favorite = (j["favorite"] as? JsonPrimitive)?.booleanOrNull ?: false,
            locked = (j["locked"] as? JsonPrimitive)?.booleanOrNull ?: false,
            noTools = (j["noTools"] as? JsonPrimitive)?.booleanOrNull ?: false, synced = true,
        )
        val out = ArrayList<MessageEntity>()
        for ((i, el) in msgs.withIndex()) {
            val m = el as? JsonObject ?: continue
            val role = m.str("role") ?: continue
            if (role != "user" && role != "assistant") continue
            val mid = m.str("id")?.ifBlank { null } ?: UUID.randomUUID().toString()
            val content = m.str("content") ?: ""
            if (role == "user") {
                val atts = (m["atts"] as? JsonArray)?.mapNotNull { a ->
                    val o = a as? JsonObject ?: return@mapNotNull null
                    val name = o.str("name") ?: "file"
                    when (o.str("kind")) {
                        "image" -> importDataUrl(o.str("data") ?: "", name)?.let { Attachment("image", name, o.str("mime") ?: "image/jpeg", it.absolutePath) }
                        "text" -> Attachment("text", name, o.str("mime") ?: "text/plain", o.str("data") ?: "")
                        "pdf" -> o.str("text")?.let { Attachment("text", name, "application/pdf", it) }
                        else -> null
                    }
                } ?: emptyList()
                out.add(MessageEntity(id = mid, conversationId = id, role = "user", content = content,
                    attachmentsJson = json.encodeToString(atts), createdAt = created + i, position = i))
            } else {
                val st = m["stats"] as? JsonObject
                val stats = st?.let {
                    MessageStats(predictedTokens = it["n"]?.jsonPrimitive?.intOrNull, predictedPerSecond = it["tps"]?.jsonPrimitive?.doubleOrNull,
                        promptPerSecond = it["ptps"]?.jsonPrimitive?.doubleOrNull, seconds = it["secs"]?.jsonPrimitive?.doubleOrNull)
                }
                val calls = (m["toolCalls"] as? JsonArray)?.mapNotNull { t ->
                    val o = t as? JsonObject ?: return@mapNotNull null
                    ToolCall(id = o.str("id") ?: return@mapNotNull null, name = o.str("name") ?: return@mapNotNull null,
                        args = o.str("args") ?: "{}", status = o.str("status") ?: "done", result = o.str("result"), source = o.str("source"))
                } ?: emptyList()
                out.add(MessageEntity(id = mid, conversationId = id, role = "assistant", content = content, think = m.str("think") ?: "",
                    statsJson = stats?.let { json.encodeToString(it) } ?: "", error = m.str("err") ?: "", model = m.str("model") ?: "",
                    createdAt = created + i, position = i, toolCallsJson = json.encodeToString(calls)))
            }
        }
        return conv to out
    }

    // ── the sync itself ───────────────────────────────────────────────────

    private suspend fun replaceLocal(conv: ConversationEntity, msgs: List<MessageEntity>) {
        for (m in db.messages().list(conv.id)) for (a in ChatRequest.attachments(m)) if (a.kind == "image") runCatching { File(a.data).delete() }
        db.messages().deleteAllFor(conv.id)
        db.conversations().upsert(conv)
        db.messages().upsertAll(msgs)
    }

    private suspend fun pushOne(c: ConversationEntity) {
        deck.putChat(c.id, toJson(c, db.messages().list(c.id)))
        if (!c.synced) db.conversations().setSynced(c.id, true)
    }

    /** Saves one conversation to the deck; errors are the caller's to report. */
    suspend fun push(cid: String) = mutex.withLock {
        val c = db.conversations().get(cid) ?: return
        pushOne(c)
    }

    suspend fun delete(cid: String) = mutex.withLock { runCatching { deck.deleteChat(cid) } }

    suspend fun clear() = mutex.withLock { deck.clearChats() }

    /**
     * Brings both sides level. `skip` is the conversation being generated
     * right now, which is left alone until the round ends.
     */
    suspend fun syncAll(skip: String?): Result = mutex.withLock {
        val remote = deck.listChats()
        val remoteById = LinkedHashMap<String, JsonObject>()
        for (r in remote) r.str("id")?.let { remoteById[it] = r }
        val local = db.conversations().listAll().associateBy { it.id }
        var pulled = 0; var pushed = 0; var removed = 0
        for ((id, r) in remoteById) {
            if (id == skip) continue
            val l = local[id]
            val rUpdated = r.long("updated") ?: 0L
            when {
                l == null -> fromJson(r)?.let { (c, ms) -> replaceLocal(c, ms); pulled++ }
                // the newer copy wins, flags included: a pin, favorite or lock set anywhere bumps the chat's time
                rUpdated > l.updatedAt + 500 -> fromJson(r)?.let { (c, ms) -> replaceLocal(c, ms); pulled++ }
                l.updatedAt > rUpdated + 500 -> { pushOne(l); pushed++ }
                !l.synced -> db.conversations().setSynced(id, true)
            }
        }
        for ((id, l) in local) {
            if (id == skip || remoteById.containsKey(id)) continue
            if (l.synced) {
                for (m in db.messages().list(id)) for (a in ChatRequest.attachments(m)) if (a.kind == "image") runCatching { File(a.data).delete() }
                db.conversations().delete(id); removed++
            } else { pushOne(l); pushed++ }
        }
        Result(pulled, pushed, removed)
    }
}

private fun MessageEntity.stats(): MessageStats? =
    statsJson.takeIf { it.isNotBlank() }?.let { runCatching { ChatRequest.json.decodeFromString<MessageStats>(it) }.getOrNull() }
