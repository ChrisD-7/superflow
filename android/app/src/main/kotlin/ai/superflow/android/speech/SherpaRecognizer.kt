package ai.superflow.android.speech

import ai.superflow.android.audio.SAMPLE_RATE
import ai.superflow.android.audio.SileroVad
import ai.superflow.android.audio.SpeechWatcher
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.speech.ModelCatalogue.DECODER
import ai.superflow.android.speech.ModelCatalogue.ENCODER
import ai.superflow.android.speech.ModelCatalogue.JOINER
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineMoonshineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineTransducerModelConfig
import com.k2fsa.sherpa.onnx.OfflineWhisperModelConfig
import java.io.File
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds

/** A model that runs on sherpa-onnx. */
class SherpaRecognizer(model: ModelDescriptor, folder: File) : Recognizer {
  private val isWhisper = model.engine == ModelCatalogue.WHISPER
  private val detector: SileroVad
  private val recognizer: OfflineRecognizer
  private var config: OfflineRecognizerConfig

  // Whisper looks at 30 s at once and ignores the rest. The others need more memory for more sound.
  override val longest: Duration = 28.seconds

  init {
    fun path(part: String) = File(folder, model.files.first { it.name.substringBeforeLast('.') == part }.name).path
    val base =
      OfflineModelConfig(
        tokens = File(folder, ModelCatalogue.TOKENS).path,
        numThreads = (Runtime.getRuntime().availableProcessors() / 2).coerceIn(1, 4), // The fast half of the cores.
      )
    val parts =
      when (model.engine) {
        ModelCatalogue.MOONSHINE ->
          base.copy(moonshine = OfflineMoonshineModelConfig(encoder = path(ENCODER), mergedDecoder = path(DECODER)))
        ModelCatalogue.WHISPER ->
          base.copy(whisper = OfflineWhisperModelConfig(encoder = path(ENCODER), decoder = path(DECODER), language = ""))
        ModelCatalogue.TRANSDUCER ->
          base.copy(
            transducer = OfflineTransducerModelConfig(path(ENCODER), path(DECODER), path(JOINER)),
            modelType = "nemo_transducer",
          )
        else -> throw SpeechException("This version of SuperFlow cannot run ${model.name}.")
      }
    config = OfflineRecognizerConfig(modelConfig = parts)
    detector = SileroVad(File(folder, ModelCatalogue.SPEECH_DETECTOR))
    try {
      recognizer = OfflineRecognizer(config = config)
    } catch (error: Exception) {
      detector.close()
      throw SpeechException("${model.name} does not start on this phone.", error)
    }
  }

  override fun hasSpeech(samples: FloatArray): Boolean {
    detector.reset()
    return SpeechWatcher(detector).apply { add(samples) }.heardSpeech
  }

  override fun recognize(samples: FloatArray, language: String): Heard {
    if (isWhisper) setLanguage(language)
    val stream = recognizer.createStream()
    try {
      stream.acceptWaveform(samples, SAMPLE_RATE)
      recognizer.decode(stream)
      val result = recognizer.getResult(stream)
      return Heard(result.text, language.ifEmpty { result.lang.trim('<', '|', '>') })
    } finally {
      stream.release()
    }
  }

  /** Only Whisper can be told the language. The others find out, or know just one. */
  private fun setLanguage(language: String) {
    val parts = config.modelConfig
    if (parts.whisper.language == language) return
    config = config.copy(modelConfig = parts.copy(whisper = parts.whisper.copy(language = language)))
    recognizer.setConfig(config)
  }

  override fun close() {
    recognizer.release()
    detector.close()
  }
}
