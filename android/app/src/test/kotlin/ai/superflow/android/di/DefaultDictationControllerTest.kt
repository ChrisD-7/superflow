package ai.superflow.android.di

import ai.superflow.android.core.AudioCapture
import ai.superflow.android.core.DefaultTextCleaner
import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelStore
import ai.superflow.android.core.SpeechEngine
import ai.superflow.android.core.SpeechState
import java.io.File
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class DefaultDictationControllerTest {
  private val dispatcher = StandardTestDispatcher()

  @Test
  fun recordTranscribeCleanAndSaveHistory() = runTest(dispatcher) {
    val repo = InMemorySuperFlowRepository()
    repo.updateSettings {
      it.copy(
        modelId = "moonshine-tiny-int8",
        language = "en",
        removeFillers = true,
        replacements = mapOf("super flow" to "SuperFlow"),
      )
    }
    val fakeAudio = FakeAudioCapture(FloatArray(16_000) { 0.1f })
    val fakeEngine = FakeSpeechEngine("um hello super flow period")
    val fakeStore = FakeModelStore(installed = setOf("moonshine-tiny-int8"))
    val controller = DefaultDictationController(
      audioCapture = fakeAudio,
      speechEngine = fakeEngine,
      modelStore = fakeStore,
      textCleaner = DefaultTextCleaner(),
      repository = repo,
      computeDispatcher = dispatcher,
      clockMs = { 1_000L },
    )

    controller.startDictation()
    assertTrue(controller.state.value is SpeechState.Recording)
    assertEquals(null, fakeEngine.loadedModelId.value) // Model loads in parallel while recording.

    val result = controller.stopAndTranscribe()
    assertEquals("Hello SuperFlow.", result)
    assertEquals("moonshine-tiny-int8", fakeEngine.loadedModelId.value)
    assertEquals(1, repo.history.first().size)
    assertEquals("Hello SuperFlow.", repo.history.first().first().text)
    assertTrue(controller.state.value is SpeechState.Result)
  }

  @Test
  fun missingModelEmitsErrorWithoutStartingMic() = runTest(dispatcher) {
    val repo = InMemorySuperFlowRepository()
    val fakeAudio = FakeAudioCapture(FloatArray(0))
    val controller = DefaultDictationController(
      audioCapture = fakeAudio,
      speechEngine = FakeSpeechEngine("ignored"),
      modelStore = FakeModelStore(installed = emptySet()),
      textCleaner = DefaultTextCleaner(),
      repository = repo,
      computeDispatcher = dispatcher,
    )

    controller.startDictation()
    assertTrue(controller.state.value is SpeechState.Error)
    assertEquals(false, fakeAudio.recording.value)
  }

  @Test
  fun cancelStopsAudioAndResetsToIdle() = runTest(dispatcher) {
    val repo = InMemorySuperFlowRepository()
    repo.updateSettings { it.copy(modelId = "moonshine-tiny-int8") }
    val fakeAudio = FakeAudioCapture(FloatArray(100))
    val controller = DefaultDictationController(
      audioCapture = fakeAudio,
      speechEngine = FakeSpeechEngine("ignored"),
      modelStore = FakeModelStore(installed = setOf("moonshine-tiny-int8")),
      textCleaner = DefaultTextCleaner(),
      repository = repo,
      computeDispatcher = dispatcher,
    )

    controller.startDictation()
    controller.cancel()
    assertEquals(SpeechState.Idle, controller.state.value)
    assertTrue(fakeAudio.cancelled)
    assertNull(controller.stopAndTranscribe())
  }

  @Test
  fun stopAndTranscribeWithoutHistorySkipsPersistence() = runTest(dispatcher) {
    val repo = InMemorySuperFlowRepository()
    repo.updateSettings { it.copy(modelId = "moonshine-tiny-int8", language = "en") }
    val controller = DefaultDictationController(
      audioCapture = FakeAudioCapture(FloatArray(16_000) { 0.1f }),
      speechEngine = FakeSpeechEngine("secret incognito text"),
      modelStore = FakeModelStore(installed = setOf("moonshine-tiny-int8")),
      textCleaner = DefaultTextCleaner(),
      repository = repo,
      computeDispatcher = dispatcher,
    )

    controller.startDictation()
    val result = controller.stopAndTranscribe(saveToHistory = false)
    assertEquals("Secret incognito text.", result)
    assertTrue(repo.history.first().isEmpty())
  }
}

private class FakeAudioCapture(private val output: FloatArray) : AudioCapture {
  private val _recording = MutableStateFlow(false)
  override val recording: StateFlow<Boolean> = _recording.asStateFlow()
  private val _levels = MutableStateFlow(0f)
  override val levels: StateFlow<Float> = _levels.asStateFlow()
  var cancelled = false

  override suspend fun start(onChunk: (ShortArray) -> Unit) {
    _recording.value = true
  }

  override suspend fun stop(): FloatArray {
    _recording.value = false
    return output
  }

  override fun cancel() {
    cancelled = true
    _recording.value = false
  }
}

private class FakeSpeechEngine(private val transcript: String) : SpeechEngine {
  private val _loaded = MutableStateFlow<String?>(null)
  override val loadedModelId: StateFlow<String?> = _loaded.asStateFlow()

  override suspend fun loadModel(model: ModelDescriptor, modelDir: File): Result<Unit> {
    _loaded.value = model.id
    return Result.success(Unit)
  }

  override suspend fun transcribe(samples16k: FloatArray, language: String): Result<String> =
    Result.success(transcript)

  override suspend fun unload() {
    _loaded.value = null
  }
}

private class FakeModelStore(private val installed: Set<String>) : ModelStore {
  override fun catalogue(): List<ModelDescriptor> = listOf(
    ModelDescriptor(id = "moonshine-tiny-int8", name = "Moonshine Tiny", engine = "sherpa-onnx", recommended = true),
  )

  override fun isInstalled(modelId: String): Boolean = modelId in installed

  override fun modelDir(modelId: String): File = File("/tmp/$modelId")

  override fun download(modelId: String): Flow<DownloadProgress> = emptyFlow()

  override suspend fun delete(modelId: String) = Unit
}
