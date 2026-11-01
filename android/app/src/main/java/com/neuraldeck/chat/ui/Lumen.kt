package com.neuraldeck.chat.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.neuraldeck.chat.ui.theme.LumenColors
import com.neuraldeck.chat.ui.theme.LumenGradient

/*
 * Lumen's own pieces: the four-point spark that marks every reply, the
 * gradient greeting, and the account circle in the top bar.
 */

/** The spark. While `thinking` it turns slowly and breathes, as the reply is on its way. */
@Composable
fun LumenSpark(modifier: Modifier = Modifier, size: Dp = 24.dp, thinking: Boolean = false) {
    val transition = rememberInfiniteTransition(label = "spark")
    val turn by transition.animateFloat(
        0f, 360f, infiniteRepeatable(tween(2800, easing = LinearEasing), RepeatMode.Restart), label = "turn",
    )
    val breath by transition.animateFloat(
        0.86f, 1.08f, infiniteRepeatable(tween(900, easing = LinearEasing), RepeatMode.Reverse), label = "breath",
    )
    Canvas(
        modifier
            .size(size)
            .rotate(if (thinking) turn else 0f)
            .scale(if (thinking) breath else 1f)
            .semantics { contentDescription = "Lumen" },
    ) {
        val w = this.size.width
        val h = this.size.height
        val cx = w / 2
        val cy = h / 2
        val path = Path().apply {
            moveTo(cx, 0f)
            quadraticTo(cx, cy, w, cy)
            quadraticTo(cx, cy, cx, h)
            quadraticTo(cx, cy, 0f, cy)
            quadraticTo(cx, cy, cx, 0f)
            close()
        }
        drawPath(path, Brush.linearGradient(LumenColors, start = androidx.compose.ui.geometry.Offset(0f, 0f),
            end = androidx.compose.ui.geometry.Offset(w, h)))
    }
}

/** Text painted with the Lumen gradient: the greeting on an empty chat. */
@Composable
fun GradientText(text: String, style: TextStyle, modifier: Modifier = Modifier) {
    Text(text, style = style.copy(brush = LumenGradient, fontWeight = FontWeight.Medium), modifier = modifier)
}

/** The account circle: the first letter of the deck account, or a person when signed out. */
@Composable
fun AccountCircle(name: String?, modifier: Modifier = Modifier, size: Dp = 32.dp, onClick: () -> Unit) {
    val initial = name?.trim()?.firstOrNull()?.uppercaseChar()
    // the circle is drawn at `size`; the tap target around it is never under 40dp
    Box(modifier.size(maxOf(size, 40.dp)).clip(CircleShape).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
    Box(
        Modifier
            .size(size)
            .clip(CircleShape)
            .then(if (initial != null) Modifier.background(LumenGradient) else Modifier.background(MaterialTheme.colorScheme.surfaceContainerHigh)),
        contentAlignment = Alignment.Center,
    ) {
        if (initial != null) Text(initial.toString(), color = Color.White, style = MaterialTheme.typography.titleMedium)
        else Icon(Icons.Outlined.Person, contentDescription = "Account", tint = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(5.dp))
    }
    }
}
