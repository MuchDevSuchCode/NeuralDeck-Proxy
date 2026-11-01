package com.neuraldeck.chat.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import com.neuraldeck.chat.data.ThemeMode

/*
 * Lumen's look: one light theme and one dark theme in the manner of the
 * Gemini app. Neutral surfaces in a few steps of grey, blue as the single
 * accent, text without borders, large radii everywhere. The surfaces are the
 * Material 3 tonal steps, so every component picks the right grey on its own.
 */

private val Light = lightColorScheme(
    primary = Color(0xFF0B57D0), onPrimary = Color.White,
    primaryContainer = Color(0xFFD3E3FD), onPrimaryContainer = Color(0xFF041E49),
    secondary = Color(0xFF444746), onSecondary = Color.White,
    secondaryContainer = Color(0xFFE9EEF6), onSecondaryContainer = Color(0xFF1F1F1F),
    tertiary = Color(0xFF8430CE), onTertiary = Color.White,
    tertiaryContainer = Color(0xFFEADDFF), onTertiaryContainer = Color(0xFF21005D),
    background = Color(0xFFFFFFFF), onBackground = Color(0xFF1F1F1F),
    surface = Color(0xFFFFFFFF), onSurface = Color(0xFF1F1F1F),
    surfaceVariant = Color(0xFFE9EEF6), onSurfaceVariant = Color(0xFF444746),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFF8FAFD),
    surfaceContainer = Color(0xFFF0F4F9),
    surfaceContainerHigh = Color(0xFFE9EEF6),
    surfaceContainerHighest = Color(0xFFDDE3EA),
    surfaceBright = Color(0xFFFFFFFF), surfaceDim = Color(0xFFD3DBE5),
    inverseSurface = Color(0xFF303030), inverseOnSurface = Color(0xFFF2F2F2), inversePrimary = Color(0xFFA8C7FA),
    outline = Color(0xFF747775), outlineVariant = Color(0xFFC4C7C5),
    error = Color(0xFFB3261E), onError = Color.White,
    errorContainer = Color(0xFFF9DEDC), onErrorContainer = Color(0xFF410E0B),
    scrim = Color.Black,
)

private val Dark = darkColorScheme(
    primary = Color(0xFFA8C7FA), onPrimary = Color(0xFF062E6F),
    primaryContainer = Color(0xFF0842A0), onPrimaryContainer = Color(0xFFD3E3FD),
    secondary = Color(0xFFC4C7C5), onSecondary = Color(0xFF1F1F1F),
    secondaryContainer = Color(0xFF333537), onSecondaryContainer = Color(0xFFE3E3E3),
    tertiary = Color(0xFFD0BCFF), onTertiary = Color(0xFF381E72),
    tertiaryContainer = Color(0xFF4F378B), onTertiaryContainer = Color(0xFFEADDFF),
    background = Color(0xFF131314), onBackground = Color(0xFFE3E3E3),
    surface = Color(0xFF131314), onSurface = Color(0xFFE3E3E3),
    surfaceVariant = Color(0xFF444746), onSurfaceVariant = Color(0xFFC4C7C5),
    surfaceContainerLowest = Color(0xFF0E0E0F),
    surfaceContainerLow = Color(0xFF1B1B1C),
    surfaceContainer = Color(0xFF1E1F20),
    surfaceContainerHigh = Color(0xFF282A2C),
    surfaceContainerHighest = Color(0xFF333537),
    surfaceBright = Color(0xFF3B3B3C), surfaceDim = Color(0xFF131314),
    inverseSurface = Color(0xFFE3E3E3), inverseOnSurface = Color(0xFF303030), inversePrimary = Color(0xFF0B57D0),
    outline = Color(0xFF8E918F), outlineVariant = Color(0xFF444746),
    error = Color(0xFFF2B8B5), onError = Color(0xFF601410),
    errorContainer = Color(0xFF8C1D18), onErrorContainer = Color(0xFFF9DEDC),
    scrim = Color.Black,
)

/** The Lumen gradient: blue to violet to coral, for the greeting and the spark. */
val LumenColors = listOf(Color(0xFF4285F4), Color(0xFF9B72CB), Color(0xFFD96570))
val LumenGradient: Brush = Brush.linearGradient(LumenColors)

private val AppTypography = Typography().let { t ->
    t.copy(
        displaySmall = t.displaySmall.copy(fontWeight = FontWeight.Medium),
        headlineLarge = t.headlineLarge.copy(fontWeight = FontWeight.Medium, fontSize = 34.sp, lineHeight = 42.sp),
        headlineMedium = t.headlineMedium.copy(fontWeight = FontWeight.Medium),
        titleLarge = t.titleLarge.copy(fontWeight = FontWeight.Medium, fontSize = 20.sp),
        titleMedium = t.titleMedium.copy(fontWeight = FontWeight.Medium),
        bodyLarge = t.bodyLarge.copy(fontSize = 16.sp, lineHeight = 24.sp),
        bodyMedium = t.bodyMedium.copy(fontSize = 14.sp, lineHeight = 20.sp),
        labelLarge = t.labelLarge.copy(fontWeight = FontWeight.Medium),
    )
}

/** Soft corners throughout; the composer and the bubbles round further on their own. */
private val AppShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp), small = RoundedCornerShape(12.dp), medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(24.dp), extraLarge = RoundedCornerShape(28.dp),
)

@Composable
fun LumenTheme(mode: ThemeMode, content: @Composable () -> Unit) {
    val dark = when (mode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.LIGHT -> false
        ThemeMode.DARK -> true
    }
    val scheme: ColorScheme = if (dark) Dark else Light
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? android.app.Activity)?.window ?: return@SideEffect
            window.statusBarColor = Color.Transparent.toArgb()
            window.navigationBarColor = Color.Transparent.toArgb()
            WindowCompat.getInsetsController(window, view).isAppearanceLightStatusBars = !dark
            WindowCompat.getInsetsController(window, view).isAppearanceLightNavigationBars = !dark
        }
    }
    MaterialTheme(colorScheme = scheme, typography = AppTypography, shapes = AppShapes, content = content)
}

/** Monospace style for inline code in Compose text. */
val MonoStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp)
