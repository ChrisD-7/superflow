package ai.superflow.android.speech

import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.DownloadProgress.Cancelled
import ai.superflow.android.core.DownloadProgress.Completed
import ai.superflow.android.core.DownloadProgress.Downloading
import ai.superflow.android.core.DownloadProgress.Failed
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelFile
import java.io.File
import java.security.MessageDigest
import kotlin.random.Random
import kotlin.time.Duration
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class FileModelStoreTest {
  @get:Rule val folder = TemporaryFolder()

  private val encoder = Random(1).nextBytes(3_000_000)
  private val tokens = "a 0\nb 1\n".toByteArray()
  private val server = FileServer(mapOf("encoder" to encoder, "tokens" to tokens))
  private val root by lazy { File(folder.root, "models") }

  @After fun close() = server.close()

  private fun sha256(content: ByteArray) =
    MessageDigest.getInstance("SHA-256").digest(content).joinToString("") { "%02x".format(it) }

  private fun file(name: String, content: ByteArray, sha256: String = sha256(content)) =
    ModelFile(name, server.url(name), content.size.toLong(), sha256)

  private fun store(
    vararg files: ModelFile = arrayOf(file("encoder", encoder), file("tokens", tokens)),
    freeSpace: Long = Long.MAX_VALUE,
  ) =
    FileModelStore(root, listOf(ModelDescriptor("tiny", "Tiny", "test", files = files.toList())), Duration.ZERO) {
      freeSpace
    }

  private fun FileModelStore.fetch(): List<DownloadProgress> = runBlocking { download("tiny").toList() }

  private fun FileModelStore.names() = modelDir("tiny").list().orEmpty().toSet()

  private fun assertInstalled(store: FileModelStore) {
    assertTrue(store.isInstalled("tiny"))
    assertEquals(setOf("encoder", "tokens"), store.names())
    assertArrayEquals(encoder, File(store.modelDir("tiny"), "encoder").readBytes())
  }

  @Test
  fun aModelIsDownloadedOnce() {
    val store = store()
    assertFalse(store.isInstalled("tiny"))
    val steps = store.fetch()
    assertInstalled(store)

    assertEquals(Completed("tiny"), steps.last())
    val sizes = steps.dropLast(1).map { it as Downloading }
    assertTrue(sizes.all { it.bytesTotal == 3_000_008L })
    assertEquals(sizes.map { it.bytesDone }.sorted(), sizes.map { it.bytesDone })
    assertEquals(3_000_008L, sizes.last().bytesDone)

    assertEquals(listOf(Completed("tiny")), store.fetch())
    assertEquals(2, server.requests.size)
  }

  @Test
  fun aBrokenConnectionGoesOnWhereItStopped() {
    server.cutAfter += listOf(1_000_000, 500_000)
    val store = store()
    store.fetch()
    assertInstalled(store)
    assertEquals(listOf(null, 1_000_000L, 1_500_000L, null), server.requests.map { it.from })
  }

  @Test
  fun aLaterDownloadGoesOnToo() {
    server.cutAfter += List(5) { 100_000 }
    val message = (store().fetch().last() as Failed).message
    assertTrue(message, "internet" in message)
    assertFalse(store().isInstalled("tiny"))

    val store = store()
    assertEquals(500_000L, (store.fetch().first() as Downloading).bytesDone)
    assertInstalled(store)
  }

  @Test
  fun aServerThatCannotContinueStartsAgain() {
    server.cutAfter += 1_000_000
    server.ignoresRange = true
    val store = store()
    store.fetch()
    assertInstalled(store)
  }

  @Test
  fun aServerThatSendsTheWrongPieceIsNotTrusted() {
    server.cutAfter += 1_000_000
    server.wrongRange = true
    val store = store()
    store.fetch()
    assertInstalled(store)
  }

  @Test
  fun aServerWithAShortProblemIsAskedAgain() {
    server.errors += listOf(503, 429)
    val store = store()
    store.fetch()
    assertInstalled(store)
  }

  @Test
  fun aFileThatIsGoneIsNotAskedForAgain() {
    val store = store(ModelFile("lost", server.url("lost"), 10, sha256(tokens)))
    val message = (store.fetch().last() as Failed).message
    assertTrue(message, "404" in message)
    assertEquals(1, server.requests.size)
  }

  @Test
  fun aWrongFileIsDeletedAndNeverInstalled() {
    val store = store(file("encoder", encoder, sha256(tokens)))
    val message = (store.fetch().last() as Failed).message
    assertTrue(message, "not the file" in message)
    assertFalse(store.isInstalled("tiny"))
    assertEquals(emptySet<String>(), store.names())
  }

  @Test
  fun theSha256MayHaveItsNameInFront() {
    val store = store(file("tokens", tokens, "sha256:" + sha256(tokens).uppercase()))
    assertEquals(Completed("tiny"), store.fetch().last())
  }

  @Test
  fun aFullPhoneIsNoticedBeforeTheDownload() {
    val message = (store(freeSpace = 202_000_000).fetch().last() as Failed).message
    assertTrue(message, "203 MB" in message)
    assertTrue(server.requests.isEmpty())
  }

  @Test
  fun cancelKeepsWhatHasArrived() {
    val store = store()
    server.halfway = {
      // On a slow computer, the cancel can otherwise come before the first byte is saved.
      while (store.modelDir("tiny").listFiles().orEmpty().none { it.length() > 0 }) Thread.sleep(1)
      store.cancel("tiny")
    }
    assertEquals(Cancelled("tiny"), store.fetch().last())
    assertFalse(store.isInstalled("tiny"))

    server.halfway = {}
    store.fetch()
    assertInstalled(store)
    assertTrue(server.requests[1].from!! > 0)
  }

  @Test
  fun aCallerThatGoesAwayStopsTheDownload() {
    val store = store()
    runBlocking { store.download("tiny").first { it is Downloading && it.bytesDone > 0 } }
    assertFalse(store.isInstalled("tiny"))
    store.fetch()
    assertInstalled(store)
  }

  @Test
  fun twoCallersDoNotDisturbEachOther() {
    val store = store()
    val ends = runBlocking { List(2) { async { store.download("tiny").toList().last() } }.awaitAll() }
    assertEquals(List(2) { Completed("tiny") }, ends)
    assertInstalled(store)
    assertEquals(2, server.requests.size)
  }

  @Test
  fun deleteRemovesEverythingEvenDuringADownload() {
    val store = store()
    store.fetch()
    runBlocking { store.delete("tiny") }
    assertFalse(store.isInstalled("tiny"))
    assertFalse(store.modelDir("tiny").exists())

    server.halfway = { Thread.sleep(200) }
    runBlocking {
      val download = async { store.download("tiny").toList().last() }
      while (store.names().isEmpty()) kotlinx.coroutines.delay(5)
      store.delete("tiny")
      assertEquals(Cancelled("tiny"), download.await())
    }
    assertFalse(store.modelDir("tiny").exists())
  }

  @Test
  fun aModelNobodyKnowsIsNotInstalled() {
    assertFalse(store().isInstalled(""))
    assertFalse(store().isInstalled("../tiny"))
  }

  @Test
  fun theCatalogueIsComplete() {
    val models = ModelCatalogue.models
    assertEquals(models.size, models.map { it.id }.toSet().size)
    assertEquals(1, models.count { it.recommended })
    assertEquals(models.map { it.id }.toSet(), ModelCatalogue.credits.keys)
    for (model in models) {
      assertTrue(model.id, model.id.matches(Regex("[a-z0-9.-]+")))
      assertTrue(model.id, model.estimatedRamMb > 0)
      val names = model.files.map { it.name }
      assertEquals(names.size, names.toSet().size)
      assertTrue(names.containsAll(listOf(ModelCatalogue.TOKENS, ModelCatalogue.SPEECH_DETECTOR)))
      for (file in model.files) {
        assertTrue(file.url, file.url.matches(Regex("https://huggingface\\.co/[^/]+/[^/]+/resolve/[0-9a-f]{40}/[^/]+")))
        assertTrue(file.url, file.sha256.matches(Regex("[0-9a-f]{64}")))
      }
    }
  }
}
