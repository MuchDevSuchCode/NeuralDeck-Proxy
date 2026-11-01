package com.neuraldeck.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Build
import androidx.compose.material.icons.outlined.Check
import androidx.compose.material.icons.outlined.ExpandMore
import androidx.compose.material.icons.outlined.Psychology
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.neuraldeck.chat.data.Effort
import com.neuraldeck.chat.data.Settings
import com.neuraldeck.chat.net.ModelInfo
import com.neuraldeck.chat.net.humanCtx
import com.neuraldeck.chat.net.humanParams

/**
 * A plain "Model" label with a chevron in the middle of the top bar; a tap
 * opens a bottom sheet listing every served model with its badges, the
 * reasoning-effort chips when the model can think, and Refresh. The sheet
 * marks the current model, so the bar itself stays clean.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ModelPickerBar(
    models: List<ModelInfo>, selected: ModelInfo?, settings: Settings,
    onSelect: (String) -> Unit, onEffort: (Effort) -> Unit, onRefresh: () -> Unit,
) {
    var open by remember { mutableStateOf(false) }
    Row(
        Modifier.clip(CircleShape).clickable { open = true }.padding(start = 12.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            selected?.let { shortModelName(it.displayName) } ?: if (models.isEmpty()) "Lumen" else "Pick a model",
            style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.widthIn(max = 200.dp),
        )
        Icon(Icons.Outlined.ExpandMore, null, Modifier.size(22.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    if (open) ModalBottomSheet(
        onDismissRequest = { open = false },
        containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
        shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
    ) {
        Column(Modifier.verticalScroll(rememberScrollState()).navigationBarsPadding().padding(bottom = 16.dp)) {
            Text("Models", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(horizontal = 24.dp, vertical = 8.dp))
            for (m in models) {
                val on = m.id == selected?.id
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 2.dp).clip(RoundedCornerShape(16.dp))
                        .background(if (on) MaterialTheme.colorScheme.surfaceContainerHighest else MaterialTheme.colorScheme.surfaceContainerLow)
                        .clickable { open = false; onSelect(m.id) }.padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(m.displayName, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 4.dp)) {
                            if (settings.showModelQuant) m.quant?.let { Badge(it) }
                            humanParams(m.nParams)?.let { Badge(it) }
                            (m.caps?.ctx ?: m.ctx)?.let { Badge(humanCtx(it) ?: "") }
                            if (settings.showModelTags) CapIcons(m)
                        }
                    }
                    if (on) Icon(Icons.Outlined.Check, "selected", tint = MaterialTheme.colorScheme.primary)
                }
            }
            if (models.isEmpty()) Text("No model is loaded on the server.", style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 24.dp, vertical = 12.dp))
            if (selected?.caps?.reasoning == true) {
                Text("Reasoning effort", style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(start = 24.dp, end = 24.dp, top = 20.dp, bottom = 4.dp))
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 20.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (e in Effort.entries) {
                        val on = settings.reasoningEffort == e
                        FilterChip(
                            selected = on, onClick = { onEffort(e) }, label = { Text(e.label) }, shape = CircleShape, border = null,
                            colors = FilterChipDefaults.filterChipColors(
                                containerColor = MaterialTheme.colorScheme.surfaceContainerHigh,
                                selectedContainerColor = MaterialTheme.colorScheme.primaryContainer,
                                selectedLabelColor = MaterialTheme.colorScheme.onPrimaryContainer,
                            ),
                        )
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
            TextButton(onClick = { open = false; onRefresh() }, modifier = Modifier.padding(horizontal = 16.dp)) {
                Icon(Icons.Outlined.Refresh, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Refresh models")
            }
        }
    }
}

private val QUANT = Regex("""(?i)[-_. ]*(?:i?q\d(?:_[a-z0-9]+)*|f16|bf16|f32|fp16|fp8|int[48]|awq|gptq|mlx|gguf)$""")
private val FILLER = Regex("""(?i)(?<=^|[-_ ])(?:instruct|chat|it|gguf|hf|v\d+(?:\.\d+)*)(?=$|[-_ ])""")

/**
 * A model name as the top bar can carry it: no quantization tag, file
 * extension or filler word, dashes as spaces, and cut at a word when it
 * still runs long. "Qwen3-8B-Instruct-Q4_K_M.gguf" reads "Qwen3 8B".
 */
fun shortModelName(name: String, max: Int = 22): String {
    var s = name.substringAfterLast('/').removeSuffix(".gguf")
    repeat(3) { s = s.replace(QUANT, "") }   // a name can stack tags: "-Q4_K_M-GGUF"
    s = s.replace(FILLER, " ").replace(Regex("[-_]+"), " ").replace(Regex("\\s+"), " ").trim()
    if (s.isEmpty()) return name
    if (s.length <= max) return s
    val cut = s.lastIndexOf(' ', max - 1).takeIf { it >= max / 2 } ?: (max - 1)
    return s.substring(0, cut).trimEnd() + "…"
}

@Composable
fun Badge(text: String) {
    Text(
        text, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(MaterialTheme.colorScheme.surfaceContainerHigh).padding(horizontal = 6.dp, vertical = 2.dp),
    )
}

@Composable
fun CapIcons(m: ModelInfo) {
    val c = m.caps ?: return
    val tint = MaterialTheme.colorScheme.onSurfaceVariant
    if (c.vision) Icon(Icons.Outlined.Visibility, "vision", Modifier.size(14.dp), tint = tint)
    if (c.reasoning) Icon(Icons.Outlined.Psychology, "reasoning", Modifier.size(14.dp), tint = tint)
    if (c.tools) Icon(Icons.Outlined.Build, "tools", Modifier.size(14.dp), tint = tint)
    Spacer(Modifier.width(0.dp))
}
