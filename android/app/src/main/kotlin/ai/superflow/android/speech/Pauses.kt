package ai.superflow.android.speech

import ai.superflow.android.audio.SAMPLE_RATE
import kotlin.time.Duration

private const val BLOCK_20_MS = SAMPLE_RATE / 50
private const val PAUSE = 15 // Blocks, so 0.3 s.

/**
 * Cuts a recording into pieces of at most [longest], at its quietest moments. Port of
 * `split_at_pauses` in `superflow/audio.py`.
 *
 * Nothing is ever thrown away: each piece starts exactly where the last one ended. A speech model
 * that is given too much sound at once can skip words without saying so, so the length matters.
 */
internal fun splitAtPauses(samples: FloatArray, longest: Duration): List<IntRange> {
  val limit = (longest.inWholeMilliseconds * SAMPLE_RATE / 1000).toInt()
  val pieces = mutableListOf<IntRange>()
  var start = 0
  while (samples.size - start > limit) {
    // Look for the pause in the second half, so pieces do not become tiny.
    val first = start + limit / 2
    val blocks = FloatArray((limit - limit / 2) / BLOCK_20_MS) { number ->
      var sum = 0f
      for (i in 0 until BLOCK_20_MS) samples[first + number * BLOCK_20_MS + i].let { sum += it * it }
      sum / BLOCK_20_MS
    }
    val energy = FloatArray(blocks.size - PAUSE + 1) { from -> (from until from + PAUSE).sumOf { blocks[it].toDouble() }.toFloat() }
    val quietest = energy.min() * 1.05f + 1e-9f
    val cut = first + (energy.indexOfLast { it <= quietest } + PAUSE / 2) * BLOCK_20_MS // The last good pause, in its middle.
    pieces += start until cut
    start = cut
  }
  pieces += start until samples.size
  return pieces
}
