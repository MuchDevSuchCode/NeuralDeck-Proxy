package com.neuraldeck.chat.tools

import android.Manifest
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull
import androidx.core.app.NotificationManagerCompat
import java.time.LocalTime
import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.location.Geocoder
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.provider.AlarmClock
import android.provider.Settings as AndroidSettings
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.neuraldeck.chat.R
import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.coroutines.resume

private fun Context.launch(intent: Intent): Boolean = try {
    startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); true
} catch (e: Exception) { false }

/** get_device_status: what the phone is, and how it is doing. */
class DeviceInfoTool : Tool() {
    override val name = "get_device_status"
    override val description = "The device this assistant runs on: model, Android version, locale, timezone, battery level and charging state, network type."
    override val parameters = schema()
    override val group = "Device"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val c = ctx.app
        val bm = c.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
        val level = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        val charging = bm.isCharging
        val cm = c.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val caps = cm.activeNetwork?.let { cm.getNetworkCapabilities(it) }
        val net = when {
            caps == null -> "offline"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "mobile data"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            else -> "connected"
        }
        return ToolResult(
            "Device: ${Build.MANUFACTURER} ${Build.MODEL}\nAndroid ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})\n" +
                "Locale: ${Locale.getDefault().toLanguageTag()}\nTimezone: ${ZoneId.systemDefault().id}\n" +
                "Battery: $level%${if (charging) ", charging" else ""}\nNetwork: $net\n" +
                "Local time: ${DateTimeTool.brief()}")
    }
}

/** get_location: last known or a fresh fix, reverse-geocoded when possible. */
class LocationTool : Tool() {
    override val name = "get_location"
    override val description = "The device's current location: latitude, longitude, accuracy and, when available, the nearest address or city."
    override val parameters = schema()
    override val group = "Device"
    override val permissions = listOf(Manifest.permission.ACCESS_COARSE_LOCATION, Manifest.permission.ACCESS_FINE_LOCATION)
    override val anyPermission = true

    @Suppress("MissingPermission")
    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val c = ctx.app
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED)
            return ToolResult.error("Location permission was not granted")
        val l = com.neuraldeck.chat.util.currentLocation(c) ?: return ToolResult.error("No location fix is available; is location turned on?")
        val sb = StringBuilder("Latitude ${"%.5f".format(l.latitude)}, longitude ${"%.5f".format(l.longitude)}")
        if (l.hasAccuracy()) sb.append(" (±${l.accuracy.toInt()} m)")
        sb.append(", from ${l.provider}, ${((System.currentTimeMillis() - l.time) / 1000)} s ago")
        val addr = withContext(Dispatchers.IO) {
            runCatching {
                @Suppress("DEPRECATION")
                Geocoder(c, Locale.getDefault()).getFromLocation(l.latitude, l.longitude, 1)?.firstOrNull()
            }.getOrNull()
        }
        if (addr != null) {
            val line = (0..addr.maxAddressLineIndex).map { addr.getAddressLine(it) }.joinToString(", ")
            sb.append("\nNear: ").append(line.ifBlank { listOfNotNull(addr.locality, addr.adminArea, addr.countryName).joinToString(", ") })
        }
        return ToolResult(sb.toString())
    }
}

/** open_url: hand a link to the browser (or the app that owns it). */
class OpenUrlTool : Tool() {
    override val name = "open_url"
    override val description = "Open a URL on the device in the browser or the app that handles it (web pages, maps, YouTube, app deep links)."
    override val parameters = schema(str("url", "The URL to open"), required = listOf("url"))
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        var url = args.string("url") ?: return ToolResult.error("url is required")
        if (!url.contains("://")) url = "https://$url"
        return if (ctx.app.launch(Intent(Intent.ACTION_VIEW, Uri.parse(url)))) ToolResult("Opened $url") else ToolResult.error("Nothing on the device can open $url")
    }
}

/** open_app: launch an installed app by name. */
class OpenAppTool : Tool() {
    override val name = "open_app"
    override val description = "Launch an installed app by its name (e.g. \"Spotify\", \"Camera\", \"Settings\"). Returns the apps that matched when the name is ambiguous."
    override val parameters = schema(str("name", "The app's name as shown on the launcher, or its package name"), required = listOf("name"))
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val q = args.string("name") ?: return ToolResult.error("name is required")
        val pm = ctx.app.packageManager
        if (q == "settings" || q.equals("Settings", true)) {
            return if (ctx.app.launch(Intent(AndroidSettings.ACTION_SETTINGS))) ToolResult("Opened Settings") else ToolResult.error("Could not open Settings")
        }
        pm.getLaunchIntentForPackage(q)?.let { return if (ctx.app.launch(it)) ToolResult("Opened $q") else ToolResult.error("Could not launch $q") }
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = pm.queryIntentActivities(launcher, 0).map { it.loadLabel(pm).toString() to it.activityInfo.packageName }.distinctBy { it.second }
        val exact = apps.filter { it.first.equals(q, true) }
        val partial = if (exact.isNotEmpty()) exact else apps.filter { it.first.contains(q, true) }
        return when {
            partial.isEmpty() -> ToolResult.error("No installed app matches \"$q\". Installed: ${apps.map { it.first }.sorted().joinToString(", ")}")
            partial.size == 1 || exact.size == 1 -> {
                val (label, pkg) = partial.first()
                val intent = pm.getLaunchIntentForPackage(pkg) ?: return ToolResult.error("$label has no launcher activity")
                if (ctx.app.launch(intent)) ToolResult("Opened $label") else ToolResult.error("Could not launch $label")
            }
            else -> ToolResult("Several apps match: ${partial.joinToString("; ") { "${it.first} (${it.second})" }}. Call again with the exact name or package.")
        }
    }
}

/** open_map: show a place or directions in the maps app. */
class OpenMapTool : Tool() {
    override val name = "open_map"
    override val description = "Show a place on the map, or start navigation to it, in the device's maps app."
    override val parameters = schema(
        str("query", "A place name or address to show"),
        bool("navigate", "true to start turn-by-turn directions to the place instead of showing it"),
        str("mode", "Travel mode for directions", listOf("driving", "walking", "bicycling", "transit")),
        required = listOf("query"),
    )
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val q = args.string("query") ?: return ToolResult.error("query is required")
        val nav = args.bool("navigate") ?: false
        val uri = if (nav) {
            val mode = when (args.string("mode")) { "walking" -> "w"; "bicycling" -> "b"; "transit" -> "r"; else -> "d" }
            Uri.parse("google.navigation:q=${Uri.encode(q)}&mode=$mode")
        } else Uri.parse("geo:0,0?q=${Uri.encode(q)}")
        val ok = ctx.app.launch(Intent(Intent.ACTION_VIEW, uri)) ||
            ctx.app.launch(Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/maps/${if (nav) "dir/?api=1&destination=" else "search/?api=1&query="}${Uri.encode(q)}")))
        return if (ok) ToolResult(if (nav) "Started navigation to $q" else "Showing $q on the map") else ToolResult.error("No maps app is available")
    }
}

/** set_alarm: the clock app's alarm, no confirmation screen. */
class SetAlarmTool : Tool() {
    override val name = "set_alarm"
    override val description = "Set an alarm in the clock app at a given time of day, optionally on specific weekdays."
    override val parameters = schema(
        int("hour", "Hour, 0-23"), int("minute", "Minute, 0-59"),
        str("message", "Label for the alarm"),
        strList("days", "Weekdays to repeat on, e.g. [\"monday\", \"friday\"]; omit for a one-time alarm"),
        required = listOf("hour", "minute"),
    )
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val h = args.int("hour") ?: return ToolResult.error("hour is required")
        val m = args.int("minute") ?: 0
        if (h !in 0..23 || m !in 0..59) return ToolResult.error("hour must be 0-23 and minute 0-59")
        val intent = Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, h).putExtra(AlarmClock.EXTRA_MINUTES, m).putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        args.string("message")?.let { intent.putExtra(AlarmClock.EXTRA_MESSAGE, it) }
        val days = args.stringList("days").mapNotNull { dayNumber(it) }
        if (days.isNotEmpty()) intent.putIntegerArrayListExtra(AlarmClock.EXTRA_DAYS, ArrayList(days))
        return if (ctx.app.launch(intent)) ToolResult("Alarm set for ${"%02d:%02d".format(h, m)}${if (days.isNotEmpty()) " on ${args.stringList("days").joinToString(", ")}" else ""}")
        else ToolResult.error("No clock app accepts alarms on this device")
    }

    private fun dayNumber(s: String): Int? = when (s.trim().lowercase().take(3)) {
        "sun" -> java.util.Calendar.SUNDAY; "mon" -> java.util.Calendar.MONDAY; "tue" -> java.util.Calendar.TUESDAY
        "wed" -> java.util.Calendar.WEDNESDAY; "thu" -> java.util.Calendar.THURSDAY; "fri" -> java.util.Calendar.FRIDAY
        "sat" -> java.util.Calendar.SATURDAY; else -> null
    }
}

/** set_timer: a countdown in the clock app. */
class SetTimerTool : Tool() {
    override val name = "set_timer"
    override val description = "Start a countdown timer in the clock app."
    override val parameters = schema(int("seconds", "Timer length in seconds"), str("message", "Label for the timer"), required = listOf("seconds"))
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val secs = args.int("seconds") ?: return ToolResult.error("seconds is required")
        if (secs <= 0 || secs > 24 * 3600) return ToolResult.error("seconds must be between 1 and 86400")
        val intent = Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, secs).putExtra(AlarmClock.EXTRA_SKIP_UI, true)
        args.string("message")?.let { intent.putExtra(AlarmClock.EXTRA_MESSAGE, it) }
        return if (ctx.app.launch(intent)) ToolResult("Timer started for ${humanSecs(secs)}") else ToolResult.error("No clock app accepts timers on this device")
    }

    private fun humanSecs(s: Int): String = buildString {
        if (s >= 3600) append("${s / 3600} h "); if (s % 3600 >= 60) append("${s % 3600 / 60} min "); if (s % 60 != 0) append("${s % 60} s")
    }.trim()
}

/** schedule_reminder: a notification from this app at a given time. */
class ReminderTool : Tool() {
    override val name = "schedule_reminder"
    override val description = "Schedule a reminder notification from this app (device timezone). Use for \"remind me to … at …\" and \"remind me in …\"."
    override val parameters = schema(
        str("when", "When to remind: ISO 8601 local (2025-03-14T09:30), a time of day (19:15 or 7:15 pm, meaning today, or tomorrow if that has passed), or a duration from now (\"in 5 minutes\", \"2 hours\")"),
        num("in_minutes", "Minutes from now, as an alternative to when"),
        str("message", "What to remind about"),
        required = listOf("message"),
    )
    override val group = "Device"
    override val permissions: List<String> get() = if (Build.VERSION.SDK_INT >= 33) listOf(Manifest.permission.POST_NOTIFICATIONS) else emptyList()

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val msg = args.string("message") ?: return ToolResult.error("message is required")
        val now = ZonedDateTime.now()
        val minutes = args["in_minutes"]?.let { (it as? JsonPrimitive)?.doubleOrNull }
        val whenS = args.string("when")
        val at = when {
            minutes != null -> now.plusSeconds((minutes * 60).toLong())
            whenS != null -> parseWhen(whenS, now) ?: return ToolResult.error("Could not read \"$whenS\". Give when as ISO 8601 like 2025-03-14T09:30, a time like 19:15, or a duration like \"in 5 minutes\" (or in_minutes). It is now ${DateTimeTool.now()}.")
            else -> return ToolResult.error("when or in_minutes is required. It is now ${DateTimeTool.now()}.")
        }
        val millis = at.toInstant().toEpochMilli()
        if (millis < System.currentTimeMillis() + 5_000) return ToolResult.error("That time is in the past; it is now ${DateTimeTool.now()}.")
        val c = ctx.app
        if (!NotificationManagerCompat.from(c).areNotificationsEnabled())
            return ToolResult.error("Notifications are turned off for Lumen, so a reminder could not be shown. Tell the user to turn them on under Android Settings → Apps → Lumen → Notifications, then try again.")
        ReminderReceiver.ensureChannel(c)
        val id = (millis / 1000).toInt() xor msg.hashCode()
        val r = ReminderStore.Reminder(id, millis, msg)
        ReminderStore.add(c, r)   // kept on disk, so BootReceiver can arm it again after a restart
        ReminderStore.arm(c, r)
        return ToolResult("Reminder set for ${at.format(DateTimeFormatter.ofPattern("EEE d MMM yyyy HH:mm", Locale.getDefault()))}: $msg")
    }

    companion object {
        private val DURATION = Regex("""(?i)^(?:in\s+)?\+?(\d+(?:\.\d+)?)\s*(min(?:ute)?s?|m|h(?:ou)?rs?|h|d(?:ay)?s?)$""")
        private val CLOCK = Regex("""(?i)^(?:(today|tomorrow)\s+)?(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$""")

        /** ISO 8601, a date, a time of day (today, else tomorrow), or a duration from now. */
        fun parseWhen(s: String, now: ZonedDateTime): ZonedDateTime? {
            val t = s.trim()
            parseLocal(t)?.let { return it }
            DURATION.matchEntire(t)?.let { m ->
                val n = m.groupValues[1].toDouble()
                val unit = m.groupValues[2].lowercase()
                val seconds = when {
                    unit.startsWith("m") -> n * 60
                    unit.startsWith("h") -> n * 3600
                    else -> n * 86400
                }
                return now.plusSeconds(seconds.toLong())
            }
            CLOCK.matchEntire(t)?.let { m ->
                var hour = m.groupValues[2].toInt()
                val minute = m.groupValues[3].ifEmpty { "0" }.toInt()
                val ampm = m.groupValues[4].lowercase()
                if (ampm == "pm" && hour < 12) hour += 12
                if (ampm == "am" && hour == 12) hour = 0
                if (hour > 23 || minute > 59) return null
                var at = now.with(LocalTime.of(hour, minute))
                if (m.groupValues[1].equals("tomorrow", ignoreCase = true) || (m.groupValues[1].isEmpty() && !at.isAfter(now))) at = at.plusDays(1)
                return at
            }
            return null
        }

        fun parseLocal(s: String): ZonedDateTime? {
            val t = s.trim()
            runCatching { return ZonedDateTime.parse(t) }
            runCatching { return LocalDateTime.parse(t).atZone(ZoneId.systemDefault()) }
            runCatching { return LocalDateTime.parse(t.replace(' ', 'T')).atZone(ZoneId.systemDefault()) }
            runCatching { return java.time.LocalDate.parse(t).atTime(9, 0).atZone(ZoneId.systemDefault()) }
            return null
        }
    }
}

class ReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        ensureChannel(context)
        val id = intent.getIntExtra("id", 1)
        val msg = intent.getStringExtra("message") ?: "Reminder"
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        when (intent.action) {
            ACTION_DISMISS -> { nm.cancel(id); return }
            ACTION_SNOOZE -> {
                // the same reminder, SNOOZE_MINUTES on; kept on disk like any other so a reboot does not lose it
                nm.cancel(id)
                val r = ReminderStore.Reminder(id, System.currentTimeMillis() + SNOOZE_MINUTES * 60_000L, msg)
                ReminderStore.add(context, r)
                ReminderStore.arm(context, r)
                return
            }
        }
        ReminderStore.remove(context, id)
        val open = PendingIntent.getActivity(context, 0, context.packageManager.getLaunchIntentForPackage(context.packageName),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        fun action(a: String, code: Int) = PendingIntent.getBroadcast(context, id * 4 + code,
            Intent(context, ReminderReceiver::class.java).setAction(a).putExtra("id", id).putExtra("message", msg),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        val n = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_launcher_foreground).setContentTitle("Reminder").setContentText(msg)
            .setStyle(NotificationCompat.BigTextStyle().bigText(msg)).setContentIntent(open).setAutoCancel(true)
            .setCategory(NotificationCompat.CATEGORY_REMINDER)
            .addAction(0, "Snooze $SNOOZE_MINUTES min", action(ACTION_SNOOZE, 1))
            .addAction(0, "Dismiss", action(ACTION_DISMISS, 2))
            .setPriority(NotificationCompat.PRIORITY_HIGH).build()
        if (Build.VERSION.SDK_INT < 33 || ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) {
            nm.notify(id, n)
        }
    }

    companion object {
        const val CHANNEL = "reminders"
        const val ACTION_SNOOZE = "com.neuraldeck.chat.REMINDER_SNOOZE"
        const val ACTION_DISMISS = "com.neuraldeck.chat.REMINDER_DISMISS"
        const val SNOOZE_MINUTES = 10
        fun ensureChannel(c: Context) {
            val nm = c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (nm.getNotificationChannel(CHANNEL) == null)
                nm.createNotificationChannel(NotificationChannel(CHANNEL, "Reminders", NotificationManager.IMPORTANCE_HIGH))
        }
    }
}

/** copy_to_clipboard / read_clipboard */
class ClipboardWriteTool : Tool() {
    override val name = "copy_to_clipboard"
    override val description = "Put text on the device clipboard."
    override val parameters = schema(str("text", "The text to copy"), required = listOf("text"))
    override val group = "Device"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.Main) {
        val text = args.string("text") ?: return@withContext ToolResult.error("text is required")
        (ctx.app.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(ClipData.newPlainText("NeuralDeck", text))
        ToolResult("Copied ${text.length} characters to the clipboard")
    }
}

class ClipboardReadTool : Tool() {
    override val name = "read_clipboard"
    override val description = "Read the text currently on the device clipboard."
    override val parameters = schema()
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.Main) {
        val cm = ctx.app.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val text = cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(ctx.app)?.toString()
        if (text.isNullOrEmpty()) ToolResult("The clipboard is empty") else ToolResult(clip(text, 20_000))
    }
}

/** flashlight */
class FlashlightTool : Tool() {
    override val name = "set_flashlight"
    override val description = "Turn the device's flashlight (camera torch) on or off."
    override val parameters = schema(bool("on", "true for on, false for off"), required = listOf("on"))
    override val group = "Device"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val on = args.bool("on") ?: return ToolResult.error("on is required")
        val cm = ctx.app.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val id = cm.cameraIdList.firstOrNull { cm.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true }
            ?: return ToolResult.error("This device has no flashlight")
        return try { cm.setTorchMode(id, on); ToolResult("Flashlight ${if (on) "on" else "off"}") }
        catch (e: Exception) { ToolResult.error("Could not switch the flashlight: ${e.message}") }
    }
}

/** dial_phone / compose_sms / compose_email: open the right app with everything filled in; the user sends. */
class DialTool : Tool() {
    override val name = "dial_phone"
    override val description = "Open the phone dialer with a number filled in; the user places the call."
    override val parameters = schema(str("number", "The phone number"), required = listOf("number"))
    override val group = "Communication"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val n = args.string("number") ?: return ToolResult.error("number is required")
        return if (ctx.app.launch(Intent(Intent.ACTION_DIAL, Uri.parse("tel:${Uri.encode(n)}")))) ToolResult("Dialer opened with $n") else ToolResult.error("No dialer app")
    }
}

class ComposeSmsTool : Tool() {
    override val name = "compose_sms"
    override val description = "Open the messaging app with a text message drafted to a number; the user reviews and sends it."
    override val parameters = schema(str("to", "Recipient phone number"), str("body", "The message text"), required = listOf("to", "body"))
    override val group = "Communication"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val to = args.string("to") ?: return ToolResult.error("to is required")
        val body = args.string("body") ?: ""
        val intent = Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:${Uri.encode(to)}")).putExtra("sms_body", body)
        return if (ctx.app.launch(intent)) ToolResult("Message to $to drafted; the user can send it") else ToolResult.error("No messaging app")
    }
}

class ComposeEmailTool : Tool() {
    override val name = "compose_email"
    override val description = "Open the email app with a message drafted; the user reviews and sends it."
    override val parameters = schema(
        strList("to", "Recipient addresses"), str("subject", "Subject line"), str("body", "Message body"),
        required = listOf("to"),
    )
    override val group = "Communication"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val to = args.stringList("to")
        if (to.isEmpty()) return ToolResult.error("to is required")
        val intent = Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:")).putExtra(Intent.EXTRA_EMAIL, to.toTypedArray())
        args.string("subject")?.let { intent.putExtra(Intent.EXTRA_SUBJECT, it) }
        args.string("body")?.let { intent.putExtra(Intent.EXTRA_TEXT, it) }
        return if (ctx.app.launch(intent)) ToolResult("Email to ${to.joinToString()} drafted; the user can send it") else ToolResult.error("No email app")
    }
}

/** share_text: the Android share sheet. */
class ShareTool : Tool() {
    override val name = "share_text"
    override val description = "Open the Android share sheet with some text so the user can send it to any app."
    override val parameters = schema(str("text", "The text to share"), str("title", "Optional title"), required = listOf("text"))
    override val group = "Communication"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val text = args.string("text") ?: return ToolResult.error("text is required")
        val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text)
        args.string("title")?.let { send.putExtra(Intent.EXTRA_SUBJECT, it) }
        return if (ctx.app.launch(Intent.createChooser(send, "Share"))) ToolResult("Share sheet opened") else ToolResult.error("Could not open the share sheet")
    }
}
