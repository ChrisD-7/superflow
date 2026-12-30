package ai.superflow.android.core

import java.io.File
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.StateFlow

/** Current state of dictation across the IME bar, Floating Bubble, and Hub UI. */
sealed interface SpeechState {
  data object Idle : SpeechState
  data class Recording(val seconds: Float, val level: Float, val silent: Boolean) : SpeechState
  data object Transcribing : SpeechState
  data class Result(val text: String, val elapsedSeconds: Float) : SpeechState
  data class Error(val message: String) : SpeechState
}

/** 16 kHz mono microphone capture with smoothed RMS levels for waveform rendering. */
interface AudioCapture {
  val recording: StateFlow<Boolean>
  val levels: StateFlow<Float>
  suspend fun start(onChunk: (ShortArray) -> Unit = {})
  suspend fun stop(): FloatArray
  fun cancel()
}

/** On-device speech-to-text inference engine. Never blocks the main/IME thread. */
interface SpeechEngine {
  val loadedModelId: StateFlow<String?>
  /** Language of the last transcript, such as "en", or "" if unknown. Pass it to the text cleanup. */
  val heardLanguage: String
    get() = ""
  suspend fun loadModel(model: ModelDescriptor, modelDir: File): kotlin.Result<Unit>
  suspend fun transcribe(samples16k: FloatArray, language: String = "auto"): kotlin.Result<String>
  suspend fun unload()
}

/** Local model catalogue and SHA-256-verified resumable downloader. */
interface ModelStore {
  fun catalogue(): List<ModelDescriptor>
  fun isInstalled(modelId: String): Boolean
  fun modelDir(modelId: String): File
  fun download(modelId: String): Flow<DownloadProgress>
  suspend fun delete(modelId: String)
}

/** Pure Kotlin text cleanup (fillers, spoken punctuation, dictionary, snippets). */
interface TextCleaner {
  fun clean(raw: String, settings: SuperFlowSettings): String
}

/** Local persistence for settings, history, dictionary replacements, and snippets. */
interface SuperFlowRepository {
  val settings: Flow<SuperFlowSettings>
  val history: Flow<List<DictationEntry>>
  val dictionary: Flow<Map<String, String>>
  val snippets: Flow<Map<String, String>>
  suspend fun addHistory(entry: DictationEntry)
  suspend fun deleteHistory(id: String)
  suspend fun updateSettings(transform: (SuperFlowSettings) -> SuperFlowSettings)
  suspend fun upsertDictionary(wrong: String, right: String)
  suspend fun deleteDictionary(wrong: String)
  suspend fun upsertSnippet(trigger: String, expansion: String)
  suspend fun deleteSnippet(trigger: String)
}

/** Orchestrates capture -> transcribe -> clean -> persist for IME and Floating Bubble. */
interface DictationController {
  val state: StateFlow<SpeechState>
  suspend fun startDictation()
  suspend fun stopAndTranscribe(saveToHistory: Boolean = true): String?
  fun cancel()
}
