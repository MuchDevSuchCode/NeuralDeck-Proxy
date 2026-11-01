package com.neuraldeck.chat.tools

import com.neuraldeck.chat.data.SearchProvider
import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.FormBody
import okhttp3.OkHttpClient
import okhttp3.Request
import org.jsoup.Jsoup
import org.jsoup.nodes.Document
import org.jsoup.nodes.TextNode
import java.net.URLDecoder
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** One shared client for the web tools: browser-like UA, modest timeouts, redirects followed. */
internal object Web {
    const val UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36 NeuralDeck/0.1"
    val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS)
        .followRedirects(true).followSslRedirects(true).build()
    val json = Json { ignoreUnknownKeys = true }

    fun enc(s: String): String = URLEncoder.encode(s, "UTF-8")

    /** GET a URL as text, capped at `maxBytes`; returns (contentType, body). */
    fun get(url: String, maxBytes: Long = 2_000_000, headers: Map<String, String> = emptyMap()): Pair<String, String> {
        val rb = Request.Builder().url(url).header("User-Agent", UA).header("Accept", "text/html,application/json,text/plain,*/*;q=0.8")
        for ((k, v) in headers) rb.header(k, v)
        client.newCall(rb.get().build()).execute().use { r ->
            if (!r.isSuccessful) throw java.io.IOException("HTTP ${r.code} from ${r.request.url.host}")
            val body = r.body ?: return (r.header("Content-Type") ?: "") to ""
            val bytes = body.source().let { src -> src.request(maxBytes); src.buffer.readByteArray(minOf(src.buffer.size, maxBytes)) }
            val charset = body.contentType()?.charset() ?: Charsets.UTF_8
            return (r.header("Content-Type") ?: "") to String(bytes, charset)
        }
    }

    /** Readable text from an HTML document: title, then block-structured body text without boilerplate. */
    fun readable(html: String, baseUrl: String): String {
        val doc: Document = Jsoup.parse(html, baseUrl)
        doc.select("script, style, noscript, svg, iframe, nav, footer, header, aside, form, [role=navigation], [aria-hidden=true]").remove()
        val body = doc.body() ?: return doc.title()
        for (el in body.select("br")) el.appendChild(TextNode("\n"))
        for (el in body.select("p, div, li, h1, h2, h3, h4, h5, h6, tr, blockquote, pre, section, article, table, ul, ol, dd, dt")) {
            el.prependChild(TextNode("\n")); el.appendChild(TextNode("\n"))
        }
        for (el in body.select("h1, h2, h3")) el.prependChild(TextNode("\n## "))
        for (el in body.select("li")) el.prependChild(TextNode("- "))
        for (el in body.select("td, th")) el.appendChild(TextNode(" | "))
        val text = body.wholeText()
            .replace(Regex("[ \\t\\u00a0]+"), " ")
            .replace(Regex(" ?\\n ?"), "\n")
            .replace(Regex("\\n{3,}"), "\n\n")
            .trim()
        val title = doc.title().trim()
        return if (title.isNotEmpty()) "# $title\n\n$text" else text
    }
}

/** web_search: DuckDuckGo's HTML endpoint by default (no key), or SearXNG / Brave when configured. */
class WebSearchTool : Tool() {
    override val name = "web_search"
    override val description = "Search the web. Returns the top results with title, URL and a snippet. Use fetch_url to read a result in full."
    override val parameters = schema(
        str("query", "The search query"),
        int("max_results", "How many results to return (default 6, max 15)"),
        required = listOf("query"),
    )
    override val group = "Web"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.IO) {
        val q = args.string("query") ?: return@withContext ToolResult.error("query is required")
        val n = (args.int("max_results") ?: 6).coerceIn(1, 15)
        val s = ctx.settings
        val results = try {
            when (s.searchProvider) {
                SearchProvider.DUCKDUCKGO -> duckduckgo(q, n)
                SearchProvider.SEARXNG -> searxng(s.searxngUrl, q, n)
                SearchProvider.BRAVE -> brave(s.braveApiKey, q, n)
            }
        } catch (e: Exception) {
            return@withContext ToolResult.error("Search failed: ${e.message ?: e.javaClass.simpleName}")
        }
        if (results.isEmpty()) ToolResult("No results for \"$q\".")
        else ToolResult(results.withIndex().joinToString("\n\n") { (i, r) ->
            "${i + 1}. ${r.title}\n   ${r.url}" + if (r.snippet.isNotBlank()) "\n   ${r.snippet}" else ""
        })
    }

    data class Hit(val title: String, val url: String, val snippet: String)

    private fun duckduckgo(q: String, n: Int): List<Hit> {
        val req = Request.Builder().url("https://html.duckduckgo.com/html/")
            .header("User-Agent", Web.UA).header("Accept", "text/html")
            .post(FormBody.Builder().add("q", q).add("kl", "").build()).build()
        val html = Web.client.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw java.io.IOException("DuckDuckGo answered HTTP ${r.code}")
            r.body?.string() ?: ""
        }
        val doc = Jsoup.parse(html, "https://html.duckduckgo.com/")
        val out = ArrayList<Hit>()
        for (res in doc.select(".result")) {
            val a = res.selectFirst("a.result__a") ?: continue
            var url = a.attr("href")
            // results are redirect links: //duckduckgo.com/l/?uddg=<url>&rut=…
            Regex("[?&]uddg=([^&]+)").find(url)?.let { url = URLDecoder.decode(it.groupValues[1], "UTF-8") }
            if (url.startsWith("//")) url = "https:$url"
            if (url.contains("duckduckgo.com/y.js") || url.isBlank()) continue   // ads
            val snippet = res.selectFirst(".result__snippet")?.text() ?: ""
            out.add(Hit(a.text().trim(), url, snippet.trim()))
            if (out.size >= n) break
        }
        if (out.isEmpty() && html.contains("anomaly", ignoreCase = true)) throw java.io.IOException("DuckDuckGo asked for a CAPTCHA; try again later or switch provider in Settings")
        return out
    }

    private fun searxng(base: String, q: String, n: Int): List<Hit> {
        val root = base.trim().trimEnd('/')
        if (root.isEmpty()) throw IllegalStateException("set the SearXNG URL in Settings → Tools")
        val (_, body) = Web.get("$root/search?q=${Web.enc(q)}&format=json&language=auto", headers = mapOf("Accept" to "application/json"))
        val j = Web.json.parseToJsonElement(body).jsonObject
        return (j["results"] as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }.take(n).map {
            Hit(it["title"]?.jsonPrimitive?.contentOrNull ?: "", it["url"]?.jsonPrimitive?.contentOrNull ?: "",
                it["content"]?.jsonPrimitive?.contentOrNull ?: "")
        }
    }

    private fun brave(key: String, q: String, n: Int): List<Hit> {
        if (key.isBlank()) throw IllegalStateException("set the Brave Search API key in Settings → Tools")
        val (_, body) = Web.get("https://api.search.brave.com/res/v1/web/search?q=${Web.enc(q)}&count=$n",
            headers = mapOf("Accept" to "application/json", "X-Subscription-Token" to key))
        val j = Web.json.parseToJsonElement(body).jsonObject
        val web = (j["web"] as? JsonObject)?.get("results") as? JsonArray
        return web.orEmpty().mapNotNull { it as? JsonObject }.take(n).map {
            Hit(it["title"]?.jsonPrimitive?.contentOrNull ?: "", it["url"]?.jsonPrimitive?.contentOrNull ?: "",
                it["description"]?.jsonPrimitive?.contentOrNull ?: "")
        }
    }
}

/** fetch_url: GET a page and return its readable text (HTML is stripped to its content). */
class FetchUrlTool : Tool() {
    override val name = "fetch_url"
    override val description = "Fetch a web page or API URL and return its content as readable text (HTML is converted to plain text with headings and lists; JSON and plain text are returned as-is)."
    override val parameters = schema(
        str("url", "The http(s) URL to fetch"),
        int("max_chars", "Maximum characters to return (default 12000, max 60000)"),
        int("start", "Character offset to start from, to read a long page in parts (default 0)"),
        required = listOf("url"),
    )
    override val group = "Web"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult = withContext(Dispatchers.IO) {
        var url = args.string("url") ?: return@withContext ToolResult.error("url is required")
        if (!url.startsWith("http://") && !url.startsWith("https://")) url = "https://$url"
        val max = (args.int("max_chars") ?: 12_000).coerceIn(200, 60_000)
        val start = (args.int("start") ?: 0).coerceAtLeast(0)
        val (ctype, body) = try { Web.get(url) } catch (e: Exception) {
            return@withContext ToolResult.error("Could not fetch $url: ${e.message ?: e.javaClass.simpleName}")
        }
        val text = when {
            ctype.contains("html", true) || body.trimStart().startsWith("<") -> Web.readable(body, url)
            else -> body
        }
        if (start >= text.length) return@withContext ToolResult("(no content past offset $start; the page has ${text.length} characters)")
        val slice = text.substring(start, minOf(text.length, start + max))
        val note = if (start + max < text.length) "\n\n[${text.length - start - max} more characters; call again with start=${start + max}]" else ""
        ToolResult(slice + note)
    }
}
