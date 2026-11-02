package com.neuraldeck.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.SubdirectoryArrowRight
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay

private sealed interface Seg {
    data class Md(val text: String) : Seg
    data class Code(val lang: String, val code: String, val closed: Boolean) : Seg
}

private val FENCE = Regex("""^ {0,3}(`{3,}|~{3,})\s*([^`\s]*).*$""")

/** Markdown cut at its fenced code blocks, so each block can be drawn with its own header and copy button. */
private fun splitFences(md: String): List<Seg> {
    val out = ArrayList<Seg>()
    val buf = StringBuilder()
    var code: StringBuilder? = null
    var fence = ""
    var lang = ""
    for (line in md.split('\n')) {
        val c = code
        if (c == null) {
            val m = FENCE.matchEntire(line)
            if (m != null) {
                if (buf.isNotBlank()) out += Seg.Md(buf.toString().trimEnd('\n'))
                buf.setLength(0)
                fence = m.groupValues[1]; lang = m.groupValues[2]; code = StringBuilder()
            } else buf.append(line).append('\n')
        } else {
            val t = line.trim()
            if (t.length >= fence.length && t.all { it == fence[0] }) { out += Seg.Code(lang, c.toString().trimEnd('\n'), true); code = null }
            else c.append(line).append('\n')
        }
    }
    code?.let { out += Seg.Code(lang, it.toString().trimEnd('\n'), false) }
    if (buf.isNotBlank()) out += Seg.Md(buf.toString().trimEnd('\n'))
    return out
}

/**
 * A reply: Markdown, with each fenced code block drawn as a card that
 * has its language, a Copy button and sideways scrolling, as Gemini draws
 * them. `generating` puts the caret at the end.
 */
@Composable
fun RichMarkdown(content: String, generating: Boolean, modifier: Modifier = Modifier) {
    if (!content.contains("```") && !content.contains("~~~")) {
        MarkdownText(content + if (generating) " ▍" else "", modifier = modifier)
        return
    }
    val segs = remember(content) { splitFences(content) }
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        segs.forEachIndexed { i, s ->
            val last = i == segs.lastIndex
            when (s) {
                is Seg.Md -> MarkdownText(s.text + if (generating && last) " ▍" else "", modifier = Modifier.fillMaxWidth())
                is Seg.Code -> CodeBlock(s.lang, s.code)
            }
        }
    }
}

@Composable
fun CodeBlock(lang: String, code: String) {
    val clipboard = LocalClipboardManager.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(scheme.surfaceContainerHighest)) {
        Row(Modifier.fillMaxWidth().padding(start = 14.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(lang.ifBlank { "code" }, style = MaterialTheme.typography.labelMedium, color = scheme.onSurfaceVariant, modifier = Modifier.weight(1f))
            Row(
                Modifier.clip(RoundedCornerShape(8.dp)).clickable { clipboard.setText(AnnotatedString(code)); copied = true }.padding(horizontal = 10.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(if (copied) Icons.Outlined.Check else Icons.Outlined.ContentCopy, null, Modifier.size(16.dp), tint = scheme.onSurfaceVariant)
                Spacer(Modifier.width(6.dp))
                Text(if (copied) "Copied" else "Copy", style = MaterialTheme.typography.labelMedium, color = scheme.onSurfaceVariant)
            }
        }
        SelectionContainer {
            Text(
                code, color = scheme.onSurface, fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 19.sp, softWrap = false,
                modifier = Modifier.horizontalScroll(rememberScrollState()).padding(start = 14.dp, end = 14.dp, bottom = 12.dp),
            )
        }
    }
}

/** Three next questions under the last reply; a tap sends one. */
@Composable
fun FollowUpChips(items: List<String>, onPick: (String) -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 4.dp)) {
        for (s in items) {
            Row(
                Modifier.widthIn(max = 520.dp).clip(RoundedCornerShape(16.dp)).background(MaterialTheme.colorScheme.surfaceContainerLow)
                    .clickable { onPick(s) }.padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Outlined.SubdirectoryArrowRight, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.width(10.dp))
                Text(s, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurface)
            }
        }
    }
}
