package com.neuraldeck.chat.data.db

import androidx.room.Dao
import androidx.room.Database
import androidx.room.Delete
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.RoomDatabase
import androidx.room.Update
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import kotlinx.coroutines.flow.Flow

@Dao
interface ConversationDao {
    @Query("SELECT * FROM conversations ORDER BY favorite DESC, pinned DESC, updatedAt DESC")
    fun observeAll(): Flow<List<ConversationEntity>>

    @Query("SELECT * FROM conversations WHERE id = :id")
    suspend fun get(id: String): ConversationEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(c: ConversationEntity)

    @Query("UPDATE conversations SET title = :title WHERE id = :id")
    suspend fun rename(id: String, title: String)

    @Query("UPDATE conversations SET pinned = :pinned WHERE id = :id")
    suspend fun pin(id: String, pinned: Boolean)

    @Query("UPDATE conversations SET favorite = :favorite WHERE id = :id")
    suspend fun setFavorite(id: String, favorite: Boolean)

    @Query("UPDATE conversations SET locked = :locked WHERE id = :id")
    suspend fun setLocked(id: String, locked: Boolean)

    /** A flag change counts as an edit, so the other side takes it on the next sync. */
    @Query("UPDATE conversations SET updatedAt = :at WHERE id = :id")
    suspend fun bump(id: String, at: Long)

    @Query("UPDATE conversations SET noTools = :off WHERE id = :id")
    suspend fun setNoTools(id: String, off: Boolean)

    @Query("UPDATE conversations SET synced = :synced WHERE id = :id")
    suspend fun setSynced(id: String, synced: Boolean)

    @Query("SELECT * FROM conversations")
    suspend fun listAll(): List<ConversationEntity>

    @Query("UPDATE conversations SET model = :model, updatedAt = :at WHERE id = :id")
    suspend fun touch(id: String, model: String, at: Long)

    @Query("DELETE FROM conversations WHERE id = :id")
    suspend fun delete(id: String)

    /** Every chat but the locked ones. */
    @Query("DELETE FROM conversations WHERE locked = 0")
    suspend fun deleteUnlocked()
}

@Dao
interface MessageDao {
    @Query("SELECT * FROM messages WHERE conversationId = :cid ORDER BY position ASC")
    fun observe(cid: String): Flow<List<MessageEntity>>

    @Query("SELECT * FROM messages WHERE conversationId = :cid ORDER BY position ASC")
    suspend fun list(cid: String): List<MessageEntity>

    @Query("SELECT * FROM messages WHERE id = :id")
    suspend fun get(id: String): MessageEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(m: MessageEntity)

    @Update
    suspend fun update(m: MessageEntity)

    @Delete
    suspend fun delete(m: MessageEntity)

    @Query("SELECT * FROM messages WHERE conversationId = :cid AND position >= :fromPosition")
    suspend fun listFrom(cid: String, fromPosition: Int): List<MessageEntity>

    @Query("DELETE FROM messages WHERE conversationId = :cid AND position >= :fromPosition")
    suspend fun deleteFrom(cid: String, fromPosition: Int)

    @Query("DELETE FROM messages WHERE conversationId = :cid")
    suspend fun deleteAllFor(cid: String)

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(ms: List<MessageEntity>)

    @Query("SELECT MAX(position) FROM messages WHERE conversationId = :cid")
    suspend fun maxPosition(cid: String): Int?

    /** Full-text-ish search across every conversation, newest first; for the search_conversations tool. `needle` is LIKE-escaped with a backslash. */
    @Query("SELECT * FROM messages WHERE content LIKE '%' || :needle || '%' ESCAPE '\\' ORDER BY createdAt DESC LIMIT :limit")
    suspend fun search(needle: String, limit: Int): List<MessageEntity>
}

@Dao
interface MemoryDao {
    @Query("SELECT * FROM memories ORDER BY createdAt ASC")
    fun observeAll(): Flow<List<MemoryEntity>>

    @Query("SELECT * FROM memories ORDER BY createdAt ASC")
    suspend fun list(): List<MemoryEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsert(m: MemoryEntity)

    @Query("DELETE FROM memories WHERE id = :id")
    suspend fun delete(id: String)

    @Query("DELETE FROM memories")
    suspend fun deleteAll()
}

@Database(entities = [ConversationEntity::class, MessageEntity::class, MemoryEntity::class], version = 5, exportSchema = true)
abstract class AppDatabase : RoomDatabase() {
    abstract fun conversations(): ConversationDao
    abstract fun messages(): MessageDao
    abstract fun memories(): MemoryDao

    companion object {
        /** v1 → v2: tool calls on messages, the memories table. */
        val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE messages ADD COLUMN toolCallsJson TEXT NOT NULL DEFAULT '[]'")
                db.execSQL("CREATE TABLE IF NOT EXISTS memories (id TEXT NOT NULL PRIMARY KEY, text TEXT NOT NULL, createdAt INTEGER NOT NULL)")
            }
        }

        /** v2 → v3: the per-chat tools switch and the deck-sync flag. */
        val MIGRATION_2_3 = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE conversations ADD COLUMN noTools INTEGER NOT NULL DEFAULT 0")
                db.execSQL("ALTER TABLE conversations ADD COLUMN synced INTEGER NOT NULL DEFAULT 0")
            }
        }

        /** v4 → v5: favorite and locked chats. */
        val MIGRATION_4_5 = object : Migration(4, 5) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE conversations ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0")
                db.execSQL("ALTER TABLE conversations ADD COLUMN locked INTEGER NOT NULL DEFAULT 0")
            }
        }

        /** v3 → v4: every message query orders or cuts by position within a conversation. */
        val MIGRATION_3_4 = object : Migration(3, 4) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("CREATE INDEX IF NOT EXISTS index_messages_conversationId_position ON messages (conversationId, position)")
            }
        }
    }
}
