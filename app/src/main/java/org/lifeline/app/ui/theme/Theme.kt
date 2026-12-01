package org.lifeline.app.ui.theme

import android.app.Activity
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

private val LightColors = lightColorScheme(
    primary = TealLight, onPrimary = OnTealLight,
    primaryContainer = TealContainerLight, onPrimaryContainer = OnTealContainerLight,
    secondary = SlateLight, onSecondary = Color.White,
    secondaryContainer = SlateContainerLight, onSecondaryContainer = OnSlateContainerLight,
    tertiary = AmberLight, onTertiary = Color.White,
    tertiaryContainer = AmberContainerLight, onTertiaryContainer = OnAmberContainerLight,
    background = BackgroundLight, onBackground = OnBackgroundLight,
    surface = BackgroundLight, onSurface = OnBackgroundLight,
    surfaceVariant = SurfaceVariantLight, onSurfaceVariant = OnSurfaceVariantLight,
    outline = OutlineLight, outlineVariant = OutlineVariantLight,
    surfaceContainerLowest = ContainerLowestLight, surfaceContainerLow = ContainerLowLight,
    surfaceContainer = ContainerLight, surfaceContainerHigh = ContainerHighLight,
    surfaceContainerHighest = ContainerHighestLight,
    error = ErrorLight, onError = Color.White,
    errorContainer = ErrorContainerLight, onErrorContainer = OnErrorContainerLight,
)

private val DarkColors = darkColorScheme(
    primary = TealDark, onPrimary = OnTealDark,
    primaryContainer = TealContainerDark, onPrimaryContainer = OnTealContainerDark,
    secondary = SlateDark, onSecondary = Color(0xFF1E2B33),
    secondaryContainer = SlateContainerDark, onSecondaryContainer = OnSlateContainerDark,
    tertiary = AmberDark, onTertiary = Color(0xFF3A2A08),
    tertiaryContainer = AmberContainerDark, onTertiaryContainer = OnAmberContainerDark,
    background = BackgroundDark, onBackground = OnBackgroundDark,
    surface = BackgroundDark, onSurface = OnBackgroundDark,
    surfaceVariant = SurfaceVariantDark, onSurfaceVariant = OnSurfaceVariantDark,
    outline = OutlineDark, outlineVariant = OutlineVariantDark,
    surfaceContainerLowest = ContainerLowestDark, surfaceContainerLow = ContainerLowDark,
    surfaceContainer = ContainerDark, surfaceContainerHigh = ContainerHighDark,
    surfaceContainerHighest = ContainerHighestDark,
    error = ErrorDark, onError = Color(0xFF4A1410),
    errorContainer = ErrorContainerDark, onErrorContainer = OnErrorContainerDark,
)

/** Colours of the little status lights (mesh, location, gateway). */
@Immutable
data class StatusColors(val good: Color, val warn: Color, val bad: Color)

private val LocalStatusColors = staticCompositionLocalOf { StatusColors(GoodLight, WarnLight, BadLight) }

object LifeLineColors {
    val status: StatusColors
        @Composable get() = LocalStatusColors.current
}

/** Light by default; the user can switch to dark in Settings. No dynamic colours: LifeLine keeps its own calm palette. */
@Composable
fun LifeLineTheme(darkTheme: Boolean = false, content: @Composable () -> Unit) {
    val colors = if (darkTheme) DarkColors else LightColors
    val status = if (darkTheme) StatusColors(GoodDark, WarnDark, BadDark) else StatusColors(GoodLight, WarnLight, BadLight)

    // Status/navigation bar icons follow the app's theme, not the phone's.
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            WindowCompat.getInsetsController(window, view).apply {
                isAppearanceLightStatusBars = !darkTheme
                isAppearanceLightNavigationBars = !darkTheme
            }
        }
    }

    CompositionLocalProvider(LocalStatusColors provides status) {
        MaterialTheme(colorScheme = colors, typography = Typography, content = content)
    }
}
