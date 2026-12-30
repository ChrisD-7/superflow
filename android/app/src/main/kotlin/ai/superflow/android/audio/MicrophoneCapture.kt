package ai.superflow.android.audio

import ai.superflow.android.core.AudioCapture
import kotlin.time.Duration
import kotlin.time.Duration.Companion.milliseconds
import kotlin.time.Duration.Companion.minutes
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** The microphone cannot be used. The message is for the user. */
class AudioCaptureException(message: String, cause: Throwable? = null) : Exception(message, cause)

/** An open microphone that sends 16 kHz mono sound. */
interface Microphone : AutoCloseable {
  /** Waits for sound and returns how many samples came, or 0 or less when no more will come. */
  fun read(block: ShortArray): Int
}

/**
 * Records in the background until [stop] or [cancel].
 *
 * A recording can also end on its own: a phone call took the microphone, a headset was removed, or
 * [longest] was reached. [recording] then becomes false, and [stop] still returns what was heard.
 */
class MicrophoneCapture(
  private val longest: Duration = 10.minutes,
  private val tail: Duration = 150.milliseconds, // Keep listening after Stop, so the last word is not cut.
  private val background: CoroutineDispatcher = Dispatchers.IO,
  private val openMicrophone: () -> Microphone,
) : AudioCapture {
  private class Session {
    val sound = SoundBuffer()
    val opened = CompletableDeferred<Unit>()
    @Volatile var ended = false
    lateinit var job: Job
  }

  private val scope = CoroutineScope(SupervisorJob() + background)
  private val oneAtATime = Mutex()
  private var lastJob: Job? = null // Only touched inside of oneAtATime.
  @Volatile private var session: Session? = null

  private val _recording = MutableStateFlow(false)
  override val recording: StateFlow<Boolean> = _recording.asStateFlow()
  private val _levels = MutableStateFlow(0f)
  override val levels: StateFlow<Float> = _levels.asStateFlow()

  /**
   * Returns as soon as the microphone is open. [onChunk] gets each block on a background thread,
   * and must not throw.
   *
   * @throws AudioCaptureException if the microphone cannot be used.
   */
  override suspend fun start(onChunk: (ShortArray) -> Unit) =
    oneAtATime.withLock {
      if (session?.ended == false) return@withLock // It already records.
      val next = Session()
      val previous = lastJob
      session = next // From here on, cancel() works.
      next.job =
        scope.launch {
          previous?.join() // The microphone must be free before it is opened again.
          record(next, onChunk)
        }
      lastJob = next.job
      endIfInterrupted(next) { next.opened.await() }
    }

  override suspend fun stop(): FloatArray =
    oneAtATime.withLock {
      val current = session ?: return@withLock FloatArray(0)
      endIfInterrupted(current) {
        if (!current.ended) delay(tail)
        current.ended = true
        current.job.join()
        // Not the same if cancel() came in the meantime.
        if (session !== current) return@endIfInterrupted FloatArray(0)
        session = null
        withContext(background) { current.sound.toFloats() }
      }
    }

  /** Throws the recording away. Never waits, so the main thread may call it. */
  override fun cancel() {
    session?.ended = true
    session = null
    _recording.value = false
    _levels.value = 0f
  }

  /** Makes sure that the microphone never stays on because a caller went away or an error came. */
  private suspend fun <T> endIfInterrupted(current: Session, action: suspend () -> T): T {
    try {
      return action()
    } catch (error: Exception) {
      current.ended = true
      if (session === current) cancel()
      throw error
    }
  }

  private fun record(current: Session, onChunk: (ShortArray) -> Unit) {
    try {
      openMicrophone().use { microphone ->
        if (session === current) _recording.value = true
        current.opened.complete(Unit)
        listen(current, microphone, onChunk)
      }
    } catch (error: AudioCaptureException) {
      current.opened.completeExceptionally(error)
    } finally {
      current.ended = true
      current.opened.complete(Unit)
      if (session === current || session == null) {
        _recording.value = false
        _levels.value = 0f
      }
    }
  }

  private fun listen(current: Session, microphone: Microphone, onChunk: (ShortArray) -> Unit) {
    val meter = LevelMeter()
    val block = ShortArray(BLOCK)
    val limit = longest.inWholeSeconds * SAMPLE_RATE
    while (!current.ended && current.sound.size < limit) {
      val count = microphone.read(block)
      if (count <= 0) return
      current.sound.add(block, count)
      if (session === current) _levels.value = meter.add(block, count)
      onChunk(block.copyOf(count))
    }
  }
}
