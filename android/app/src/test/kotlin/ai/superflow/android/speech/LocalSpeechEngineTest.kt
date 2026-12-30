package ai.superflow.android.speech

import ai.superflow.android.audio.SAMPLE_RATE
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelFile
import java.io.File
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.PI
import kotlin.math.sin
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class LocalSpeechEngineTest {
  @get:Rule val folder = TemporaryFolder()

  /** Hears "1", "2" and so on, one word for each piece that is not silent. */
  private class FakeRecognizer(val name: String, val language: String = "") : Recognizer {
    override val longest: Duration = 2.seconds
    val languages = mutableListOf<String>()
    val heard = mutableListOf<FloatArray>()
    val working = AtomicInteger()
    var closed = 0

    override fun hasSpeech(samples: FloatArray) = samples.any { it != 0f }

    override fun recognize(samples: FloatArray, language: String): Heard {
      assertEquals("Two at a time", 1, working.incrementAndGet())
      assertEquals("Used after close", 0, closed)
      Thread.sleep(5)
      languages += language
      heard += samples
      working.decrementAndGet()
      return Heard(" ${languages.size} ", language.ifEmpty { this.language })
    }

    override fun close() {
      closed++
    }
  }

  private val opened = mutableListOf<FakeRecognizer>()
  private var free = Long.MAX_VALUE
  private val engine =
    LocalSpeechEngine({ free }) { model, _ ->
      if (model.id == "broken") throw SpeechException("Broken.")
      FakeRecognizer(model.id, "fr").also { opened += it }
    }

  private fun model(id: String, languages: List<String> = listOf("en", "fr")) =
    ModelDescriptor(id, id, "test", languages, 100, listOf(ModelFile("tokens.txt", "", 3, "")))

  private fun load(model: ModelDescriptor) = runBlocking {
    File(folder.root, "tokens.txt").writeText("abc")
    engine.loadModel(model, folder.root)
  }

  private fun transcribe(sound: FloatArray, language: String = "auto") = runBlocking { engine.transcribe(sound, language) }

  private fun speech(seconds: Double) = FloatArray((seconds * SAMPLE_RATE).toInt()) { 0.5f }

  private fun message(result: Result<*>) = result.exceptionOrNull()!!.message!!

  @Test
  fun oneModelReplacesTheOther() {
    assertTrue(load(model("a")).isSuccess)
    assertTrue(load(model("a")).isSuccess)
    assertEquals(1, opened.size)
    assertTrue(load(model("b")).isSuccess)
    assertEquals("b", engine.loadedModelId.value)
    assertEquals(listOf(1, 0), opened.map { it.closed })
  }

  @Test
  fun aModelThatCannotStartLeavesNothingBehind() {
    load(model("a"))
    assertEquals("Broken.", message(load(model("broken"))))
    assertNull(engine.loadedModelId.value)
    assertEquals("No speech model is loaded.", message(transcribe(speech(1.0))))
    assertTrue(load(model("a")).isSuccess)
  }

  @Test
  fun aModelThatIsTooBigOrNotCompleteIsNotOpened() {
    free = 99_000_000
    assertTrue("memory" in message(load(model("a"))))
    free = 100_000_000
    val incomplete = model("a").copy(files = listOf(ModelFile("tokens.txt", "", 4, "")))
    assertTrue("not complete" in message(load(incomplete)))
    assertTrue(opened.isEmpty())
  }

  @Test
  fun longSoundIsReadInPiecesAndSilenceIsLeftOut() {
    load(model("a"))
    assertEquals("1", transcribe(speech(1.0)).getOrThrow())
    val words = transcribe(speech(1.5) + FloatArray(SAMPLE_RATE * 9) + speech(3.0)).getOrThrow()
    val pieces = opened.single().heard.drop(1)
    assertEquals((2..pieces.size + 1).joinToString(" "), words)
    assertEquals((4.5 * SAMPLE_RATE).toInt(), pieces.sumOf { piece -> piece.count { it != 0f } }) // No speech is lost.
    assertTrue(pieces.sumOf { it.size } < 9 * SAMPLE_RATE) // Most of the silence is.
    assertEquals("", transcribe(FloatArray(SAMPLE_RATE)).getOrThrow())
    assertEquals("", transcribe(FloatArray(0)).getOrThrow())
    assertEquals("", transcribe(speech(0.05)).getOrThrow())
  }

  @Test
  fun theLanguageIsOnlySetIfTheModelKnowsIt() {
    load(model("a"))
    for (language in listOf("en", "auto", "xx")) transcribe(speech(1.0), language)
    assertEquals(listOf("en", "", ""), opened.last().languages)
    assertEquals("fr", engine.heardLanguage) // The model found it out.

    load(model("english", listOf("en")))
    transcribe(speech(1.0), "fr")
    assertEquals("en", engine.heardLanguage)
  }

  @Test
  fun manyCallersWaitForEachOther() {
    load(model("a"))
    val texts = runBlocking { List(10) { async { engine.transcribe(speech(1.0)).getOrThrow() } }.awaitAll() }
    assertEquals((1..10).toList(), texts.map { it.toInt() }.sorted())
  }

  @Test
  fun unloadGivesTheMemoryBackOnce() {
    load(model("a"))
    runBlocking { repeat(2) { engine.unload() } }
    assertNull(engine.loadedModelId.value)
    assertEquals(1, opened.single().closed)
  }

  private fun tone(seconds: Double) = FloatArray((seconds * SAMPLE_RATE).toInt()) { (sin(2 * PI * 440 * it / SAMPLE_RATE) / 2).toFloat() }

  @Test
  fun longSoundIsCutInItsPauses() {
    val pause = FloatArray(SAMPLE_RATE / 2)
    val samples = tone(20.0) + pause + tone(15.0) + pause + tone(25.0) + pause + tone(5.0)
    val pieces = splitAtPauses(samples, 30.seconds)
    assertEquals(4, pieces.size)
    assertEquals(samples.indices.toList(), pieces.flatten())
    for (piece in pieces.dropLast(1)) {
      assertTrue((piece.last - 1600..piece.last + 1600).all { samples[it] == 0f })
    }
  }

  @Test
  fun cuttingWorksWithoutAnyPause() {
    for (seconds in listOf(0.2, 30.0, 30.01, 300.0)) {
      val samples = tone(seconds)
      val pieces = splitAtPauses(samples, 30.seconds)
      assertEquals(samples.size, pieces.sumOf { it.count() })
      assertTrue(pieces.all { it.count() in 1..30 * SAMPLE_RATE })
      assertTrue(pieces.zipWithNext().all { (one, next) -> one.last + 1 == next.first })
    }
    assertEquals(1, splitAtPauses(FloatArray(0), 30.seconds).size)
  }
}
