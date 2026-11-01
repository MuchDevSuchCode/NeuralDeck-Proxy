package com.neuraldeck.chat.data.db

import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey
import kotlinx.serialization.Serializable

@Entity(tableName = "conversations")
data class ConversationEntity(
    @PrimaryKey val id: String,
    val title: String,
    /** The model the conversation was last sent with; the picker shows it. */
    val model: String,
    val createdAt: Long,
    val updatedAt: Long,
    val pinned: Boolean = false,
    /** Listed first, under Favorites, on the phone and in the web chat alike. */
    val favorite: Boolean = false,
    /** Cannot be deleted, one by one or with the rest, until unlocked. */
    val locked: Boolean = false,
    /** Tools are off for this conversation alone (the wrench in the top bar). */
    val noTools: Boolean = false,
    /** True once the conversation has been stored on the deck; its absence there then means it was deleted elsewhere. */
    val synced: Boolean = false,
)

/** An attachment a user message carries. Images live as files in app storage. */
@Serializable
data class Attachment(
    val kind: String,          // "image" or "text"
    val name: String,
    val mime: String = "",
    /** image: absolute file path; text: the file contents. */
    val data: String = "",
)

/** Generation statistics, as llama.cpp timings report them. */
@Serializable
data class MessageStats(
    val promptTokens: Int? = null,
    val predictedTokens: Int? = null,
    val promptPerSecond: Double? = null,
    val predictedPerSecond: Double? = null,
    val seconds: Double? = null,
    val estimated: Boolean = false,
)

@Entity(
    tableName = "messages",
    foreignKeys = [ForeignKey(
        entity = ConversationEntity::class, parentColumns = ["id"], childColumns = ["conversationId"],
        onDelete = ForeignKey.CASCADE,
    )],
    indices = [Index("conversationId"), Index(value = ["conversationId", "position"])],
)
data class MessageEntity(
    @PrimaryKey val id: String,
    val conversationId: String,
    val role: String,              // "user" or "assistant"
    val content: String,
    val think: String = "",
    val attachmentsJson: String = "[]",
    val statsJson: String = "",
    val error: String = "",
    val model: String = "",
    val createdAt: Long,
    val position: Int,
    /** Tool calls the assistant made in this turn, with their results, as JSON. */
    val toolCallsJson: String = "[]",
)

/** One function call the model made and what came of it. */
@Serializable
data class ToolCall(
    val id: String,
    val name: String,
    val args: String = "{}",
    /** pending, asking, running, done, error, denied */
    val status: String = "pending",
    val result: String? = null,
    /** Where the tool came from, for the card header (built-in group, MCP server name). */
    val source: String? = null,
)

/** A fact the assistant was asked to remember; shown to the model in the system message. */
@Entity(tableName = "memories")
data class MemoryEntity(
    @PrimaryKey val id: String,
    val text: String,
    val createdAt: Long,
)
