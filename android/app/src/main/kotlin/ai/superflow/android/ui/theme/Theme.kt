package ai.superflow.android.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf

val LocalSfPalette = staticCompositionLocalOf { DarkPalette }

val SfColors: SfPalette
  @Composable get() = LocalSfPalette.current

private val DarkColorScheme = darkColorScheme(
  primary = DarkPalette.btnPrimaryBg,
  onPrimary = DarkPalette.btnPrimaryText,
  secondary = DarkPalette.textSecondary,
  background = DarkPalette.frame,
  onBackground = DarkPalette.textPrimary,
  surface = DarkPalette.sheet,
  onSurface = DarkPalette.textPrimary,
  surfaceVariant = DarkPalette.soft,
  onSurfaceVariant = DarkPalette.textSecondary,
  outline = DarkPalette.borderSubtle,
  error = DarkPalette.danger,
)

private val LightColorScheme = lightColorScheme(
  primary = LightPalette.btnPrimaryBg,
  onPrimary = LightPalette.btnPrimaryText,
  secondary = LightPalette.textSecondary,
  background = LightPalette.frame,
  onBackground = LightPalette.textPrimary,
  surface = LightPalette.sheet,
  onSurface = LightPalette.textPrimary,
  surfaceVariant = LightPalette.soft,
  onSurfaceVariant = LightPalette.textSecondary,
  outline = LightPalette.borderSubtle,
  error = LightPalette.danger,
)

@Composable
fun SuperFlowTheme(
  darkTheme: Boolean = true,
  dynamicColor: Boolean = false,
  content: @Composable () -> Unit,
) {
  val palette = if (darkTheme) DarkPalette else LightPalette
  val colorScheme = if (darkTheme) DarkColorScheme else LightColorScheme
  CompositionLocalProvider(LocalSfPalette provides palette) {
    MaterialTheme(
      colorScheme = colorScheme,
      typography = Typography,
      content = content,
    )
  }
}
