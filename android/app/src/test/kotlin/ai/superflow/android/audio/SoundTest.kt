package ai.superflow.android.audio

import kotlin.math.PI
import kotlin.math.sin
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.seconds
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SoundTest {
  private fun tone(loudness: Double) = ShortArray(BLOCK) { (sin(2 * PI * it / 32) * loudness * 32767).toInt().toShort() }

  private fun settled(block: ShortArray) = LevelMeter().run { (1..100).map { add(block) }.last() }

  @Test
  fun theLevelGoesFromSilentToVeryLoud() {
    assertEquals(0f, settled(ShortArray(BLOCK)), 0f)
    assertEquals(0.95f, settled(tone(1.0)), 0.01f)
    assertTrue(settled(tone(0.01)) in 0.2f..0.4f) // Quiet speech still moves the bars.
    assertEquals(0f, LevelMeter().add(ShortArray(0)), 0f)
  }

  @Test
  fun theLevelRisesFasterThanItFalls() {
    val meter = LevelMeter()
    val up = meter.add(tone(1.0))
    val down = up - meter.add(ShortArray(BLOCK))
    assertTrue(up > 0.5f)
    assertTrue(down in 0.01f..up / 2)
  }

  /** Gives a watcher one block for each number, and the number is how likely speech is. */
  private fun watch(vararg probabilities: Pair<Int, Float>, pause: Duration = 1.seconds): SpeechWatcher {
    val coming = ArrayDeque(probabilities.flatMap { (blocks, probability) -> List(blocks) { probability } })
    val watcher = SpeechWatcher({ coming.removeFirst() }, pause)
    val sound = ShortArray(coming.size * BLOCK)
    sound.asList().chunked(700).forEach { watcher.add(it.toShortArray()) } // Any size will do.
    assertTrue(coming.isEmpty())
    return watcher
  }

  @Test
  fun aPauseAfterSpeechMeansThatTheUserIsDone() {
    assertFalse(watch(20 to 0.9f, 31 to 0f).isDone)
    assertTrue(watch(20 to 0.9f, 32 to 0f).isDone)
    assertFalse(watch(20 to 0.9f, 25 to 0f, 10 to 0.9f, 25 to 0f).isDone)
  }

  @Test
  fun silenceBeforeTheFirstWordIsNotTheEnd() {
    val watcher = watch(100 to 0f)
    assertFalse(watcher.isDone)
    assertFalse(watcher.heardSpeech)
    assertEquals(3200.milliseconds, watcher.silence)
  }

  @Test
  fun aClickIsNotSpeech() {
    assertFalse(watch(3 to 0.9f, 50 to 0f).heardSpeech)
    assertTrue(watch(4 to 0.9f).heardSpeech)
  }

  @Test
  fun aVoiceThatFadesIsStillSpeech() {
    assertEquals(Duration.ZERO, watch(4 to 0.9f, 10 to 0.4f).silence)
    assertFalse(watch(20 to 0.4f).heardSpeech)
  }
}
