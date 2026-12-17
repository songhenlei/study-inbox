package org.studyinbox.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.studyinbox.mobile.core.HttpRequest
import org.studyinbox.mobile.core.TransportException
import java.io.ByteArrayOutputStream
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** 服务端在第二条请求写到旧连接上时把连接 RST 掉，客户端应换新连接再成功一次。 */
class AndroidHttpTransportTest {
    @Test
    fun closedKeepAliveIsRetriedOnANewConnection() {
        val ready = CountDownLatch(1)
        val done = CountDownLatch(1)
        val failure = AtomicReference<Throwable>()
        val server = ServerSocket(0)
        val thread = Thread {
            try {
                server.soTimeout = 8_000
                server.accept().use { first ->
                    first.soTimeout = 8_000
                    readHttp(first)
                    writeHttp(first, "one")
                    ready.countDown()
                    val next = first.getInputStream().read()
                    if (next >= 0) first.setSoLinger(true, 0)
                    first.close()
                }
                server.accept().use { second ->
                    second.soTimeout = 8_000
                    readHttp(second)
                    writeHttp(second, "two")
                }
            } catch (error: Throwable) {
                failure.set(error)
            } finally {
                ready.countDown()
                done.countDown()
                server.close()
            }
        }
        thread.isDaemon = true
        thread.start()
        try {
            val transport = AndroidHttpTransport()
            val port = server.localPort
            val first = transport.execute(post(port, """{"n":1}"""))
            assertEquals(200, first.status)
            assertEquals("one", first.body)
            assertTrue(ready.await(5, TimeUnit.SECONDS))
            val second = transport.execute(post(port, """{"n":2}"""))
            assertEquals(200, second.status)
            assertEquals("two", second.body)
            assertTrue(done.await(5, TimeUnit.SECONDS))
            val error = failure.get()
            if (error != null) throw AssertionError("server failed", error)
        } finally {
            server.close()
            thread.join(2_000)
        }
    }

    @Test
    fun timeoutIsNotRetried() {
        val server = ServerSocket(0)
        val thread = Thread {
            try {
                server.soTimeout = 4_000
                server.accept().use { socket ->
                    socket.soTimeout = 4_000
                    readHttp(socket)
                    Thread.sleep(2_000)
                }
            } catch (_: Throwable) {
            } finally {
                server.close()
            }
        }
        thread.isDaemon = true
        thread.start()
        try {
            val transport = AndroidHttpTransport()
            val started = System.nanoTime()
            val error = runCatching {
                transport.execute(post(server.localPort, """{"n":1}""").copy(timeoutMs = 400))
            }.exceptionOrNull()
            val elapsedMs = (System.nanoTime() - started) / 1_000_000
            assertTrue(error is TransportException)
            assertTrue("timeout was retried, elapsed ${elapsedMs}ms", elapsedMs < 700)
        } finally {
            server.close()
            thread.join(2_000)
        }
    }

    private fun post(port: Int, body: String) = HttpRequest(
        method = "POST",
        url = "http://127.0.0.1:$port/api/device/sync",
        body = body,
        timeoutMs = 4_000,
    )

    private fun readHttp(socket: Socket) {
        val input = socket.getInputStream()
        val header = ByteArrayOutputStream()
        while (true) {
            val next = input.read()
            if (next < 0) return
            header.write(next)
            val size = header.size()
            val bytes = header.toByteArray()
            if (size >= 4 && bytes[size - 4] == '\r'.code.toByte() && bytes[size - 3] == '\n'.code.toByte() &&
                bytes[size - 2] == '\r'.code.toByte() && bytes[size - 1] == '\n'.code.toByte()
            ) {
                break
            }
            if (size > 65_536) error("header too large")
        }
        val text = header.toString(StandardCharsets.ISO_8859_1)
        val length = Regex("(?i)Content-Length: (\\d+)").find(text)?.groupValues?.get(1)?.toInt() ?: 0
        var left = length
        val buffer = ByteArray(4096)
        while (left > 0) {
            val count = input.read(buffer, 0, minOf(buffer.size, left))
            if (count < 0) return
            left -= count
        }
    }

    private fun writeHttp(socket: Socket, body: String) {
        val payload = body.toByteArray(StandardCharsets.UTF_8)
        val head = "HTTP/1.1 200 OK\r\nContent-Length: ${payload.size}\r\nContent-Type: text/plain\r\nConnection: keep-alive\r\n\r\n"
        val output = socket.getOutputStream()
        output.write(head.toByteArray(StandardCharsets.US_ASCII))
        output.write(payload)
        output.flush()
    }
}
