package ai.superflow.android.audio

import com.k2fsa.sherpa.onnx.SileroVadModelConfig
import com.k2fsa.sherpa.onnx.Vad
import com.k2fsa.sherpa.onnx.VadModelConfig
import java.io.File
import java.io.IOException

/**
 * Silero VAD, a small model that tells speech from other sound. It takes far less than 1 ms for
 * each block, and remembers the blocks before. So use one object for one recording at a time.
 *
 * @throws IOException if [model] cannot be read.
 */
class SileroVad(model: File) : SpeechDetector, AutoCloseable {
  // The native code ends the whole app if the file is missing, and also if it is used after its
  // memory was given back. Neither may happen, so both are ruled out here.
  private var vad: Vad? = run {
    if (!model.canRead()) throw IOException("The speech detector is not on this phone.")
    val silero = SileroVadModelConfig(model = model.path, windowSize = BLOCK)
    Vad(config = VadModelConfig(sileroVadModelConfig = silero, sampleRate = SAMPLE_RATE, numThreads = 1))
  }

  /** Returns 0 after [close]. */
  @Synchronized
  override fun probability(block: FloatArray): Float {
    require(block.size == BLOCK) { "Silero VAD needs $BLOCK samples, not ${block.size}." }
    return vad?.compute(block) ?: 0f
  }

  /** Forgets what it heard. Call this before a new recording. */
  @Synchronized
  fun reset() {
    vad?.reset()
  }

  @Synchronized
  override fun close() {
    vad?.release()
    vad = null
  }
}
