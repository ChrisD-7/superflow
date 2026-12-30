package ai.superflow.android.speech

import ai.superflow.android.audio.SAMPLE_RATE
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.SpeechEngine
import android.app.ActivityManager
import android.content.Context
import java.io.File
import kotlin.time.Duration
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** Speech cannot be recognized. The message is for the user. */
class SpeechException(message: String, cause: Throwable? = null) : Exception(message, cause)

/** What a model heard. [language] is a code such as "en", or "" if the model does not tell. */
class Heard(val text: String, val language: String)

/** A speech model in memory. Only one thread may use it at a time, and nobody after [close]. */
interface Recognizer : AutoCloseable {
  /** The model gets no more sound than this at once. */
  val longest: Duration

  fun hasSpeech(samples: FloatArray): Boolean

  /** [language] is a code that the model knows, or "" to let the model find out. */
  fun recognize(samples: FloatArray, language: String): Heard
}

/**
 * Runs one speech model at a time on this phone. All calls are safe from every thread, and none of
 * them blocks the caller. While a model works, other calls wait for it.
 *
 * @param freeMemory how many bytes a model can take, see [freeMemory].
 */
class LocalSpeechEngine(
  private val freeMemory: () -> Long,
  private val background: CoroutineDispatcher = Dispatchers.Default,
  private val open: (ModelDescriptor, File) -> Recognizer = ::SherpaRecognizer,
) : SpeechEngine {
  private class Loaded(val model: ModelDescriptor, val recognizer: Recognizer)

  private val oneAtATime = Mutex()
  private var loaded: Loaded? = null // Only touched inside of oneAtATime.

  private val _loadedModelId = MutableStateFlow<String?>(null)
  override val loadedModelId: StateFlow<String?> = _loadedModelId.asStateFlow()

  @Volatile
  override var heardLanguage = ""
    private set

  /** Loads a model in place of the one before. Does nothing if it is already loaded. */
  override suspend fun loadModel(model: ModelDescriptor, modelDir: File): Result<Unit> = alone {
    if (loaded?.model?.id == model.id) return@alone
    release() // First, because two models at once can be too much for a phone.
    if (freeMemory() < model.estimatedRamMb * 1_000_000L) {
      throw SpeechException("There is not enough free memory for ${model.name}. Close other apps, or use a smaller model.")
    }
    // The native code ends the whole app if a file is missing.
    if (model.files.any { File(modelDir, it.name).length() != it.sizeBytes }) {
      throw SpeechException("${model.name} is not complete. Download it again.")
    }
    loaded = Loaded(model, open(model, modelDir))
    _loadedModelId.value = model.id
  }

  /** Returns the text, or "" if nobody spoke. [language] is a code, or "auto". */
  override suspend fun transcribe(samples16k: FloatArray, language: String): Result<String> = alone {
    val (model, recognizer) = loaded?.let { it.model to it.recognizer } ?: throw SpeechException("No speech model is loaded.")
    val chosen = model.languages.singleOrNull() ?: language.takeIf { it in model.languages }.orEmpty()
    val heard =
      splitAtPauses(samples16k, recognizer.longest)
        .asSequence()
        .map { samples16k.sliceArray(it) }
        // Models write words that nobody said if they get only silence.
        .filter { it.size >= SHORTEST && recognizer.hasSpeech(it) }
        .map {
          coroutineContext.ensureActive()
          recognizer.recognize(it, chosen)
        }
        .toList()
    heardLanguage = chosen.ifEmpty { heard.map { it.language }.distinct().singleOrNull().orEmpty() }
    heard.map { it.text.trim() }.filter { it.isNotEmpty() }.joinToString(" ")
  }

  /** Gives the memory back. */
  override suspend fun unload() {
    withContext(NonCancellable) { alone { release() } }
  }

  private fun release() {
    _loadedModelId.value = null
    loaded?.recognizer?.close()
    loaded = null
  }

  private suspend fun <T> alone(action: suspend kotlinx.coroutines.CoroutineScope.() -> T): Result<T> =
    withContext(background) {
      oneAtATime.withLock {
        try {
          Result.success(action())
        } catch (error: SpeechException) {
          Result.failure(error)
        }
      }
    }

  companion object {
    private const val SHORTEST = SAMPLE_RATE / 10 // Anything shorter cannot contain a word.

    /** Returns how many bytes apps can still take before Android has to close some. */
    fun freeMemory(context: Context): Long {
      val memory = ActivityManager.MemoryInfo()
      context.getSystemService(ActivityManager::class.java).getMemoryInfo(memory)
      return memory.availMem
    }
  }
}
