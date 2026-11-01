package com.neuraldeck.chat.tools

import android.Manifest
import android.content.ContentUris
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.CalendarContract
import android.provider.ContactsContract
import androidx.core.content.ContextCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/** list_calendar_events: read the device calendars for a date range. */
class CalendarListTool : Tool() {
    override val name = "list_calendar_events"
    override val description = "List events from the device's calendars between two dates (device timezone). Defaults to today through the next 7 days."
    override val parameters = schema(
        str("from", "Start date or date-time, ISO 8601 (e.g. 2025-03-14 or 2025-03-14T08:00); default today"),
        str("to", "End date or date-time, ISO 8601; default 7 days after from"),
        int("max", "Maximum events to return (default 25)"),
    )
    override val group = "Calendar & contacts"
    override val permissions = listOf(Manifest.permission.READ_CALENDAR)

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.IO) {
        val c = ctx.app
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED)
            return@withContext ToolResult.error("Calendar permission was not granted")
        val zone = ZoneId.systemDefault()
        val from = args.string("from")?.let { ReminderTool.parseLocal(it) ?: LocalDate.parse(it).atStartOfDay(zone) } ?: LocalDate.now().atStartOfDay(zone)
        val to = args.string("to")?.let { ReminderTool.parseLocal(it) ?: LocalDate.parse(it).plusDays(1).atStartOfDay(zone) } ?: from.plusDays(7)
        val max = (args.int("max") ?: 25).coerceIn(1, 100)
        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().let {
            ContentUris.appendId(it, from.toInstant().toEpochMilli()); ContentUris.appendId(it, to.toInstant().toEpochMilli()); it.build()
        }
        val cols = arrayOf(CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN, CalendarContract.Instances.END,
            CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION, CalendarContract.Instances.CALENDAR_DISPLAY_NAME,
            CalendarContract.Instances.DESCRIPTION)
        val fmt = DateTimeFormatter.ofPattern("EEE d MMM HH:mm", Locale.getDefault())
        val out = ArrayList<String>()
        c.contentResolver.query(uri, cols, null, null, "${CalendarContract.Instances.BEGIN} ASC")?.use { cur ->
            while (cur.moveToNext() && out.size < max) {
                val title = cur.getString(0) ?: "(untitled)"
                val b = ZonedDateTime.ofInstant(java.time.Instant.ofEpochMilli(cur.getLong(1)), zone)
                val e = ZonedDateTime.ofInstant(java.time.Instant.ofEpochMilli(cur.getLong(2)), zone)
                val allDay = cur.getInt(3) == 1
                val time = if (allDay) b.format(DateTimeFormatter.ofPattern("EEE d MMM", Locale.getDefault())) + " (all day)" else "${b.format(fmt)} – ${e.format(DateTimeFormatter.ofPattern("HH:mm"))}"
                val loc = cur.getString(4)?.takeIf { it.isNotBlank() }?.let { " @ $it" } ?: ""
                val desc = cur.getString(6)?.takeIf { it.isNotBlank() }?.let { "\n    ${it.take(200).replace('\n', ' ')}" } ?: ""
                out.add("- $time: $title$loc [${cur.getString(5)}]$desc")
            }
        }
        if (out.isEmpty()) ToolResult("No events between ${from.format(fmt)} and ${to.format(fmt)}")
        else ToolResult("Events ${from.format(fmt)} – ${to.format(fmt)}:\n" + out.joinToString("\n"))
    }
}

/** create_calendar_event: opens the calendar app's editor pre-filled; the user saves. */
class CalendarCreateTool : Tool() {
    override val name = "create_calendar_event"
    override val description = "Create a calendar event: opens the calendar app with the event filled in for the user to save."
    override val parameters = schema(
        str("title", "Event title"),
        str("start", "Start date-time, ISO 8601 local (e.g. 2025-03-14T09:30), or a date for an all-day event"),
        str("end", "End date-time; default one hour after start"),
        str("location", "Where"), str("description", "Notes"),
        required = listOf("title", "start"),
    )
    override val group = "Calendar & contacts"

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val title = args.string("title") ?: return ToolResult.error("title is required")
        val startS = args.string("start") ?: return ToolResult.error("start is required")
        val allDay = !startS.contains('T') && !startS.contains(' ')
        val start = ReminderTool.parseLocal(startS) ?: return ToolResult.error("Could not parse start \"$startS\"")
        val end = args.string("end")?.let { ReminderTool.parseLocal(it) } ?: if (allDay) start.plusDays(1) else start.plusHours(1)
        val intent = Intent(Intent.ACTION_INSERT).setData(CalendarContract.Events.CONTENT_URI)
            .putExtra(CalendarContract.Events.TITLE, title)
            .putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME, start.toInstant().toEpochMilli())
            .putExtra(CalendarContract.EXTRA_EVENT_END_TIME, end.toInstant().toEpochMilli())
            .putExtra(CalendarContract.EXTRA_EVENT_ALL_DAY, allDay)
        args.string("location")?.let { intent.putExtra(CalendarContract.Events.EVENT_LOCATION, it) }
        args.string("description")?.let { intent.putExtra(CalendarContract.Events.DESCRIPTION, it) }
        return try {
            ctx.app.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            ToolResult("Calendar opened with \"$title\" on ${start.format(DateTimeFormatter.ofPattern("EEE d MMM yyyy HH:mm", Locale.getDefault()))}; the user saves it")
        } catch (e: Exception) { ToolResult.error("No calendar app is available") }
    }
}

/** search_contacts: names, phone numbers and emails from the device address book. */
class ContactsSearchTool : Tool() {
    override val name = "search_contacts"
    override val description = "Search the device's contacts by name (or part of one) and return matching names with phone numbers and email addresses."
    override val parameters = schema(str("query", "Name or partial name"), int("max", "Maximum contacts (default 10)"), required = listOf("query"))
    override val group = "Calendar & contacts"
    override val permissions = listOf(Manifest.permission.READ_CONTACTS)

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.IO) {
        val c = ctx.app
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED)
            return@withContext ToolResult.error("Contacts permission was not granted")
        val q = args.string("query") ?: return@withContext ToolResult.error("query is required")
        val max = (args.int("max") ?: 10).coerceIn(1, 50)
        val cr = c.contentResolver
        val ids = LinkedHashMap<Long, String>()
        cr.query(ContactsContract.Contacts.CONTENT_FILTER_URI.buildUpon().appendPath(q).build(),
            arrayOf(ContactsContract.Contacts._ID, ContactsContract.Contacts.DISPLAY_NAME_PRIMARY), null, null,
            "${ContactsContract.Contacts.DISPLAY_NAME_PRIMARY} ASC")?.use { cur ->
            while (cur.moveToNext() && ids.size < max) ids[cur.getLong(0)] = cur.getString(1) ?: "(no name)"
        }
        if (ids.isEmpty()) return@withContext ToolResult("No contacts match \"$q\"")
        val out = StringBuilder()
        for ((id, name) in ids) {
            out.append("- ").append(name)
            val phones = ArrayList<String>()
            cr.query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI, arrayOf(ContactsContract.CommonDataKinds.Phone.NUMBER, ContactsContract.CommonDataKinds.Phone.TYPE),
                "${ContactsContract.CommonDataKinds.Phone.CONTACT_ID} = ?", arrayOf(id.toString()), null)?.use { p ->
                while (p.moveToNext()) phones.add("${p.getString(0)} (${ContactsContract.CommonDataKinds.Phone.getTypeLabel(c.resources, p.getInt(1), "")})")
            }
            val emails = ArrayList<String>()
            cr.query(ContactsContract.CommonDataKinds.Email.CONTENT_URI, arrayOf(ContactsContract.CommonDataKinds.Email.ADDRESS),
                "${ContactsContract.CommonDataKinds.Email.CONTACT_ID} = ?", arrayOf(id.toString()), null)?.use { e ->
                while (e.moveToNext()) emails.add(e.getString(0))
            }
            if (phones.isNotEmpty()) out.append("\n    phone: ").append(phones.joinToString(", "))
            if (emails.isNotEmpty()) out.append("\n    email: ").append(emails.joinToString(", "))
            out.append('\n')
        }
        ToolResult(out.toString().trim())
    }
}
