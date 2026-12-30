package ai.superflow.android.audio

import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.seconds

/** Tells speech from other sound. */
fun interface SpeechDetector {
  /** Returns how likely it is, from 0 to 1, that the next [BLOCK] samples contain speech. */
  fun probability(block: FloatArray): Float
}

/**
 * Follows a recording to find out when the user is done. Give it every chunk of the recording.
 * One watcher is for one recording. Other threads may read its properties.
 */
class SpeechWatcher(private val detector: SpeechDetector, private val pause: Duration = 2.seconds) {
  private val block = FloatArray(BLOCK)
  private var filled = 0
  private var speaking = false
  private var speechBlocks = 0

  /** Whether any speech came so far. If not, after a few seconds, tell the user "I cannot hear you". */
  @Volatile
  var heardSpeech = false
    private set

  /** How long nobody has spoken: since the last word, or since the start. */
  @Volatile
  var silence: Duration = Duration.ZERO
    private set

  /** Whether the user spoke and then stopped. A pause before the first word does not count. */
  val isDone: Boolean
    get() = heardSpeech && silence >= pause

  fun add(chunk: ShortArray) {
    for (sample in chunk) add(sample / 32768f)
  }

  /** The same for sound that is already in the numbers that speech models take. */
  fun add(sound: FloatArray) {
    for (sample in sound) add(sample)
  }

  private fun add(sample: Float) {
    block[filled++] = sample
    if (filled < BLOCK) return
    filled = 0
    judge(detector.probability(block))
  }

  private fun judge(probability: Float) {
    // Between the two limits nothing changes, so a voice that fades does not flicker.
    speaking = probability >= if (speaking) STILL_SPEECH else SPEECH
    speechBlocks = if (speaking) speechBlocks + 1 else 0
    if (speechBlocks >= SHORTEST_SPEECH) { // A click or a cough is shorter.
      heardSpeech = true
      silence = Duration.ZERO
    } else {
      silence += BLOCK_TIME
    }
  }

  private companion object {
    const val SPEECH = 0.5f
    const val STILL_SPEECH = 0.35f
    const val SHORTEST_SPEECH = 4 // Blocks, so 128 ms.
    val BLOCK_TIME = (BLOCK * 1000 / SAMPLE_RATE).milliseconds
  }
}
