package ai.superflow.android.ime

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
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
import androidx.compose.material3.HorizontalDivider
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import ai.superflow.android.core.SpeechState
import ai.superflow.android.ui.theme.SfColors
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.sin

/**
 * Tight, monochrome voice bar matching the desktop SuperFlow pill & Hub aesthetic.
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

  Column(
    modifier = modifier
      .fillMaxWidth()
      .background(c.frame)
      .navigationBarsPadding(),
  ) {
    HorizontalDivider(thickness = 1.dp, color = c.border)
    Column(
      modifier = Modifier
        .fillMaxWidth()
        .padding(start = 12.dp, end = 12.dp, top = 8.dp, bottom = 20.dp),
      verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
      // Minimal status row
      Row(
        modifier = Modifier.fillMaxWidth(),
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

      // Slim hairline capsule
      Row(
        modifier = Modifier
          .fillMaxWidth()
          .height(52.dp)
          .clip(RoundedCornerShape(8.dp))
          .background(c.sheet)
          .border(
            width = 1.dp,
            color = when (state) {
              is SpeechState.Recording -> if (state.silent) c.warning else c.danger
              is SpeechState.Transcribing -> c.warning
              else -> c.borderSubtle
            },
            shape = RoundedCornerShape(8.dp),
          )
          .padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
      ) {
        if (isRecording || isTranscribing) {
          IconButton(onClick = onCancel, modifier = Modifier.size(34.dp)) {
            Icon(Icons.Rounded.Close, contentDescription = "Cancel", tint = c.textMuted, modifier = Modifier.size(18.dp))
          }
        } else {
          Spacer(modifier = Modifier.width(34.dp))
        }

        VoiceWaveform(
          active = isRecording || isTranscribing,
          level = (state as? SpeechState.Recording)?.level ?: 0.15f,
          color = when (state) {
            is SpeechState.Recording -> if (state.silent) c.warning else c.danger
            is SpeechState.Transcribing -> c.warning
            else -> c.textMuted
          },
        )

        Box(
          modifier = Modifier
            .size(36.dp)
            .clip(RoundedCornerShape(7.dp))
            .background(if (isRecording) c.danger else c.btnPrimaryBg)
            .clickable(enabled = !isTranscribing, onClick = onToggleRecord),
          contentAlignment = Alignment.Center,
        ) {
          Icon(
            imageVector = if (isRecording) Icons.Rounded.Stop else Icons.Rounded.Mic,
            contentDescription = if (isRecording) "Stop and insert" else "Start dictation",
            tint = if (isRecording) Color(0xFF111215) else c.btnPrimaryText,
            modifier = Modifier.size(18.dp),
          )
        }
      }

      // Flat hairline quick keys
      Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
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

@Composable
private fun QuickKey(
  onClick: () -> Unit,
  modifier: Modifier = Modifier,
  content: @Composable () -> Unit,
) {
  val c = SfColors
  Box(
    modifier = modifier
      .height(42.dp)
      .clip(RoundedCornerShape(6.dp))
      .background(c.sheet)
      .border(1.dp, c.border, RoundedCornerShape(6.dp))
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
      .height(42.dp)
      .clip(RoundedCornerShape(6.dp))
      .background(if (pressed) c.active else c.sheet)
      .border(1.dp, if (pressed) c.borderSubtle else c.border, RoundedCornerShape(6.dp))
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
  Row(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
    repeat(5) { idx ->
      val barHeight = if (active) {
        val wave = (sin(phase + idx * 0.9f).toFloat() + 1f) * 0.5f
        (8f + 18f * wave * level.coerceIn(0.25f, 1f)).dp
      } else {
        (if (idx == 2) 14 else if (idx == 1 || idx == 3) 9 else 5).dp
      }
      Box(
        modifier = Modifier
          .width(3.dp)
          .height(barHeight)
          .clip(RoundedCornerShape(2.dp))
          .background(color.copy(alpha = if (active) 0.95f else 0.5f)),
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
