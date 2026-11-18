package app.nikontether.ftp

import java.io.Closeable
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.SocketTimeoutException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import kotlin.concurrent.thread

data class FtpConfig(
    val port: Int,
    val user: String,
    val password: String,
    val passivePorts: IntRange,
)

/** One STOR as the server received it. [complete] is false when the data connection failed mid-transfer. */
class Upload(val name: String, val file: File, val complete: Boolean)

/** What the camera hears about an upload. Only [RETRY] answers 451, which asks the camera to send it again. */
enum class Outcome { KEPT, IGNORED, RETRY }

/** The upload's file is deleted once [onUpload] returns. */
class FtpServer(
    private val config: FtpConfig,
    private val incomingDir: File,
    private val onUpload: (Upload) -> Outcome,
    private val log: (String) -> Unit,
) {
    private val listener = ServerSocket()
    /** Control, passive and data sockets of every session, so [stop] also cuts transfers in progress. */
    private val open = ConcurrentHashMap.newKeySet<Closeable>()
    private val nextPassivePort = AtomicInteger(0)
    @Volatile private var stopped = false

    @Throws(IOException::class)
    fun start() {
        listener.reuseAddress = true
        try {
            listener.bind(InetSocketAddress(config.port))
        } catch (e: IOException) {
            listener.close()
            throw e
        }
        thread(name = "ftp-accept", isDaemon = true) {
            while (!listener.isClosed) {
                val socket = try {
                    listener.accept()
                } catch (e: IOException) {
                    break
                }
                try {
                    track(socket)
                } catch (e: IOException) {
                    break
                }
                thread(name = "ftp-session", isDaemon = true) {
                    try {
                        Session(socket).run()
                    } catch (e: Exception) {
                        log("session ${socket.remoteSocketAddress} ended: $e")
                    } finally {
                        closeTracked(socket)
                    }
                }
            }
        }
    }

    fun stop() {
        stopped = true
        listener.close()
        open.forEach { it.close() }
    }

    /** Added before [stopped] is read, so a socket opened while [stop] runs is closed by one or the other. */
    private fun <T : Closeable> track(closeable: T): T {
        open += closeable
        if (stopped) {
            closeTracked(closeable)
            throw IOException("server stopped")
        }
        return closeable
    }

    private fun closeTracked(closeable: Closeable) {
        open -= closeable
        closeable.close()
    }

    private inner class Session(private val control: Socket) {
        private val input = control.getInputStream().bufferedReader(Charsets.UTF_8)
        private val output = control.getOutputStream().bufferedWriter(Charsets.UTF_8)
        private var user: String? = null
        private var loggedIn = false
        private var failedLogins = 0
        private var cwd = "/"
        private var passive: ServerSocket? = null
        private val sizes = HashMap<String, Long>()

        fun run() {
            control.keepAlive = true
            reply("220 Nikon Tether ready")
            try {
                while (true) {
                    val line = input.readLine() ?: return
                    val verb = line.substringBefore(' ').uppercase()
                    val arg = line.substringAfter(' ', "").trim()
                    log("<- ${if (verb == "PASS") "PASS ****" else line}")
                    if (!handle(verb, arg)) return
                }
            } finally {
                dropPassive()
            }
        }

        /** Returns false when the session should end. */
        private fun handle(verb: String, arg: String): Boolean {
            if (!loggedIn && verb !in PRE_LOGIN) {
                reply("530 Please log in with USER and PASS")
                return true
            }
            when (verb) {
                "USER" -> {
                    user = arg
                    reply("331 Password required")
                }
                "PASS" -> {
                    loggedIn = user == config.user && arg == config.password
                    if (loggedIn) {
                        reply("230 Logged in")
                        return true
                    }
                    // Same as pyftpdlib on the PC: an 8-digit password on a shared router must not be guessable at line speed.
                    Thread.sleep(FAILED_LOGIN_DELAY_MS)
                    if (++failedLogins >= MAX_LOGIN_ATTEMPTS) {
                        reply("421 Too many failed logins")
                        return false
                    }
                    reply("530 Login incorrect")
                }
                "SYST" -> reply("215 UNIX Type: L8")
                "FEAT" -> reply("211-Features:\r\n EPSV\r\n PASV\r\n SIZE\r\n UTF8\r\n211 End")
                "OPTS" -> reply(if (arg.uppercase().startsWith("UTF8")) "200 UTF8 on" else "501 Option not supported")
                "NOOP" -> reply("200 OK")
                "QUIT" -> {
                    reply("221 Bye")
                    return false
                }
                "PWD", "XPWD" -> reply("257 \"$cwd\" is the current directory")
                // Every upload goes to the same album, so folders are accepted and only remembered for PWD.
                "CWD", "XCWD" -> {
                    cwd = if (arg.startsWith("/")) arg else "${cwd.trimEnd('/')}/$arg"
                    reply("250 OK")
                }
                "CDUP", "XCUP" -> {
                    cwd = cwd.trimEnd('/').substringBeforeLast('/').ifEmpty { "/" }
                    reply("250 OK")
                }
                "TYPE" -> reply(if (arg.firstOrNull()?.uppercaseChar() in setOf('A', 'I')) "200 Type set" else "504 Type not supported")
                "MODE" -> reply(if (arg.uppercase() == "S") "200 OK" else "504 Mode not supported")
                "STRU" -> reply(if (arg.uppercase() == "F") "200 OK" else "504 Structure not supported")
                "PASV" -> passiveMode()
                "EPSV" -> openPassive()?.let { reply("229 Entering Extended Passive Mode (|||$it|)") }
                "STOR" -> store(arg)
                "SIZE" -> {
                    val size = sizes[baseName(arg)]
                    reply(if (size != null) "213 $size" else "550 No such file")
                }
                "LIST", "NLST" -> list()
                else -> reply("502 Command not implemented")
            }
            return true
        }

        private fun passiveMode() {
            val address = control.localAddress as? Inet4Address ?: run {
                dropPassive()
                return reply("425 Use EPSV on IPv6")
            }
            val port = openPassive() ?: return
            val host = address.hostAddress!!.replace('.', ',')
            reply("227 Entering Passive Mode ($host,${port shr 8},${port and 0xff})")
        }

        private fun dropPassive() {
            passive?.let(::closeTracked)
            passive = null
        }

        private fun openPassive(): Int? {
            dropPassive()
            val range = config.passivePorts
            val count = range.last - range.first + 1
            val start = nextPassivePort.getAndIncrement()
            for (i in 0 until count) {
                val port = range.first + Math.floorMod(start + i, count)
                val socket = ServerSocket()
                try {
                    socket.bind(InetSocketAddress(control.localAddress, port))
                    socket.soTimeout = DATA_TIMEOUT_MS
                    passive = track(socket)
                    return port
                } catch (e: IOException) {
                    socket.close()
                }
            }
            reply("425 No passive port free")
            return null
        }

        private fun takePassive(): ServerSocket? {
            val listener = passive ?: run {
                reply("425 Use PASV first")
                return null
            }
            passive = null
            return listener
        }

        /** Only the camera's own address may connect, or anyone on the network could slip in a file without the password. */
        private fun acceptData(listener: ServerSocket): Socket? {
            val deadline = System.currentTimeMillis() + DATA_TIMEOUT_MS
            try {
                while (true) {
                    listener.soTimeout = (deadline - System.currentTimeMillis()).toInt().coerceAtLeast(1)
                    val socket = listener.accept()
                    if (socket.inetAddress == control.inetAddress) {
                        socket.soTimeout = DATA_TIMEOUT_MS
                        return track(socket)
                    }
                    log("refused data connection from ${socket.inetAddress}")
                    socket.close()
                }
            } catch (e: SocketTimeoutException) {
                reply("425 Data connection timed out")
                return null
            } finally {
                closeTracked(listener)
            }
        }

        private fun store(path: String) {
            val name = baseName(path)
            if (name.isEmpty()) {
                reply("501 File name required")
                return
            }
            val listener = takePassive() ?: return
            reply("150 Ready to receive $name")
            val data = acceptData(listener) ?: return
            val file = try {
                File.createTempFile("upload", ".part", incomingDir)
            } catch (e: IOException) {
                closeTracked(data)
                reply("451 Cannot store the upload")
                return
            }
            try {
                val (bytes, complete) = try {
                    receive(data.getInputStream(), file)
                } finally {
                    closeTracked(data)
                }
                log("received $name: $bytes bytes${if (complete) "" else ", connection failed"}")
                when (onUpload(Upload(name, file, complete))) {
                    Outcome.KEPT -> {
                        sizes[name] = bytes
                        reply("226 Transfer complete")
                    }
                    Outcome.IGNORED -> reply("226 Received, not a JPEG")
                    Outcome.RETRY -> reply("451 Upload discarded")
                }
            } finally {
                file.delete()
            }
        }

        private fun receive(input: InputStream, file: File): Pair<Long, Boolean> {
            var bytes = 0L
            file.outputStream().use { out ->
                val buffer = ByteArray(64 * 1024)
                try {
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        out.write(buffer, 0, n)
                        bytes += n
                    }
                } catch (e: IOException) {
                    return bytes to false
                }
            }
            return bytes to true
        }

        private fun list() {
            val listener = takePassive() ?: return
            reply("150 Listing")
            closeTracked(acceptData(listener) ?: return)
            reply("226 Listing complete")
        }

        private fun reply(text: String) {
            log("-> $text")
            output.write(text)
            output.write("\r\n")
            output.flush()
        }
    }

    private companion object {
        val PRE_LOGIN = setOf("USER", "PASS", "QUIT", "SYST", "FEAT", "OPTS", "NOOP")
        const val DATA_TIMEOUT_MS = 30_000
        const val FAILED_LOGIN_DELAY_MS = 3_000L
        const val MAX_LOGIN_ATTEMPTS = 3

        fun baseName(path: String) = path.substringAfterLast('/').substringAfterLast('\\').trim()
    }
}
