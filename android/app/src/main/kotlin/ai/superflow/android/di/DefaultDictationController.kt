package ai.superflow.android.di

import ai.superflow.android.core.AudioCapture
import ai.superflow.android.core.DefaultTextCleaner
import ai.superflow.android.core.DictationController
import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.ModelStore
import ai.superflow.android.core.SpeechEngine
import ai.superflow.android.core.SpeechState
import ai.superflow.android.core.SuperFlowRepository
import ai.superflow.android.core.TextCleaner
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * End-to-end local dictation orchestrator shared by [ai.superflow.android.ime.SuperFlowImeService]
 * and [ai.superflow.android.overlay.FloatingBubbleService].
 *
 * Starts microphone capture immediately and loads the speech model in parallel so the user's
 * opening words are never clipped. Transcribes and cleans off the main thread, saves into
 * [SuperFlowRepository], and never logs user transcripts.
 */
class DefaultDictationController(
  private val audioCapture: AudioCapture,
  private val speechEngine: SpeechEngine,
  private val modelStore: ModelStore,
  private val textCleaner: TextCleaner,
  private val repository: SuperFlowRepository,
  private val computeDispatcher: CoroutineDispatcher = Dispatchers.Default,
  private val clockMs: () -> Long = System::currentTimeMillis,
  private val heardLanguageProvider: (() -> String)? = null,
) : DictationController {

  private val scope = CoroutineScope(SupervisorJob() + computeDispatcher)
  private val _state = MutableStateFlow<SpeechState>(SpeechState.Idle)
  override val state: StateFlow<SpeechState> = _state.asStateFlow()

  private var meterJob: Job? = null
  private var modelLoadJob: Deferred<Result<Unit>>? = null
  private var startedAtMs: Long = 0L

  override suspend fun startDictation() {
    if (_state.value is SpeechState.Recording || _state.value is SpeechState.Transcribing) return
    val settings = repository.settings.first()
    val model = modelStore.catalogue().firstOrNull { it.id == settings.modelId }
      ?: modelStore.catalogue().firstOrNull { it.recommended }
    if (model == null || !modelStore.isInstalled(model.id)) {
      _state.value = SpeechState.Error("Download a speech model in Models first.")
      return
    }

    startedAtMs = clockMs()
    _state.value = SpeechState.Recording(seconds = 0f, level = 0f, silent = false)

    // Record immediately so opening words are captured while the model finishes loading.
    try {
      audioCapture.start {}
    } catch (error: CancellationException) {
      _state.value = SpeechState.Idle
      throw error
    } catch (error: SecurityException) {
      _state.value = SpeechState.Error("Microphone permission is required.")
      return
    } catch (error: Throwable) {
      _state.value = SpeechState.Error(error.message ?: "Microphone could not start.")
      return
    }

    modelLoadJob?.cancel()
    modelLoadJob = if (speechEngine.loadedModelId.value != model.id) {
      scope.async(computeDispatcher) {
        speechEngine.loadModel(model, modelStore.modelDir(model.id))
      }
    } else {
      null
    }

    meterJob?.cancel()
    meterJob = scope.launch {
      var heardVoice = false
      while (isActive && _state.value is SpeechState.Recording) {
        if (!audioCapture.recording.value) {
          stopAndTranscribe()
          break
        }
        val level = audioCapture.levels.value.coerceIn(0f, 1f)
        if (level > SILENCE_THRESHOLD) heardVoice = true
        val elapsedSec = ((clockMs() - startedAtMs) / 1000f).coerceAtLeast(0f)
        val silent = !heardVoice && elapsedSec >= SILENCE_WARNING_SECONDS
        _state.value = SpeechState.Recording(seconds = elapsedSec, level = level, silent = silent)
        delay(METER_INTERVAL_MS)
      }
    }
  }

  override suspend fun stopAndTranscribe(saveToHistory: Boolean): String? {
    if (_state.value !is SpeechState.Recording) return null
    meterJob?.cancel()
    meterJob = null
    val pendingLoad = modelLoadJob
    modelLoadJob = null
    val durationSec = ((clockMs() - startedAtMs) / 1000f).coerceAtLeast(0f)
    _state.value = SpeechState.Transcribing

    val samples = withContext(computeDispatcher) { audioCapture.stop() }
    if (samples.isEmpty()) {
      pendingLoad?.cancel()
      _state.value = SpeechState.Error("No audio captured.")
      return null
    }

    if (pendingLoad != null) {
      val loaded = pendingLoad.await()
      if (loaded.isFailure) {
        _state.value = SpeechState.Error(loaded.exceptionOrNull()?.message ?: "Could not load speech model.")
        return null
      }
    }

    val settings = repository.settings.first()
    val transcribeStart = clockMs()
    val rawResult = withContext(computeDispatcher) {
      speechEngine.transcribe(samples, settings.language)
    }
    if (rawResult.isFailure) {
      _state.value = SpeechState.Error(rawResult.exceptionOrNull()?.message ?: "Transcription failed.")
      return null
    }

    val raw = rawResult.getOrDefault("").trim()
    val detectedLanguage = heardLanguageProvider?.invoke() ?: settings.language
    val cleaned = if (textCleaner is DefaultTextCleaner) {
      textCleaner.clean(raw, settings, detectedLanguage)
    } else {
      textCleaner.clean(raw, settings)
    }
    val elapsedSec = ((clockMs() - transcribeStart) / 1000f).coerceAtLeast(0f)

    if (saveToHistory && cleaned.isNotEmpty() && settings.keepDays != 0) {
      repository.addHistory(
        DictationEntry(
          id = UUID.randomUUID().toString(),
          timestampMs = clockMs(),
          text = cleaned,
          durationSeconds = durationSec,
          elapsedSeconds = elapsedSec,
          language = settings.language,
          modelId = speechEngine.loadedModelId.value ?: settings.modelId,
        ),
      )
    }
    _state.value = SpeechState.Result(text = cleaned, elapsedSeconds = elapsedSec)
    return cleaned.ifEmpty { null }
  }

  override fun cancel() {
    meterJob?.cancel()
    meterJob = null
    modelLoadJob?.cancel()
    modelLoadJob = null
    audioCapture.cancel()
    _state.value = SpeechState.Idle
  }

  companion object {
    private const val METER_INTERVAL_MS = 80L
    private const val SILENCE_THRESHOLD = 0.04f
    private const val SILENCE_WARNING_SECONDS = 3.0f
  }
}
