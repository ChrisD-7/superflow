package ai.superflow.android.core

/** One saved dictation entry. */
data class DictationEntry(
  val id: String,
  val timestampMs: Long,
  val text: String,
  val durationSeconds: Float = 0f,
  val elapsedSeconds: Float = 0f,
  val language: String = "auto",
  val modelId: String = "",
)

/** A single verifiable file inside a speech model download. */
data class ModelFile(
  val name: String,
  val url: String,
  val sizeBytes: Long,
  val sha256: String,
)

/** Metadata for a local on-device ASR model. */
data class ModelDescriptor(
  val id: String,
  val name: String,
  val engine: String,
  val languages: List<String> = emptyList(),
  val estimatedRamMb: Int = 0,
  val files: List<ModelFile> = emptyList(),
  val recommended: Boolean = false,
) {
  val totalSizeBytes: Long
    get() = files.sumOf(ModelFile::sizeBytes)
}

/** Progress snapshot emitted while downloading a speech model. */
sealed interface DownloadProgress {
  data class Downloading(val bytesDone: Long, val bytesTotal: Long) : DownloadProgress
  data class Completed(val modelId: String) : DownloadProgress
  data class Failed(val modelId: String, val message: String) : DownloadProgress
  data class Cancelled(val modelId: String) : DownloadProgress
}

/** User-configurable SuperFlow preferences shared across Hub, IME, and Floating Bubble. */
data class SuperFlowSettings(
  val modelId: String = "",
  val language: String = "auto",
  val removeFillers: Boolean = true,
  val spokenPunctuation: Boolean = true,
  val autoStopOnSilence: Boolean = false,
  val floatingBubbleEnabled: Boolean = false,
  val keepDays: Int? = 30,
  val darkTheme: Boolean = true,
  val replacements: Map<String, String> = emptyMap(),
  val snippets: Map<String, String> = emptyMap(),
)
