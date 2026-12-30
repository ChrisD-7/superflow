package ai.superflow.android.di

import ai.superflow.android.core.DictationController
import ai.superflow.android.core.DictationEntry
import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelStore
import ai.superflow.android.core.SpeechState
import ai.superflow.android.core.SuperFlowRepository
import ai.superflow.android.core.SuperFlowSettings
import java.io.File
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update

/**
 * Lightweight in-memory repository used by Track A / C1 UI until Track B5's
 * Room + DataStore implementation is plugged into [AppContainer].
 */
class InMemorySuperFlowRepository : SuperFlowRepository {
  private val _settings = MutableStateFlow(SuperFlowSettings(modelId = "moonshine-base-int8"))
  private val _history = MutableStateFlow<List<DictationEntry>>(emptyList())

  override val settings: Flow<SuperFlowSettings> = _settings.asStateFlow()
  override val history: Flow<List<DictationEntry>> = _history.asStateFlow()
  override val dictionary: Flow<Map<String, String>> = _settings.map { it.replacements }
  override val snippets: Flow<Map<String, String>> = _settings.map { it.snippets }

  override suspend fun addHistory(entry: DictationEntry) {
    _history.update { listOf(entry) + it }
  }

  override suspend fun deleteHistory(id: String) {
    _history.update { current -> current.filterNot { it.id == id } }
  }

  override suspend fun updateSettings(transform: (SuperFlowSettings) -> SuperFlowSettings) {
    _settings.update(transform)
  }

  override suspend fun upsertDictionary(wrong: String, right: String) {
    val key = wrong.trim()
    if (key.isEmpty()) return
    _settings.update { it.copy(replacements = it.replacements + (key to right.trim())) }
  }

  override suspend fun deleteDictionary(wrong: String) {
    _settings.update { it.copy(replacements = it.replacements - wrong) }
  }

  override suspend fun upsertSnippet(trigger: String, expansion: String) {
    val key = trigger.trim()
    if (key.isEmpty()) return
    _settings.update { it.copy(snippets = it.snippets + (key to expansion)) }
  }

  override suspend fun deleteSnippet(trigger: String) {
    _settings.update { it.copy(snippets = it.snippets - trigger) }
  }
}

/** Curated placeholder catalogue shown in the Hub until Track B3's SHA-256 ModelStore arrives. */
class PlaceholderModelStore(private val rootDir: File) : ModelStore {
  private val curated = listOf(
    ModelDescriptor(
      id = "moonshine-tiny-int8",
      name = "Moonshine Tiny (int8)",
      engine = "sherpa-onnx",
      languages = listOf("en"),
      estimatedRamMb = 140,
      recommended = true,
    ),
    ModelDescriptor(
      id = "whisper-base-int8",
      name = "Whisper Base (int8)",
      engine = "sherpa-onnx",
      languages = listOf("multilingual"),
      estimatedRamMb = 260,
    ),
    ModelDescriptor(
      id = "parakeet-tdt-0.6b-int8",
      name = "Parakeet TDT 0.6B (int8)",
      engine = "sherpa-onnx",
      languages = listOf("en"),
      estimatedRamMb = 720,
    ),
  )

  override fun catalogue(): List<ModelDescriptor> = curated

  override fun isInstalled(modelId: String): Boolean = modelDir(modelId).isDirectory

  override fun modelDir(modelId: String): File = File(rootDir, modelId)

  override fun download(modelId: String): Flow<DownloadProgress> = flow {
    emit(DownloadProgress.Failed(modelId, "On-device model downloader is being wired in Track B3."))
  }

  override suspend fun delete(modelId: String) {
    modelDir(modelId).deleteRecursively()
  }
}

/**
 * Safe placeholder controller so the Voice IME bar, Floating Bubble, and Hub UI can be
 * exercised end-to-end on the emulator before Track B2/B4 audio + ONNX inference lands.
 */
class PlaceholderDictationController(
  private val repository: SuperFlowRepository,
) : DictationController {
  private val _state = MutableStateFlow<SpeechState>(SpeechState.Idle)
  override val state: StateFlow<SpeechState> = _state.asStateFlow()
  private var startedAtMs: Long = 0L

  override suspend fun startDictation() {
    startedAtMs = System.currentTimeMillis()
    _state.value = SpeechState.Recording(seconds = 0f, level = 0.2f, silent = false)
  }

  override suspend fun stopAndTranscribe(saveToHistory: Boolean): String? {
    if (_state.value !is SpeechState.Recording) return null
    val durationSec = ((System.currentTimeMillis() - startedAtMs) / 1000f).coerceAtLeast(0.5f)
    _state.value = SpeechState.Transcribing
    delay(250)
    val modelId = repository.settings.first().modelId
    val sample = "Voice IME ready — waiting for Track B local speech model."
    if (saveToHistory) {
      repository.addHistory(
        DictationEntry(
          id = UUID.randomUUID().toString(),
          timestampMs = System.currentTimeMillis(),
          text = sample,
          durationSeconds = durationSec,
          elapsedSeconds = 0.25f,
          language = "auto",
          modelId = modelId,
        ),
      )
    }
    _state.value = SpeechState.Result(text = sample, elapsedSeconds = 0.25f)
    return sample
  }

  override fun cancel() {
    _state.value = SpeechState.Idle
  }
}
