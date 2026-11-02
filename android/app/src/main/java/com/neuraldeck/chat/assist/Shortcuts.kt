package com.neuraldeck.chat.assist

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.RemoteViews
import com.neuraldeck.chat.NeuralDeckApp
import com.neuraldeck.chat.OverlayActivity
import com.neuraldeck.chat.R
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking

private fun overlayIntent(ctx: Context, mode: String) =
    Intent(ctx, OverlayActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(OverlayActivity.EXTRA_MODE, mode)

private fun overlayPending(ctx: Context, mode: String, code: Int): PendingIntent =
    PendingIntent.getActivity(ctx, code, overlayIntent(ctx, mode), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

/** "Ask Lumen" in quick settings: the overlay, listening. */
class LumenTileService : TileService() {
    override fun onStartListening() {
        qsTile?.apply { state = Tile.STATE_INACTIVE; label = "Ask Lumen"; updateTile() }
    }

    override fun onClick() {
        val open = {
            if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(overlayPending(this, OverlayActivity.MODE_VOICE, 70))
            else @Suppress("DEPRECATION") startActivityAndCollapse(overlayIntent(this, OverlayActivity.MODE_VOICE))
        }
        val allowed = runCatching { runBlocking { (application as NeuralDeckApp).settings.flow.first().lockScreenAssist } }.getOrDefault(true)
        if (isLocked && !allowed) unlockAndRun { open() } else open()
    }
}

/** The home-screen bar: "Ask Lumen" opens the keyboard, the mic listens, the waveform starts Live. */
class LumenWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        for (id in ids) manager.updateAppWidget(id, views(context))
    }

    companion object {
        fun views(ctx: Context) = RemoteViews(ctx.packageName, R.layout.widget_ask).apply {
            setOnClickPendingIntent(R.id.widget_ask, overlayPending(ctx, OverlayActivity.MODE_TYPE, 71))
            setOnClickPendingIntent(R.id.widget_mic, overlayPending(ctx, OverlayActivity.MODE_VOICE, 72))
            setOnClickPendingIntent(R.id.widget_live, overlayPending(ctx, OverlayActivity.MODE_LIVE, 73))
        }
    }
}
