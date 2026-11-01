package com.neuraldeck.chat.ui

import android.text.method.LinkMovementMethod
import android.util.TypedValue
import android.widget.TextView
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import io.noties.markwon.AbstractMarkwonPlugin
import io.noties.markwon.LinkResolverDef
import io.noties.markwon.Markwon
import io.noties.markwon.MarkwonConfiguration
import io.noties.markwon.core.MarkwonTheme
import io.noties.markwon.ext.strikethrough.StrikethroughPlugin
import io.noties.markwon.ext.tables.TablePlugin
import io.noties.markwon.ext.tables.TableTheme
import io.noties.markwon.ext.tasklist.TaskListPlugin
import io.noties.markwon.html.HtmlPlugin
import io.noties.markwon.image.ImagesPlugin
import io.noties.markwon.image.data.DataUriSchemeHandler
import io.noties.markwon.image.network.NetworkSchemeHandler
import io.noties.markwon.image.network.OkHttpNetworkSchemeHandler
import io.noties.markwon.linkify.LinkifyPlugin

/**
 * Markdown as the web UI renders it: headings, lists, tables, code blocks,
 * strikethrough, task lists, links, and pictures. Markwon draws into a
 * TextView, which also gives free text selection and link handling. Images
 * and file links the deck's tools made (`/api/generated/…`) load through the
 * deck with its session cookie; tapping such a link downloads the file.
 */
@Composable
fun MarkdownText(
    markdown: String,
    modifier: Modifier = Modifier,
    color: Color = MaterialTheme.colorScheme.onSurface,
    textSizeSp: Float = 16f,
    selectable: Boolean = true,
) {
    val context = LocalContext.current
    val scheme = MaterialTheme.colorScheme
    val links = LocalDeckLinks.current
    val codeBg = scheme.surfaceContainerHighest.toArgb()
    val codeFg = scheme.onSurface.toArgb()
    val link = scheme.primary.toArgb()
    val quote = scheme.outline.toArgb()
    val tableBorder = scheme.outlineVariant.toArgb()
    val tableHeader = scheme.surfaceContainer.toArgb()
    val markwon = remember(codeBg, codeFg, link, quote, tableBorder, links.base, links.client) {
        Markwon.builder(context)
            .usePlugin(StrikethroughPlugin.create())
            .usePlugin(TaskListPlugin.create(context))
            .usePlugin(LinkifyPlugin.create())
            .usePlugin(HtmlPlugin.create())
            .usePlugin(ImagesPlugin.create { plugin ->
                plugin.addSchemeHandler(DataUriSchemeHandler.create())
                val c = links.client
                if (c != null) plugin.addSchemeHandler(OkHttpNetworkSchemeHandler.create(c)) else plugin.addSchemeHandler(NetworkSchemeHandler.create())
            })
            .usePlugin(TablePlugin.create { b: TableTheme.Builder ->
                b.tableBorderColor(tableBorder).tableBorderWidth(dp(context, 1f))
                    .tableCellPadding(dp(context, 6f)).tableHeaderRowBackgroundColor(tableHeader)
                    .tableEvenRowBackgroundColor(0)
            })
            .usePlugin(object : AbstractMarkwonPlugin() {
                override fun configureTheme(builder: MarkwonTheme.Builder) {
                    builder.codeBackgroundColor(codeBg).codeTextColor(codeFg)
                        .codeBlockBackgroundColor(codeBg).codeBlockTextColor(codeFg)
                        .codeBlockMargin(dp(context, 10f)).codeTextSize(spToPx(context, 13f))
                        .codeBlockTextSize(spToPx(context, 13f))
                        .linkColor(link).blockQuoteColor(quote).blockQuoteWidth(dp(context, 3f))
                        .headingBreakHeight(0).thematicBreakColor(tableBorder)
                        .bulletWidth(dp(context, 6f)).listItemColor(codeFg)
                }

                override fun configureConfiguration(builder: MarkwonConfiguration.Builder) {
                    val fallback = LinkResolverDef()
                    builder.linkResolver { view, url ->
                        val rel = if (links.base.isNotEmpty() && url.startsWith(links.base)) url.removePrefix(links.base) else url
                        if (rel.startsWith("/api/generated/")) links.onOpen(rel) else fallback.resolve(view, url)
                    }
                }
            })
            .build()
    }
    val argb = color.toArgb()
    val text = remember(markdown, links.base) { absolutizeGenerated(markdown, links.base) }
    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            TextView(ctx).apply {
                setTextIsSelectable(selectable)
                movementMethod = LinkMovementMethod.getInstance()
                setTextSize(TypedValue.COMPLEX_UNIT_SP, textSizeSp)
                setLineSpacing(0f, 1.2f)
                setPadding(0, 0, 0, 0)
            }
        },
        update = { tv ->
            tv.setTextColor(argb)
            tv.setLinkTextColor(link)
            if (tv.tag != text) {   // avoid re-parsing identical text on recomposition
                tv.tag = text
                markwon.setMarkdown(tv, text)
            }
        },
    )
}

/** `](/api/generated/x)` becomes an absolute deck URL so the image loader and link resolver can reach it. */
private fun absolutizeGenerated(md: String, base: String): String {
    if (base.isEmpty() || !md.contains("/api/generated/")) return md
    return md.replace("](/api/generated/", "](" + base.trimEnd('/') + "/api/generated/")
}

private fun dp(ctx: android.content.Context, v: Float): Int =
    (v * ctx.resources.displayMetrics.density + 0.5f).toInt()

private fun spToPx(ctx: android.content.Context, v: Float): Int =
    (v * ctx.resources.displayMetrics.scaledDensity + 0.5f).toInt()
