package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.time.DayOfWeek
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale
import kotlin.math.abs
import kotlin.math.pow

/** get_current_datetime: the device clock, optionally in another zone. */
class DateTimeTool : Tool() {
    override val name = "get_current_datetime"
    override val description = "Get the current date, time, weekday and timezone. Optionally convert to another IANA timezone (e.g. Europe/Paris)."
    override val parameters = schema(str("timezone", "IANA timezone name; defaults to the device's zone"))
    override val group = "Utilities"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val zone = try { args.string("timezone")?.let { ZoneId.of(it) } ?: ZoneId.systemDefault() }
        catch (e: Exception) { return ToolResult.error("Unknown timezone: ${args.string("timezone")}") }
        val now = ZonedDateTime.now(zone)
        return ToolResult(describe(now))
    }

    companion object {
        fun describe(now: ZonedDateTime): String {
            val fmt = DateTimeFormatter.ofPattern("EEEE, d MMMM yyyy HH:mm:ss (zzz, 'UTC'xxx)", Locale.getDefault())
            return "${now.format(fmt)}\nISO 8601: ${now.format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)}\nTimezone: ${now.zone.id}\nUnix time: ${now.toEpochSecond()}" +
                "\nWeek ${now.get(java.time.temporal.IsoFields.WEEK_OF_WEEK_BASED_YEAR)}, day ${now.dayOfYear} of the year"
        }

        /**
         * Short form for the system message: the date only. The system message is
         * the first thing in the prompt, so anything in it that changes (a clock)
         * invalidates llama.cpp's cached prefix and makes the server re-read the
         * whole conversation on every message. The date changes once a day; the
         * time comes from the get_current_datetime tool.
         */
        fun brief(): String {
            val now = ZonedDateTime.now()
            return now.format(DateTimeFormatter.ofPattern("EEEE d MMMM yyyy (zzz)", Locale.getDefault()))
        }

        /** The date and the time of day, for a tool telling the model what "now" is. */
        fun now(): String = ZonedDateTime.now().format(DateTimeFormatter.ofPattern("EEEE d MMMM yyyy HH:mm (zzz)", Locale.getDefault()))
    }
}

/** calculate: a safe arithmetic evaluator; no code execution. */
class CalculateTool : Tool() {
    override val name = "calculate"
    override val description = "Evaluate a mathematical expression exactly: + - * / % ^ (power), parentheses, factorial (!), constants pi and e, functions sqrt, cbrt, abs, floor, ceil, round, exp, ln, log (base 10), log2, sin, cos, tan, asin, acos, atan, sinh, cosh, tanh, min, max. Trigonometry uses radians; use deg(x) to convert degrees to radians."
    override val parameters = schema(str("expression", "The expression, e.g. (3.5 * 2^10) / sqrt(144)"), required = listOf("expression"))
    override val group = "Utilities"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val expr = args.string("expression") ?: return ToolResult.error("expression is required")
        return try {
            val v = Calculator(expr).evaluate()
            ToolResult("$expr = ${Calculator.format(v)}")
        } catch (e: Exception) {
            ToolResult.error("Could not evaluate \"$expr\": ${e.message}")
        }
    }
}

/** Recursive-descent parser for calculator expressions. */
class Calculator(private val src: String) {
    private var i = 0

    fun evaluate(): Double {
        val v = expr()
        skipWs()
        if (i < src.length) throw IllegalArgumentException("unexpected '${src[i]}' at position ${i + 1}")
        return v
    }

    private fun skipWs() { while (i < src.length && src[i].isWhitespace()) i++ }
    private fun peek(): Char? { skipWs(); return src.getOrNull(i) }
    private fun eat(c: Char): Boolean { if (peek() == c) { i++; return true }; return false }

    private fun expr(): Double {
        var v = term()
        while (true) {
            when {
                eat('+') -> v += term()
                eat('-') -> v -= term()
                else -> return v
            }
        }
    }

    private fun term(): Double {
        var v = unary()
        while (true) {
            when {
                eat('*') || eat('×') -> v *= unary()
                eat('/') || eat('÷') -> v /= unary()
                eat('%') -> v %= unary()
                else -> return v
            }
        }
    }

    private fun unary(): Double {
        if (eat('-')) return -unary()
        if (eat('+')) return unary()
        return power()
    }

    private fun power(): Double {
        val base = postfix()
        if (eat('^')) return base.pow(unary())   // right-associative
        return base
    }

    private fun postfix(): Double {
        var v = atom()
        while (eat('!')) {
            if (v < 0 || v != Math.floor(v) || v > 170) throw IllegalArgumentException("factorial needs a non-negative integer up to 170")
            var f = 1.0; var k = 2.0; while (k <= v) { f *= k; k++ }
            v = f
        }
        return v
    }

    private fun atom(): Double {
        val c = peek() ?: throw IllegalArgumentException("unexpected end of expression")
        if (c == '(') { i++; val v = expr(); if (!eat(')')) throw IllegalArgumentException("missing ')'"); return v }
        if (c.isDigit() || c == '.') {
            val start = i
            while (i < src.length && (src[i].isDigit() || src[i] == '.' || src[i] == '_' ||
                    ((src[i] == 'e' || src[i] == 'E') && i + 1 < src.length && (src[i + 1].isDigit() || src[i + 1] == '-' || src[i + 1] == '+') && src.substring(start, i).any { it.isDigit() }))) {
                if (src[i] == 'e' || src[i] == 'E') { i++; if (src[i] == '-' || src[i] == '+') i++ } else i++
            }
            return src.substring(start, i).replace("_", "").toDoubleOrNull() ?: throw IllegalArgumentException("bad number '${src.substring(start, i)}'")
        }
        if (c.isLetter()) {
            val start = i
            while (i < src.length && (src[i].isLetterOrDigit() || src[i] == '_')) i++
            val id = src.substring(start, i).lowercase()
            if (eat('(')) {
                val argv = ArrayList<Double>()
                if (!eat(')')) {
                    do { argv.add(expr()) } while (eat(','))
                    if (!eat(')')) throw IllegalArgumentException("missing ')' after $id(")
                }
                return call(id, argv)
            }
            return when (id) {
                "pi", "π" -> Math.PI
                "e" -> Math.E
                "tau" -> 2 * Math.PI
                else -> throw IllegalArgumentException("unknown name '$id'")
            }
        }
        throw IllegalArgumentException("unexpected '$c' at position ${i + 1}")
    }

    private fun call(f: String, a: List<Double>): Double {
        fun one(): Double = a.singleOrNull() ?: throw IllegalArgumentException("$f takes one argument")
        return when (f) {
            "sqrt" -> Math.sqrt(one()); "cbrt" -> Math.cbrt(one()); "abs" -> abs(one())
            "floor" -> Math.floor(one()); "ceil" -> Math.ceil(one()); "round" -> Math.round(one()).toDouble()
            "exp" -> Math.exp(one()); "ln" -> Math.log(one()); "log", "log10" -> Math.log10(one()); "log2" -> Math.log(one()) / Math.log(2.0)
            "sin" -> Math.sin(one()); "cos" -> Math.cos(one()); "tan" -> Math.tan(one())
            "asin" -> Math.asin(one()); "acos" -> Math.acos(one()); "atan" -> Math.atan(one())
            "sinh" -> Math.sinh(one()); "cosh" -> Math.cosh(one()); "tanh" -> Math.tanh(one())
            "deg", "rad" -> Math.toRadians(one()); "todeg" -> Math.toDegrees(one())
            "min" -> a.minOrNull() ?: throw IllegalArgumentException("min needs arguments")
            "max" -> a.maxOrNull() ?: throw IllegalArgumentException("max needs arguments")
            "pow" -> if (a.size == 2) a[0].pow(a[1]) else throw IllegalArgumentException("pow takes two arguments")
            "mod" -> if (a.size == 2) a[0] % a[1] else throw IllegalArgumentException("mod takes two arguments")
            else -> throw IllegalArgumentException("unknown function '$f'")
        }
    }

    companion object {
        fun format(v: Double): String = when {
            v.isNaN() -> "undefined"; v.isInfinite() -> if (v > 0) "infinity" else "-infinity"
            v == Math.rint(v) && abs(v) < 1e15 -> v.toLong().toString()
            else -> String.format(Locale.US, "%.10g", v).trimEnd('0').trimEnd('.').let { if (it.contains('e')) String.format(Locale.US, "%.6e", v) else it }
        }
    }
}

/** get_weather: Open-Meteo, no key needed; geocodes a place name or takes coordinates. */
class WeatherTool : Tool() {
    override val name = "get_weather"
    override val description = "Current weather and a daily forecast for a place. Give a place name (city, address) or latitude/longitude. Omit both to use the device's location if the model also has get_location."
    override val parameters = schema(
        str("location", "Place name, e.g. \"Austin, TX\" or \"Paris\""),
        num("latitude", "Latitude, instead of a place name"),
        num("longitude", "Longitude, instead of a place name"),
        int("days", "Forecast days to include (default 3, max 7)"),
        str("units", "celsius or fahrenheit (default from the device locale)", listOf("celsius", "fahrenheit")),
    )
    override val group = "Utilities"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.IO) {
        try {
            var lat = args.double("latitude"); var lon = args.double("longitude")
            var placeName = args.string("location")
            if ((lat == null || lon == null) && placeName != null) {
                val (_, body) = Web.get("https://geocoding-api.open-meteo.com/v1/search?name=${Web.enc(placeName)}&count=1&language=en&format=json")
                val hit = (Web.json.parseToJsonElement(body).jsonObject["results"] as? JsonArray)?.firstOrNull()?.jsonObject
                    ?: return@withContext ToolResult.error("Could not find a place called \"$placeName\"")
                lat = hit["latitude"]?.jsonPrimitive?.doubleOrNull; lon = hit["longitude"]?.jsonPrimitive?.doubleOrNull
                placeName = listOfNotNull(hit["name"]?.jsonPrimitive?.contentOrNull, hit["admin1"]?.jsonPrimitive?.contentOrNull,
                    hit["country"]?.jsonPrimitive?.contentOrNull).joinToString(", ")
            }
            if (lat == null || lon == null) return@withContext ToolResult.error("Give a location name or latitude and longitude")
            val days = (args.int("days") ?: 3).coerceIn(1, 7)
            val fahrenheit = (args.string("units") ?: if (Locale.getDefault().country in setOf("US", "LR", "MM")) "fahrenheit" else "celsius") == "fahrenheit"
            val url = "https://api.open-meteo.com/v1/forecast?latitude=$lat&longitude=$lon&timezone=auto&forecast_days=$days" +
                "&current=temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m,wind_direction_10m" +
                "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,sunrise,sunset" +
                (if (fahrenheit) "&temperature_unit=fahrenheit&wind_speed_unit=mph&precipitation_unit=inch" else "")
            val (_, body) = Web.get(url)
            val j = Web.json.parseToJsonElement(body).jsonObject
            val cu = j["current_units"]?.jsonObject
            val c = j["current"]?.jsonObject ?: return@withContext ToolResult.error("No weather data returned")
            fun u(k: String) = cu?.get(k)?.jsonPrimitive?.contentOrNull ?: ""
            fun cv(k: String) = c[k]?.jsonPrimitive?.contentOrNull ?: "?"
            val sb = StringBuilder()
            sb.append("Weather for ${placeName ?: "$lat, $lon"} (${j["timezone"]?.jsonPrimitive?.contentOrNull})\n")
            sb.append("Now (${cv("time")}): ${wmo(c["weather_code"]?.jsonPrimitive?.intOrNull)}, ${cv("temperature_2m")}${u("temperature_2m")}")
            sb.append(" (feels like ${cv("apparent_temperature")}${u("apparent_temperature")}), humidity ${cv("relative_humidity_2m")}%,")
            sb.append(" wind ${cv("wind_speed_10m")} ${u("wind_speed_10m")} from ${cv("wind_direction_10m")}°, precipitation ${cv("precipitation")} ${u("precipitation")}\n")
            val d = j["daily"]?.jsonObject
            if (d != null) {
                val du = j["daily_units"]?.jsonObject
                val dates = d["time"]?.jsonArray ?: JsonArray(emptyList())
                for (k in 0 until dates.size) {
                    fun dv(key: String) = (d[key] as? JsonArray)?.getOrNull(k)?.jsonPrimitive?.contentOrNull ?: "?"
                    val date = dates[k].jsonPrimitive.content
                    val dow = runCatching { java.time.LocalDate.parse(date).dayOfWeek.getDisplayName(TextStyle.SHORT, Locale.getDefault()) }.getOrDefault("")
                    sb.append("$dow $date: ${wmo(((d["weather_code"] as? JsonArray)?.getOrNull(k))?.jsonPrimitive?.intOrNull)}, ")
                    sb.append("${dv("temperature_2m_min")}–${dv("temperature_2m_max")}${du?.get("temperature_2m_max")?.jsonPrimitive?.contentOrNull ?: ""}, ")
                    sb.append("rain chance ${dv("precipitation_probability_max")}%, precipitation ${dv("precipitation_sum")} ${du?.get("precipitation_sum")?.jsonPrimitive?.contentOrNull ?: ""}, ")
                    sb.append("sunrise ${dv("sunrise").substringAfter('T')}, sunset ${dv("sunset").substringAfter('T')}\n")
                }
            }
            ToolResult(sb.toString().trim())
        } catch (e: Exception) {
            ToolResult.error("Weather lookup failed: ${e.message ?: e.javaClass.simpleName}")
        }
    }

    private fun wmo(code: Int?): String = when (code) {
        0 -> "clear sky"; 1 -> "mainly clear"; 2 -> "partly cloudy"; 3 -> "overcast"
        45, 48 -> "fog"; 51, 53, 55 -> "drizzle"; 56, 57 -> "freezing drizzle"
        61 -> "light rain"; 63 -> "rain"; 65 -> "heavy rain"; 66, 67 -> "freezing rain"
        71 -> "light snow"; 73 -> "snow"; 75 -> "heavy snow"; 77 -> "snow grains"
        80, 81 -> "rain showers"; 82 -> "violent rain showers"; 85, 86 -> "snow showers"
        95 -> "thunderstorm"; 96, 99 -> "thunderstorm with hail"
        else -> "unknown conditions"
    }
}

/** Day-of-week helper shared by tools that describe dates. */
internal fun DayOfWeek.short(): String = getDisplayName(TextStyle.SHORT, Locale.getDefault())
internal fun Long.asLocalDateTime(): String = ZonedDateTime.ofInstant(Instant.ofEpochMilli(this), ZoneId.systemDefault())
    .format(DateTimeFormatter.ofPattern("EEE d MMM yyyy HH:mm", Locale.getDefault()))
