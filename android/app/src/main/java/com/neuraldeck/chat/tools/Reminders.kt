package com.neuraldeck.chat.tools

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import java.io.File

/**
 * The reminders still to fire, kept in a file: an alarm lives only in the
 * alarm table, which a reboot empties, so BootReceiver arms them again.
 */
object ReminderStore {
    @Serializable
    data class Reminder(val id: Int, val at: Long, val message: String)

    private val json = Json { ignoreUnknownKeys = true }
    private fun file(c: Context) = File(c.filesDir, "reminders.json")

    @Synchronized
    fun list(c: Context): List<Reminder> =
        runCatching { json.decodeFromString<List<Reminder>>(file(c).readText()) }.getOrDefault(emptyList())

    @Synchronized
    fun add(c: Context, r: Reminder) = save(c, list(c).filter { it.id != r.id } + r)

    @Synchronized
    fun remove(c: Context, id: Int) = save(c, list(c).filter { it.id != id })

    private fun save(c: Context, l: List<Reminder>) { runCatching { file(c).writeText(json.encodeToString(l)) } }

    /**
     * Schedules the notification on the minute. Without the exact-alarm grant
     * Android may stretch a window for a background app by many minutes, so a
     * windowed alarm is only the fallback.
     */
    fun arm(c: Context, r: Reminder) {
        val pi = PendingIntent.getBroadcast(c, r.id, Intent(c, ReminderReceiver::class.java).putExtra("message", r.message).putExtra("id", r.id),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val am = c.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val at = maxOf(r.at, System.currentTimeMillis() + 1_000)
        val exact = android.os.Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()
        if (exact) runCatching { am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi); return }
        am.setWindow(AlarmManager.RTC_WAKEUP, at, 60_000, pi)
    }
}

/** After a reboot: arm what is still ahead, and post at once what came due while the phone was off. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val now = System.currentTimeMillis()
        for (r in ReminderStore.list(context)) {
            if (r.at < now - 7 * 86_400_000L) { ReminderStore.remove(context, r.id); continue }   // a week stale: let it go
            ReminderStore.arm(context, r)
        }
    }
}
