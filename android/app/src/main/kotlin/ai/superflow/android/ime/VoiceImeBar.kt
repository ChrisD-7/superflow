package ai.superflow.android.ime

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Backspace
import androidx.compose.material.icons.automirrored.rounded.KeyboardReturn
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Keyboard
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.OpenInNew
import androidx.compose.material.icons.rounded.SpaceBar
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ai.superflow.android.core.SpeechState
import ai.superflow.android.ui.theme.SfColors
import ai.superflow.android.ui.theme.SuperFlowTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.cos
import kotlin.math.sin

/**
 * Curved pebble voice bar matching the desktop SuperFlow pill & Hub aesthetic,
 * with a native Compose bottom-edge sound-reactive glow & transcribing beam.
 */
@Composable
fun VoiceImeBar(
  state: SpeechState,
  modelName: String,
  onToggleRecord: () -> Unit,
  onCancel: () -> Unit,
  onBackspace: () -> Unit,
  onSpace: () -> Unit,
  onEnter: () -> Unit,
  onSwitchKeyboard: () -> Unit,
  onOpenHub: () -> Unit,
  modifier: Modifier = Modifier,
) {
  val c = SfColors
  val isRecording = state is SpeechState.Recording
  val isTranscribing = state is SpeechState.Transcribing
  val sheetShape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp)

  Column(
    modifier = modifier
      .fillMaxWidth()
      .clip(sheetShape)
      .background(c.frame)
      .border(1.dp, c.border, sheetShape)
      .navigationBarsPadding(),
  ) {
    Column(
      modifier = Modifier
        .fillMaxWidth()
        .padding(start = 14.dp, end = 14.dp, top = 10.dp, bottom = 20.dp),
      verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
      // Minimal status row
      Row(
        modifier = Modifier
          .fillMaxWidth()
          .padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
      ) {
        Row(
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.spacedBy(6.dp),
          modifier = Modifier.weight(1f),
        ) {
          val dot = when (state) {
            is SpeechState.Recording -> if (state.silent) c.warning else c.danger
            is SpeechState.Transcribing -> c.warning
            is SpeechState.Error -> c.danger
            else -> c.textMuted
          }
          Box(modifier = Modifier.size(6.dp).clip(CircleShape).background(dot))
          Text(
            text = statusLabel(state, modelName),
            fontSize = 12.sp,
            fontWeight = FontWeight.Medium,
            color = if (state is SpeechState.Error) c.danger else c.textSecondary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
          )
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
          IconButton(onClick = onOpenHub, modifier = Modifier.size(30.dp)) {
            Icon(Icons.Rounded.OpenInNew, contentDescription = "Open SuperFlow", tint = c.textMuted, modifier = Modifier.size(16.dp))
          }
          IconButton(onClick = onSwitchKeyboard, modifier = Modifier.size(30.dp)) {
            Icon(Icons.Rounded.Keyboard, contentDescription = "Switch keyboard", tint = c.textPrimary, modifier = Modifier.size(18.dp))
          }
        }
      }

      // Hero curved pebble capsule with native bottom-edge VoiceGlowOverlay
      val pebbleBorderColor = when (state) {
        is SpeechState.Recording -> if (state.silent) c.warning.copy(alpha = 0.65f) else c.danger.copy(alpha = 0.65f)
        is SpeechState.Transcribing -> c.accent.copy(alpha = 0.55f)
        else -> c.borderSubtle
      }

      Box(
        modifier = Modifier
          .fillMaxWidth()
          .height(60.dp)
          .clip(CircleShape)
          .background(c.sheet)
          .border(1.dp, pebbleBorderColor, CircleShape),
      ) {
        VoiceGlowOverlay(
          state = state,
          modifier = Modifier.fillMaxSize(),
        )

        Row(
          modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 10.dp),
          verticalAlignment = Alignment.CenterVertically,
          horizontalArrangement = Arrangement.SpaceBetween,
        ) {
          if (isRecording || isTranscribing) {
            Box(
              modifier = Modifier
                .size(38.dp)
                .clip(CircleShape)
                .background(c.soft.copy(alpha = 0.85f))
                .clickable(onClick = onCancel),
              contentAlignment = Alignment.Center,
            ) {
              Icon(
                imageVector = Icons.Rounded.Close,
                contentDescription = "Cancel",
                tint = c.textMuted,
                modifier = Modifier.size(18.dp),
              )
            }
          } else {
            Spacer(modifier = Modifier.width(38.dp))
          }

          VoiceWaveform(
            active = isRecording || isTranscribing,
            level = (state as? SpeechState.Recording)?.level ?: 0.18f,
            color = when (state) {
              is SpeechState.Recording -> if (state.silent) c.warning else c.danger
              is SpeechState.Transcribing -> c.accent
              else -> c.textMuted
            },
          )

          Box(
            modifier = Modifier
              .size(42.dp)
              .clip(CircleShape)
              .background(if (isRecording) c.danger else c.btnPrimaryBg)
              .clickable(enabled = !isTranscribing, onClick = onToggleRecord),
            contentAlignment = Alignment.Center,
          ) {
            Icon(
              imageVector = if (isRecording) Icons.Rounded.Stop else Icons.Rounded.Mic,
              contentDescription = if (isRecording) "Stop and insert" else "Start dictation",
              tint = if (isRecording) Color(0xFF111215) else c.btnPrimaryText,
              modifier = Modifier.size(19.dp),
            )
          }
        }
      }

      // Curved pebble quick keys
      Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
      ) {
        RepeatableQuickKey(onTrigger = onBackspace, modifier = Modifier.weight(1f)) {
          Icon(Icons.AutoMirrored.Rounded.Backspace, contentDescription = "Backspace", tint = c.textSecondary, modifier = Modifier.size(16.dp))
        }
        QuickKey(onClick = onSpace, modifier = Modifier.weight(2.2f)) {
          Icon(Icons.Rounded.SpaceBar, contentDescription = "Space", tint = c.textSecondary, modifier = Modifier.size(18.dp))
        }
        QuickKey(onClick = onEnter, modifier = Modifier.weight(1f)) {
          Icon(Icons.AutoMirrored.Rounded.KeyboardReturn, contentDescription = "Enter", tint = c.textPrimary, modifier = Modifier.size(18.dp))
        }
      }
    }
  }
}

/**
 * Native Compose bottom-edge voice glow:
 * - Idle: subtle ambient bottom sheen
 * - Recording: sound-reactive multi-lobe bloom rising from the bottom center
 * - Transcribing: focused beam gliding smoothly across the bottom edge
 */
@Composable
private fun VoiceGlowOverlay(
  state: SpeechState,
  modifier: Modifier = Modifier,
) {
  val c = SfColors
  val targetLevel = when (state) {
    is SpeechState.Recording -> if (state.silent) 0.14f else state.level.coerceIn(0.12f, 1f)
    is SpeechState.Transcribing -> 0.55f
    else -> 0.08f
  }
  val animatedLevel by animateFloatAsState(
    targetValue = targetLevel,
    animationSpec = tween(
      durationMillis = if (targetLevel > 0.25f) 90 else 220,
      easing = LinearEasing,
    ),
    label = "voiceGlowLevel",
  )

  val transition = rememberInfiniteTransition(label = "voiceGlowPhase")
  val phase by transition.animateFloat(
    initialValue = 0f,
    targetValue = 6.283185f,
    animationSpec = infiniteRepeatable(
      animation = tween(durationMillis = 2200, easing = LinearEasing),
      repeatMode = RepeatMode.Restart,
    ),
    label = "voiceGlowOrbit",
  )

  val isSilent = (state as? SpeechState.Recording)?.silent == true
  val isRecording = state is SpeechState.Recording
  val isTranscribing = state is SpeechState.Transcribing

  val primaryLobe = when {
    isRecording && isSilent -> c.warning
    isRecording -> c.accent
    isTranscribing -> c.accent
    else -> c.accent
  }
  val secondaryLobe = when {
    isRecording && isSilent -> Color(0xFFF59E0B)
    isRecording -> Color(0xFF38BDF8)
    isTranscribing -> Color(0xFF38BDF8)
    else -> c.textSecondary
  }
  val coreHighlight = Color(0xFFF4F4F5)

  Canvas(modifier = modifier) {
    val w = size.width
    val h = size.height
    if (w <= 0f || h <= 0f) return@Canvas

    if (isTranscribing) {
      // Focused traveling beam along the bottom edge
      val sweepX = w * (0.5f + 0.34f * sin(phase))
      val beamRadius = w * 0.28f
      drawRect(
        brush = Brush.radialGradient(
          colors = listOf(
            coreHighlight.copy(alpha = 0.22f),
            primaryLobe.copy(alpha = 0.34f),
            secondaryLobe.copy(alpha = 0.14f),
            Color.Transparent,
          ),
          center = Offset(sweepX, h * 1.02f),
          radius = beamRadius,
        ),
        topLeft = Offset.Zero,
        size = Size(w, h),
      )
      drawRect(
        brush = Brush.horizontalGradient(
          colors = listOf(
            Color.Transparent,
            primaryLobe.copy(alpha = 0.38f),
            coreHighlight.copy(alpha = 0.55f),
            primaryLobe.copy(alpha = 0.38f),
            Color.Transparent,
          ),
          startX = sweepX - beamRadius * 0.65f,
          endX = sweepX + beamRadius * 0.65f,
        ),
        topLeft = Offset(0f, h - 2.5.dp.toPx()),
        size = Size(w, 2.5.dp.toPx()),
      )
      return@Canvas
    }

    // Idle subtle sheen or Recording multi-lobe bloom
    val strength = if (isRecording) (0.35f + 0.65f * animatedLevel) else 0.16f
    val baseY = h * 1.06f
    val centerX = w * 0.5f

    // Left, center, and right organic lobes
    val leftShift = w * (0.14f + 0.04f * sin(phase))
    val rightShift = w * (0.14f + 0.04f * cos(phase * 1.1f))
    val sideRadius = w * (0.28f + 0.10f * animatedLevel)
    val centerRadius = w * (0.34f + 0.16f * animatedLevel)

    drawRect(
      brush = Brush.radialGradient(
        colors = listOf(
          secondaryLobe.copy(alpha = 0.26f * strength),
          Color.Transparent,
        ),
        center = Offset(centerX - leftShift, baseY),
        radius = sideRadius,
      ),
      topLeft = Offset.Zero,
      size = Size(w, h),
    )

    drawRect(
      brush = Brush.radialGradient(
        colors = listOf(
          secondaryLobe.copy(alpha = 0.24f * strength),
          Color.Transparent,
        ),
        center = Offset(centerX + rightShift, baseY),
        radius = sideRadius,
      ),
      topLeft = Offset.Zero,
      size = Size(w, h),
    )

    drawRect(
      brush = Brush.radialGradient(
        colors = listOf(
          coreHighlight.copy(alpha = 0.24f * strength),
          primaryLobe.copy(alpha = 0.36f * strength),
          Color.Transparent,
        ),
        center = Offset(centerX, baseY),
        radius = centerRadius,
      ),
      topLeft = Offset.Zero,
      size = Size(w, h),
    )

    // Crisp luminous bottom edge line
    drawRect(
      brush = Brush.horizontalGradient(
        colors = listOf(
          Color.Transparent,
          primaryLobe.copy(alpha = 0.42f * strength),
          coreHighlight.copy(alpha = 0.52f * strength),
          primaryLobe.copy(alpha = 0.42f * strength),
          Color.Transparent,
        ),
      ),
      topLeft = Offset(0f, h - 2.dp.toPx()),
      size = Size(w, 2.dp.toPx()),
    )
  }
}

@Composable
private fun QuickKey(
  onClick: () -> Unit,
  modifier: Modifier = Modifier,
  content: @Composable () -> Unit,
) {
  val c = SfColors
  Box(
    modifier = modifier
      .height(44.dp)
      .clip(CircleShape)
      .background(c.sheet)
      .border(1.dp, c.border, CircleShape)
      .clickable(onClick = onClick),
    contentAlignment = Alignment.Center,
  ) {
    content()
  }
}

@Composable
private fun RepeatableQuickKey(
  onTrigger: () -> Unit,
  modifier: Modifier = Modifier,
  initialDelayMs: Long = 260L,
  repeatIntervalMs: Long = 45L,
  fastIntervalMs: Long = 22L,
  accelerateAfterRepeats: Int = 8,
  content: @Composable () -> Unit,
) {
  val c = SfColors
  val scope = rememberCoroutineScope()
  val currentTrigger by rememberUpdatedState(onTrigger)
  var pressed by remember { mutableStateOf(false) }

  Box(
    modifier = modifier
      .height(44.dp)
      .clip(CircleShape)
      .background(if (pressed) c.active else c.sheet)
      .border(1.dp, if (pressed) c.borderSubtle else c.border, CircleShape)
      .semantics {
        role = Role.Button
        onClick {
          currentTrigger()
          true
        }
      }
      .pointerInput(Unit) {
        awaitEachGesture {
          awaitFirstDown(requireUnconsumed = false)
          pressed = true
          currentTrigger()
          val job = scope.launch {
            delay(initialDelayMs)
            var count = 0
            while (true) {
              currentTrigger()
              count++
              delay(if (count >= accelerateAfterRepeats) fastIntervalMs else repeatIntervalMs)
            }
          }
          try {
            waitForUpOrCancellation()
          } finally {
            job.cancel()
            pressed = false
          }
        }
      },
    contentAlignment = Alignment.Center,
  ) {
    content()
  }
}

@Composable
private fun VoiceWaveform(active: Boolean, level: Float, color: Color) {
  val transition = rememberInfiniteTransition(label = "waveform")
  val phase by transition.animateFloat(
    initialValue = 0f,
    targetValue = 6.28318f,
    animationSpec = infiniteRepeatable(
      animation = tween(durationMillis = 1000, easing = LinearEasing),
      repeatMode = RepeatMode.Restart,
    ),
    label = "phase",
  )
  val idleHeights = remember { listOf(6, 10, 15, 19, 15, 10, 6) }
  Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
    repeat(7) { idx ->
      val barHeight = if (active) {
        val wave = (sin(phase + idx * 0.85f).toFloat() + 1f) * 0.5f
        (7f + 21f * wave * level.coerceIn(0.28f, 1f)).dp
      } else {
        idleHeights[idx].dp
      }
      Box(
        modifier = Modifier
          .width(3.dp)
          .height(barHeight)
          .clip(CircleShape)
          .background(color.copy(alpha = if (active) 0.95f else 0.52f)),
      )
    }
  }
}

private fun statusLabel(state: SpeechState, modelName: String): String = when (state) {
  is SpeechState.Idle -> if (modelName.isNotBlank()) modelName else "SuperFlow Voice"
  is SpeechState.Recording ->
    if (state.silent) "No mic signal"
    else "Listening · ${PermissionsHelper.formatDuration(state.seconds)}"
  is SpeechState.Transcribing -> "Transcribing..."
  is SpeechState.Result -> "Inserted"
  is SpeechState.Error -> state.message
}

@Preview(showBackground = true, backgroundColor = 0xFF000000)
@Composable
private fun VoiceImeBarIdlePreview() {
  SuperFlowTheme(darkTheme = true) {
    VoiceImeBar(
      state = SpeechState.Idle,
      modelName = "Moonshine Base EN",
      onToggleRecord = {},
      onCancel = {},
      onBackspace = {},
      onSpace = {},
      onEnter = {},
      onSwitchKeyboard = {},
      onOpenHub = {},
    )
  }
}

@Preview(showBackground = true, backgroundColor = 0xFF000000)
@Composable
private fun VoiceImeBarListeningPreview() {
  SuperFlowTheme(darkTheme = true) {
    VoiceImeBar(
      state = SpeechState.Recording(seconds = 4f, level = 0.72f, silent = false),
      modelName = "Moonshine Base EN",
      onToggleRecord = {},
      onCancel = {},
      onBackspace = {},
      onSpace = {},
      onEnter = {},
      onSwitchKeyboard = {},
      onOpenHub = {},
    )
  }
}

@Preview(showBackground = true, backgroundColor = 0xFF000000)
@Composable
private fun VoiceImeBarTranscribingPreview() {
  SuperFlowTheme(darkTheme = true) {
    VoiceImeBar(
      state = SpeechState.Transcribing,
      modelName = "Moonshine Base EN",
      onToggleRecord = {},
      onCancel = {},
      onBackspace = {},
      onSpace = {},
      onEnter = {},
      onSwitchKeyboard = {},
      onOpenHub = {},
    )
  }
}
