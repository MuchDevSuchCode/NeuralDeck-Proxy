package com.neuraldeck.chat.tools

import android.annotation.SuppressLint
import android.content.Context
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import com.neuraldeck.chat.data.ToolPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import org.json.JSONObject
import java.io.ByteArrayInputStream
import kotlin.coroutines.resume

/**
 * run_javascript: the web UI's sandbox tool, on Android. Code runs in a
 * throwaway WebView on about:blank with network loading blocked and every
 * resource request intercepted, so it can compute but not reach the app,
 * its storage or the network. Destroying the WebView enforces the timeout.
 */
class RunJavascriptTool : Tool() {
    override val name = "run_javascript"
    override val description = "Execute JavaScript in a sandboxed environment with no network or page access. Top-level await is supported. End with a top-level `return value;` to get a result (the value of the last expression is used when there is no return); console.log output is also returned. Good for calculations, data transformation, dates, regular expressions and string processing."
    override val parameters = schema(
        str("code", "JavaScript source to execute"),
        int("timeout_ms", "Execution timeout in milliseconds, default 10000, max 30000"),
        required = listOf("code"),
    )
    override val group = "Utilities"
    override val defaultPolicy = ToolPolicy.ALLOW

    override suspend fun run(args: JsonObject, ctx: ToolContext): ToolResult {
        val code = args.string("code") ?: return ToolResult.error("Missing required parameter: code")
        val ms = (args.int("timeout_ms") ?: 10_000).coerceIn(100, 30_000).toLong()
        return JsSandbox.run(ctx.app, code, ms)
    }
}

object JsSandbox {
    private const val SHIM = """
        (function(){
          const logs=[];
          const fmt=v=>{ if(typeof v==="string") return v; try{ return JSON.stringify(v) }catch(e){ return String(v) } };
          const cap=p=>(...a)=>logs.push(p+a.map(fmt).join(" "));
          console.log=cap(""); console.info=cap(""); console.debug=cap(""); console.warn=cap("warn: "); console.error=cap("error: ");
          const done=(result,error)=>{ try{ nd.done(JSON.stringify({logs,result,error})) }catch(e){ nd.done(JSON.stringify({logs:[],result:null,error:String(e)})) } };
          (async()=>{ try{ const F=Object.getPrototypeOf(async function(){}).constructor, code=__CODE__;
                           let v=await new F(code)();
                           // no return and nothing logged: use the value of the last expression, as a REPL would
                           if(v===undefined && logs.length===0 && !/\breturn\b/.test(code) && !/\bawait\b/.test(code)){ try{ v=(0,eval)(code) }catch(e){} }
                           done(v===undefined?null:fmt(v),null) }
                      catch(err){ done(null, err instanceof Error ? (err.stack||err.message) : String(err)) } })();
        })();
    """

    @SuppressLint("SetJavaScriptEnabled")
    suspend fun run(ctx: Context, code: String, timeoutMs: Long): ToolResult = withContext(Dispatchers.Main) {
        var wv: WebView? = null
        try {
            val result = withTimeoutOrNull(timeoutMs + 1500) {
                suspendCancellableCoroutine<String> { cont ->
                    val w = WebView(ctx.applicationContext)
                    wv = w
                    with(w.settings) {
                        javaScriptEnabled = true
                        blockNetworkLoads = true
                        allowFileAccess = false
                        allowContentAccess = false
                        domStorageEnabled = false
                        databaseEnabled = false
                    }
                    w.webViewClient = object : WebViewClient() {
                        override fun shouldInterceptRequest(view: WebView?, request: WebResourceRequest?): WebResourceResponse =
                            WebResourceResponse("text/plain", "utf-8", ByteArrayInputStream(ByteArray(0)))
                        override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?) = true
                        override fun onPageFinished(view: WebView?, url: String?) {
                            val js = SHIM.replace("__CODE__", JSONObject.quote(code))
                            view?.evaluateJavascript(js, null)
                        }
                    }
                    w.addJavascriptInterface(object {
                        @JavascriptInterface
                        fun done(json: String) { if (cont.isActive) cont.resume(json) }
                    }, "nd")
                    w.loadDataWithBaseURL(null, "<!doctype html><html><body></body></html>", "text/html", "utf-8", null)
                    cont.invokeOnCancellation { }
                }
            } ?: return@withContext ToolResult.error("Execution timed out after $timeoutMs ms")
            val j = JSONObject(result)
            val lines = ArrayList<String>()
            val logs = j.optJSONArray("logs")
            if (logs != null) for (k in 0 until logs.length()) lines.add(logs.optString(k))
            val err = j.opt("error")?.takeIf { it != JSONObject.NULL }?.toString()
            val res = j.opt("result")?.takeIf { it != JSONObject.NULL }?.toString()
            if (err != null) lines.add("Error: $err") else if (res != null) lines.add("=> $res")
            var out = lines.joinToString("\n").ifEmpty { "(no output)" }
            if (out.length > 8192) out = out.take(8192) + "\n[output truncated]"
            ToolResult(out, isError = err != null)
        } catch (e: Exception) {
            ToolResult.error("Sandbox failed: ${e.message ?: e.javaClass.simpleName}")
        } finally {
            wv?.let { runCatching { it.stopLoading(); it.removeJavascriptInterface("nd"); it.destroy() } }
        }
    }
}
