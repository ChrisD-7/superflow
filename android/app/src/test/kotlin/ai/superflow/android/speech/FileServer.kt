package ai.superflow.android.speech

import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/** A small web server on this computer that can also behave badly. */
class FileServer(private val files: Map<String, ByteArray>) : AutoCloseable {
  class Request(val path: String, val from: Long?)

  private val socket = ServerSocket(0, 50, InetAddress.getLoopbackAddress())
  val requests = CopyOnWriteArrayList<Request>()

  /** Ends the connection after so many bytes, once for each number. */
  val cutAfter = ArrayDeque<Int>()

  /** Answers with these errors first. */
  val errors = ArrayDeque<Int>()
  var ignoresRange = false
  var wrongRange = false

  /** Runs in the middle of each file. */
  var halfway: () -> Unit = {}

  init {
    thread(isDaemon = true) {
      while (!socket.isClosed) runCatching { socket.accept().use(::answer) }
    }
  }

  fun url(path: String) = "http://127.0.0.1:${socket.localPort}/$path"

  private fun answer(client: Socket) {
    val lines = client.getInputStream().bufferedReader().run { generateSequence(::readLine).takeWhile { it.isNotEmpty() }.toList() }
    val path = lines.first().split(' ')[1].removePrefix("/")
    val from = lines.firstOrNull { it.startsWith("Range: ") }?.removePrefix("Range: bytes=")?.removeSuffix("-")?.toLong()
    requests += Request(path, from)
    val output = client.getOutputStream()
    fun head(text: String) = output.write("HTTP/1.1 $text\r\nConnection: close\r\n\r\n".toByteArray())

    errors.removeFirstOrNull()?.let { return head("$it Error\r\nContent-Length: 0") }
    val all = files[path] ?: return head("404 Not Found\r\nContent-Length: 0")
    val start = if (from == null || ignoresRange) 0 else from.toInt()
    val content = all.copyOfRange(start, all.size)
    if (from == null || ignoresRange) {
      head("200 OK\r\nContent-Length: ${content.size}")
    } else {
      val said = if (wrongRange) 0 else start
      head("206 Partial Content\r\nContent-Length: ${content.size}\r\nContent-Range: bytes $said-${all.size - 1}/${all.size}")
    }
    val end = cutAfter.removeFirstOrNull() ?: content.size
    output.write(content, 0, end / 2)
    output.flush()
    halfway()
    output.write(content, end / 2, end - end / 2)
  }

  override fun close() = socket.close()
}
