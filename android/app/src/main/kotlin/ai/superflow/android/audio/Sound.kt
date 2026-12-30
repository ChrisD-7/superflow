package ai.superflow.android.audio

import kotlin.math.log10
import kotlin.math.sqrt

/** Everything records and recognizes 16 kHz mono sound. */
const val SAMPLE_RATE = 16_000

/** 32 ms. The microphone is read in blocks of this size, because Silero VAD needs exactly this. */
const val BLOCK = 512

/** Follows how loud the microphone is, for the waveform: fast up, slow down. */
internal class LevelMeter {
  private var level = 0f

  /** Takes the newest sound, and returns the level from 0 (silent) to 1 (very loud). */
  fun add(block: ShortArray, count: Int = block.size): Float {
    val now = loudness(block, count)
    level += (now - level) * if (now > level) RISE else FALL
    return level
  }

  private fun loudness(block: ShortArray, count: Int): Float {
    if (count == 0) return 0f
    var sum = 0.0
    for (i in 0 until count) sum += block[i].toDouble() * block[i]
    val average = sqrt(sum / count).coerceAtLeast(1.0)
    // Loudness is heard in steps of ten, so quiet speech must still move the bars.
    return (1 + log10(average / 32768) / 3).toFloat().coerceIn(0f, 1f)
  }

  private companion object {
    const val RISE = 0.6f
    const val FALL = 0.2f
  }
}

/** Collects a recording whose length nobody knows yet. */
internal class SoundBuffer {
  private var samples = ShortArray(SAMPLE_RATE * 15)
  var size = 0
    private set

  fun add(block: ShortArray, count: Int) {
    if (size + count > samples.size) samples = samples.copyOf(maxOf(samples.size * 2, size + count))
    block.copyInto(samples, size, 0, count)
    size += count
  }

  /** Returns the sound as the numbers from -1 to 1 that speech models take. */
  fun toFloats(): FloatArray = FloatArray(size) { samples[it] / 32768f }
}
