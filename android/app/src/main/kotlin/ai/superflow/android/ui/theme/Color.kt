package ai.superflow.android.ui.theme

import androidx.compose.runtime.Immutable
import androidx.compose.ui.graphics.Color

/**
 * Exact color tokens from desktop SuperFlow (`superflow/web/styles.css`).
 * Flat monochrome ink + subtle hairlines; accent reserved only for active recording/status.
 */
@Immutable
data class SfPalette(
  val frame: Color,
  val sheet: Color,
  val soft: Color,
  val active: Color,
  val border: Color,
  val borderSubtle: Color,
  val textPrimary: Color,
  val textSecondary: Color,
  val textMuted: Color,
  val btnPrimaryBg: Color,
  val btnPrimaryText: Color,
  val accent: Color,
  val danger: Color,
  val warning: Color,
)

val DarkPalette = SfPalette(
  frame = Color(0xFF111215),
  sheet = Color(0xFF17191D),
  soft = Color(0xFF1F2228),
  active = Color(0xFF272B33),
  border = Color(0xFF262930),
  borderSubtle = Color(0xFF2B2F38),
  textPrimary = Color(0xFFF4F4F5),
  textSecondary = Color(0xFFA1A1AA),
  textMuted = Color(0xFF71717A),
  btnPrimaryBg = Color(0xFFF4F4F5),
  btnPrimaryText = Color(0xFF111215),
  accent = Color(0xFF14B8A6),
  danger = Color(0xFFF87171),
  warning = Color(0xFFFBBF24),
)

val LightPalette = SfPalette(
  frame = Color(0xFFF5F4F0),
  sheet = Color(0xFFFFFFFF),
  soft = Color(0xFFF7F6F2),
  active = Color(0xFFEAE8E1),
  border = Color(0xFFECEAE4),
  borderSubtle = Color(0xFFE4E2DC),
  textPrimary = Color(0xFF18181B),
  textSecondary = Color(0xFF52525B),
  textMuted = Color(0xFF8B8982),
  btnPrimaryBg = Color(0xFF18181B),
  btnPrimaryText = Color(0xFFFFFFFF),
  accent = Color(0xFF0C3B33),
  danger = Color(0xFFDC2626),
  warning = Color(0xFFD97706),
)

// Backwards-compatible aliases kept concise for VoiceImeBar and any callers.
val SfBackground = DarkPalette.frame
val SfSurface = DarkPalette.sheet
val SfPanel = DarkPalette.soft
val SfPanelBorder = DarkPalette.borderSubtle
val SfTeal = DarkPalette.accent
val SfCoral = DarkPalette.danger
val SfAmber = DarkPalette.warning
val SfTextPrimary = DarkPalette.textPrimary
val SfTextMuted = DarkPalette.textMuted
