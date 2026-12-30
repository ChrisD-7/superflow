package ai.superflow.android

import android.app.Application
import android.content.ComponentCallbacks2
import ai.superflow.android.audio.AndroidMicrophone
import ai.superflow.android.audio.MicrophoneCapture
import ai.superflow.android.core.DefaultTextCleaner
import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.SpeechState
import ai.superflow.android.data.LocalRepository
import ai.superflow.android.di.AppContainer
import ai.superflow.android.di.DefaultDictationController
import ai.superflow.android.speech.FileModelStore
import ai.superflow.android.speech.LocalSpeechEngine
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** Holds the shared [AppContainer] and app-scoped model download manager. */
class SuperFlowApplication : Application() {
  lateinit var container: AppContainer
    private set

  private val appScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
  private val downloadJobs = mutableMapOf<String, Job>()
  private val _downloads = MutableStateFlow<Map<String, DownloadProgress>>(emptyMap())
  val downloads: StateFlow<Map<String, DownloadProgress>> = _downloads.asStateFlow()

  private lateinit var fileModelStore: FileModelStore
  private lateinit var speechEngine: LocalSpeechEngine
  private lateinit var dictationController: DefaultDictationController

  override fun onCreate() {
    super.onCreate()
    val repository = LocalRepository.open(applicationContext)
    fileModelStore = FileModelStore(noBackupFilesDir.resolve("models"))
    val audioCapture = MicrophoneCapture { AndroidMicrophone.open(applicationContext) }
    speechEngine = LocalSpeechEngine({ LocalSpeechEngine.freeMemory(applicationContext) })
    val textCleaner = DefaultTextCleaner()
    dictationController = DefaultDictationController(
      audioCapture = audioCapture,
      speechEngine = speechEngine,
      modelStore = fileModelStore,
      textCleaner = textCleaner,
      repository = repository,
      heardLanguageProvider = { speechEngine.heardLanguage },
    )
    container = AppContainer(
      appContext = applicationContext,
      audioCapture = audioCapture,
      speechEngine = speechEngine,
      modelStore = fileModelStore,
      textCleaner = textCleaner,
      repository = repository,
      dictationController = dictationController,
    )
  }

  override fun onTrimMemory(level: Int) {
    super.onTrimMemory(level)
    if (level >= ComponentCallbacks2.TRIM_MEMORY_BACKGROUND) {
      val state = dictationController.state.value
      if (state !is SpeechState.Recording && state !is SpeechState.Transcribing) {
        appScope.launch { speechEngine.unload() }
      }
    }
  }

  /** Starts a resumable model download in an app-scoped coroutine so it outlives the Models screen. */
  fun startModelDownload(modelId: String) {
    if (downloadJobs[modelId]?.isActive == true) return
    _downloads.update { it + (modelId to DownloadProgress.Downloading(0L, 1L)) }
    downloadJobs[modelId] = appScope.launch {
      fileModelStore.download(modelId).collect { progress ->
        _downloads.update { it + (modelId to progress) }
      }
    }
  }

  fun cancelModelDownload(modelId: String) {
    fileModelStore.cancel(modelId)
    downloadJobs.remove(modelId)?.cancel()
    _downloads.update { it + (modelId to DownloadProgress.Cancelled(modelId)) }
  }
}
