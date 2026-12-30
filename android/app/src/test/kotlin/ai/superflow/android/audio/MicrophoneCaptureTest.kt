package ai.superflow.android.audio

import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.atomic.AtomicInteger
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class MicrophoneCaptureTest {
  /** Sends what the test gives it. An empty block means that the system took the microphone away. */
  private class FakeMicrophone : Microphone {
    val sound = LinkedBlockingQueue<ShortArray>()
    @Volatile var closed = false

    override fun read(block: ShortArray): Int {
      val next = sound.take()
      next.copyInto(block)
      return next.size
    }

    override fun close() {
      closed = true
    }
  }

  private fun loud(size: Int = BLOCK) = ShortArray(size) { if (it % 2 == 0) 16384 else -16384 }

  private fun test(action: suspend () -> Unit) = runBlocking { withTimeout(10.seconds) { action() } }

  @Test
  fun aRecordingIsReturnedAsNumbersFromMinusOneToOne() = test {
    val microphone = FakeMicrophone()
    val capture = MicrophoneCapture(tail = Duration.ZERO) { microphone }
    val chunks = LinkedBlockingQueue<ShortArray>()
    capture.start(chunks::add)
    assertTrue(capture.recording.value)
    microphone.sound.add(shortArrayOf(0, 16384, -32768))
    chunks.take()
    assertTrue(capture.levels.first { it > 0 } <= 1)

    val sound = stopWith(capture, microphone, shortArrayOf(8192))
    assertArrayEquals(floatArrayOf(0f, 0.5f, -1f, 0.25f), sound, 0f)
    assertTrue(microphone.closed)
    assertFalse(capture.recording.value)
    assertEquals(0f, capture.levels.value)
    assertEquals(0, capture.stop().size) // Nothing is left.
  }

  /** The recorder may still wait for sound when stop() comes, so [last] lets it go on. */
  private suspend fun stopWith(capture: MicrophoneCapture, microphone: FakeMicrophone, last: ShortArray) =
    kotlinx.coroutines.coroutineScope {
      val sound = async(start = CoroutineStart.UNDISPATCHED) { capture.stop() }
      microphone.sound.add(last)
      sound.await()
    }

  @Test
  fun aLongRecordingIsComplete() = test {
    val microphone = FakeMicrophone()
    val capture = MicrophoneCapture { microphone }
    val blocks = 20 * SAMPLE_RATE / BLOCK // More than the first buffer holds.
    repeat(blocks) { number -> microphone.sound.add(ShortArray(BLOCK) { number.toShort() }) }
    microphone.sound.add(ShortArray(0))
    capture.start()
    capture.recording.first { !it }
    val sound = capture.stop()
    assertEquals(blocks * BLOCK, sound.size)
    assertEquals((blocks - 1) / 32768f, sound.last())
  }

  @Test
  fun whatWasHeardStaysIfTheSystemTakesTheMicrophone() = test {
    val microphone = FakeMicrophone()
    val capture = MicrophoneCapture { microphone }
    capture.start()
    microphone.sound.add(loud())
    microphone.sound.add(ShortArray(0))
    capture.recording.first { !it }
    assertTrue(microphone.closed)
    assertEquals(BLOCK, capture.stop().size)
  }

  @Test
  fun aForgottenRecordingEnds() = test {
    val microphone = FakeMicrophone()
    repeat(100) { microphone.sound.add(loud()) }
    val capture = MicrophoneCapture(longest = 1.seconds) { microphone }
    capture.start()
    capture.recording.first { !it }
    assertTrue(capture.stop().size in SAMPLE_RATE..SAMPLE_RATE + BLOCK)
  }

  @Test
  fun cancelThrowsTheRecordingAwayAndTheNextOneIsNew() = test {
    val microphones = List(2) { FakeMicrophone() }
    val opened = AtomicInteger()
    val capture =
      MicrophoneCapture(tail = Duration.ZERO) {
        val number = opened.getAndIncrement()
        if (number == 1) assertTrue(microphones[0].closed) // Never two at a time.
        microphones[number]
      }
    capture.start()
    capture.cancel()
    assertFalse(capture.recording.value)
    assertEquals(0, capture.stop().size)

    microphones[0].sound.add(loud()) // The old recorder notices that it was cancelled.
    capture.start()
    assertArrayEquals(floatArrayOf(0.25f), stopWith(capture, microphones[1], shortArrayOf(8192)), 0f)
  }

  @Test
  fun aSecondStartChangesNothing() = test {
    val opened = AtomicInteger()
    val microphone = FakeMicrophone()
    val capture =
      MicrophoneCapture {
        opened.incrementAndGet()
        microphone
      }
    capture.start()
    capture.start()
    capture.cancel()
    microphone.sound.add(loud())
    assertEquals(1, opened.get())
  }

  @Test
  fun aProblemIsToldAndTheNextStartWorks() {
    var allowed = false
    val microphone = FakeMicrophone()
    val capture =
      MicrophoneCapture { if (allowed) microphone else throw AudioCaptureException("Not allowed.") }
    val problem = assertThrows(AudioCaptureException::class.java) { runBlocking { capture.start() } }
    assertEquals("Not allowed.", problem.message)
    assertFalse(capture.recording.value)

    allowed = true
    test { capture.start() }
    assertTrue(capture.recording.value)
    capture.cancel()
    microphone.sound.add(loud())
  }

  @Test
  fun theMicrophoneClosesIfTheCallerGoesAway() = test {
    val microphone = FakeMicrophone()
    val capture = MicrophoneCapture(tail = 60.seconds) { microphone }
    capture.start()
    kotlinx.coroutines.coroutineScope {
      val stopping = launch(Dispatchers.Default, CoroutineStart.UNDISPATCHED) { capture.stop() }
      stopping.cancelAndJoin()
    }
    assertFalse(capture.recording.value)
    microphone.sound.add(loud())
    while (!microphone.closed) Thread.sleep(5)
  }
}
