package com.neuraldeck.chat

import android.app.Application
import androidx.room.Room
import coil.ImageLoader
import coil.ImageLoaderFactory
import com.neuraldeck.chat.data.SettingsRepository
import com.neuraldeck.chat.data.db.AppDatabase
import com.neuraldeck.chat.net.DeckApi
import com.neuraldeck.chat.net.LlamaApi
import com.neuraldeck.chat.tools.ToolRegistry

class NeuralDeckApp : Application(), ImageLoaderFactory {
    val db: AppDatabase by lazy {
        Room.databaseBuilder(this, AppDatabase::class.java, "neuraldeck.db")
            .addMigrations(AppDatabase.MIGRATION_1_2, AppDatabase.MIGRATION_2_3, AppDatabase.MIGRATION_3_4, AppDatabase.MIGRATION_4_5).build()
    }
    val settings: SettingsRepository by lazy { SettingsRepository(this) }
    val api: LlamaApi by lazy { LlamaApi() }
    val deck: DeckApi by lazy { DeckApi() }
    val tools: ToolRegistry by lazy { ToolRegistry(this, deck) }

    /** Coil loads pictures through the deck client, so generated images arrive with the session cookie. */
    override fun newImageLoader(): ImageLoader =
        ImageLoader.Builder(this).okHttpClient { deck.client }.crossfade(true).build()
}
