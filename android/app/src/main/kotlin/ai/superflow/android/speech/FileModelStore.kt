package ai.superflow.android.speech

import ai.superflow.android.core.DownloadProgress
import ai.superflow.android.core.ModelDescriptor
import ai.superflow.android.core.ModelFile
import ai.superflow.android.core.ModelStore
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.HttpURLConnection.HTTP_CLIENT_TIMEOUT
import java.net.HttpURLConnection.HTTP_OK
import java.net.HttpURLConnection.HTTP_PARTIAL
import java.net.URL
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.security.MessageDigest
import java.util.concurrent.ConcurrentHashMap
import kotlin.time.Duration
import kotlin.time.Duration.Companion.seconds
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.FlowCollector
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * Downloads, checks and deletes speech models.
 *
 * A file only gets its real name after its size and SHA-256 are right. So if a file is there, it is
 * complete, and it is the one that SuperFlow asked for.
 */
class FileModelStore(
  private val root: File,
  private val models: List<ModelDescriptor> = ModelCatalogue.models,
  private val firstPause: Duration = 1.seconds, // Before the second try. It doubles each time.
  private val freeSpace: () -> Long = root::getUsableSpace,
) : ModelStore {
  /** A download cannot go on. The message is for the user. */
  private class DownloadException(message: String) : Exception(message)

  private class Cancelled : Exception()

  private val oneAtATime = ConcurrentHashMap<String, Mutex>()
  private val cancelled = ConcurrentHashMap.newKeySet<String>()

  override fun catalogue(): List<ModelDescriptor> = models

  override fun isInstalled(modelId: String): Boolean {
    val model = models.find { it.id == modelId } ?: return false
    return model.files.all { isComplete(model, it) }
  }

  override fun modelDir(modelId: String): File = File(root, find(modelId).id)

  /**
   * Downloads what is missing when somebody collects the flow. An interrupted download continues
   * where it stopped. To pause, stop collecting. To end it for everyone, call [cancel].
   */
  override fun download(modelId: String): Flow<DownloadProgress> =
    flow {
        val model = find(modelId)
        lock(modelId).withLock {
          cancelled -= modelId
          try {
            fetch(model)
            emit(DownloadProgress.Completed(modelId))
          } catch (_: Cancelled) {
            emit(DownloadProgress.Cancelled(modelId))
          } catch (error: DownloadException) {
            emit(DownloadProgress.Failed(modelId, error.message.orEmpty()))
          }
        }
      }
      .flowOn(Dispatchers.IO)

  /** Ends a running download. What has arrived stays, for the next try. */
  fun cancel(modelId: String) {
    cancelled += modelId
  }

  /** Removes a model, and what is left of unfinished downloads. */
  override suspend fun delete(modelId: String) {
    val folder = modelDir(modelId)
    cancel(modelId)
    lock(modelId).withLock { withContext(Dispatchers.IO) { folder.deleteRecursively() } }
  }

  private fun find(modelId: String) = requireNotNull(models.find { it.id == modelId }) { "No model called $modelId." }

  private fun lock(modelId: String) = oneAtATime.getOrPut(modelId) { Mutex() }

  private fun target(model: ModelDescriptor, file: ModelFile) = File(File(root, model.id), file.name)

  // The SHA-256 is in the name, so parts of two versions can never be mixed.
  private fun unfinished(model: ModelDescriptor, file: ModelFile) =
    File(File(root, model.id), "${file.name}.${file.hash.take(12)}.part")

  private fun isComplete(model: ModelDescriptor, file: ModelFile) = target(model, file).length() == file.sizeBytes

  private suspend fun FlowCollector<DownloadProgress>.fetch(model: ModelDescriptor) {
    val missing = model.files.filterNot { isComplete(model, it) }
    val total = model.totalSizeBytes
    var finished = total - missing.sumOf { it.sizeBytes }

    val folder = File(root, model.id)
    if (!folder.isDirectory && !folder.mkdirs()) throw DownloadException("SuperFlow cannot write to the storage.")
    val stillToCome = missing.sumOf { it.sizeBytes - unfinished(model, it).length() }
    if (freeSpace() < stillToCome + SPARE_SPACE) {
      val needed = (stillToCome + SPARE_SPACE) / 1_000_000
      throw DownloadException("The storage is too full. ${model.name} needs $needed MB of free space.")
    }

    for (file in missing) {
      val part = unfinished(model, file)
      download(model, file, part) { size -> emit(DownloadProgress.Downloading(finished + size, total)) }
      accept(file, part, target(model, file))
      finished += file.sizeBytes
    }
  }

  private suspend fun download(model: ModelDescriptor, file: ModelFile, part: File, report: suspend (Long) -> Unit) {
    var pause = firstPause
    repeat(TRIES) { attempt ->
      if (attempt > 0) {
        delay(pause)
        pause *= 2
      }
      try {
        continueDownload(model, file, part, report)
        if (part.length() == file.sizeBytes) return
      } catch (_: IOException) {
        // The connection broke. What has arrived is in the file, so the next try goes on from there.
      }
    }
    throw DownloadException("The internet connection does not work. Try again later, and the download will continue.")
  }

  private suspend fun continueDownload(
    model: ModelDescriptor,
    file: ModelFile,
    part: File,
    report: suspend (Long) -> Unit,
  ) {
    if (part.length() > file.sizeBytes) part.delete()
    var have = part.length()
    report(have)
    if (have == file.sizeBytes) return

    // This class follows a redirect from https to https, but never to an address without encryption.
    val connection = URL(file.url).openConnection() as HttpURLConnection
    try {
      connection.connectTimeout = TIMEOUT
      connection.readTimeout = TIMEOUT
      connection.setRequestProperty("User-Agent", "SuperFlow")
      connection.setRequestProperty("Accept-Encoding", "identity") // Compressed, the size would be wrong.
      if (have > 0) connection.setRequestProperty("Range", "bytes=$have-")
      val status = connection.responseCode
      when {
        status == HTTP_OK -> have = 0 // The server starts from the beginning.
        status == HTTP_PARTIAL -> {
          if (connection.getHeaderField("Content-Range")?.startsWith("bytes $have-") != true) {
            part.delete()
            return
          }
        }
        status == HTTP_CLIENT_TIMEOUT || status == TOO_MANY_REQUESTS || status >= 500 -> return
        else -> throw DownloadException("This model is not offered any more (error $status).")
      }

      FileOutputStream(part, have > 0).use { output ->
        val input = connection.inputStream
        val block = ByteArray(1 shl 16)
        var reported = have
        while (have < file.sizeBytes) {
          currentCoroutineContext().ensureActive()
          if (model.id in cancelled) throw Cancelled()
          val count = input.read(block, 0, minOf(block.size.toLong(), file.sizeBytes - have).toInt())
          if (count < 0) break
          write(output, block, count)
          have += count
          if (have - reported >= REPORT_EVERY || have == file.sizeBytes) {
            report(have)
            reported = have
          }
        }
        // Without this, a phone that turns off now can end up with a file of the right size but no content.
        output.fd.sync()
      }
    } finally {
      connection.disconnect()
    }
  }

  private fun write(output: FileOutputStream, block: ByteArray, count: Int) {
    try {
      output.write(block, 0, count)
    } catch (_: IOException) {
      throw DownloadException("The storage is full.")
    }
  }

  /** Gives a finished download its real name, but only if it is the right file. */
  private fun accept(file: ModelFile, part: File, target: File) {
    if (sha256(part) != file.hash) {
      part.delete()
      throw DownloadException("${file.name} is not the file that SuperFlow expected, so it was deleted. Try again.")
    }
    Files.move(part.toPath(), target.toPath(), ATOMIC_MOVE)
  }

  private fun sha256(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
      val block = ByteArray(1 shl 16)
      while (true) {
        val count = input.read(block)
        if (count < 0) break
        digest.update(block, 0, count)
      }
    }
    return digest.digest().joinToString("") { "%02x".format(it) }
  }

  private val ModelFile.hash: String
    get() = sha256.removePrefix("sha256:").lowercase()

  private companion object {
    const val TRIES = 5
    const val TIMEOUT = 15_000 // Milliseconds.
    const val TOO_MANY_REQUESTS = 429
    const val SPARE_SPACE = 200_000_000L // Bytes that must stay free, because a full phone stops working.
    const val REPORT_EVERY = 1_000_000L // Bytes.
  }
}
