package io.remoteanything.mobile

import com.jcraft.jsch.*
import org.json.JSONObject
import java.io.*
import java.security.MessageDigest
import java.util.Base64
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

fun quote(value: String) = "'" + value.replace("'", "'\\''") + "'"
fun sftpPath(value: String) = value.replace("\\","\\\\").replace("*","\\*").replace("?","\\?")

data class Address(val name: String, val host: String, val port: Int, val user: String) {
    val endpoint get() = "[$host]:$port"
    val id get() = "$user@$endpoint"
    fun json() = JSONObject().put("name",name).put("host",host).put("port",port).put("user",user)
}

// JSch invokes check after key exchange but BEFORE credentials are sent. The
// trust decision is tied to this session's exact endpoint, including the port.
private class Pin(private val trust: (String) -> Boolean): HostKeyRepository {
    override fun check(host: String, key: ByteArray): Int {
        val hash = MessageDigest.getInstance("SHA-256").digest(key)
        val fingerprint = "SHA256:" + Base64.getEncoder().withoutPadding().encodeToString(hash)
        return if (trust(fingerprint)) HostKeyRepository.OK else HostKeyRepository.NOT_INCLUDED
    }
    override fun add(key: HostKey?, ui: UserInfo?) = Unit
    override fun remove(host: String?, type: String?) = Unit
    override fun remove(host: String?, type: String?, key: ByteArray?) = Unit
    override fun getKnownHostsRepositoryID() = "RemoteAnything"
    override fun getHostKey() = emptyArray<HostKey>()
    override fun getHostKey(host: String?, type: String?) = emptyArray<HostKey>()
}

class Remote(val address: Address) {
    private val ssh = JSch()
    private val session = ssh.getSession(address.user,address.host,address.port)
    private var shell: ChannelShell? = null
    private var input: OutputStream? = null
    private var service: ChannelExec? = null
    @Volatile var localPort = 0
        private set
    val connected get() = session.isConnected
    val serving get() = service?.isClosed == false && connected && localPort != 0

    fun connect(password: ByteArray, key: ByteArray?, trust: (String) -> Boolean) {
        ssh.hostKeyRepository = Pin(trust)
        session.setConfig("StrictHostKeyChecking","yes")
        session.setConfig("PreferredAuthentications", if (key==null) "password" else "publickey")
        session.serverAliveInterval = 12000
        session.serverAliveCountMax = 3
        try {
            if (key==null) session.setPassword(password) else
                ssh.addIdentity("session",key,null,password.takeIf { it.isNotEmpty() })
            session.connect(25000)
        } finally {
            password.fill(0)
            key?.fill(0)
            ssh.removeAllIdentity()
        }
    }

    fun close() = session.disconnect()

    fun exec(command: String, stdin: String = ""): String {
        val channel = session.openChannel("exec") as ChannelExec
        val timeout = deadlines.schedule({ channel.disconnect() }, 40, TimeUnit.SECONDS)
        return try {
            channel.setCommand(command)
            channel.setInputStream(stdin.byteInputStream())
            val stream = channel.inputStream
            channel.connect(10000)
            val bytes = ByteArrayOutputStream()
            val buffer = ByteArray(16384)
            while (true) {
                val n = stream.read(buffer)
                if (n < 0) break
                check(bytes.size()+n <= 16*1024*1024) { "响应超过 16 MiB" }
                bytes.write(buffer,0,n)
            }
            check(!timeout.isDone) { "操作超时" }
            bytes.toString("UTF-8")
        } finally {
            timeout.cancel(false)
            channel.disconnect()
        }
    }

    fun python(script: String, prefix: String, request: JSONObject? = null): JSONObject {
        val text = exec("python3 -I -u -c " + quote(script), request?.let { "$it\n" } ?: "")
        val line = text.lineSequence().firstOrNull { it.startsWith(prefix) }
            ?: error("请检查服务器 Python 3 和远程命令权限")
        return JSONObject(line.removePrefix(prefix))
    }

    fun <T> files(block: (ChannelSftp) -> T): T {
        val s = session.openChannel("sftp") as ChannelSftp
        try {
            s.connect(12000)
            return block(s)
        } finally { s.disconnect() }
    }

    @Synchronized fun terminal(): Reader? {
        if (shell?.isClosed == false) return null
        val channel = session.openChannel("shell") as ChannelShell
        channel.setPtyType("dumb",80,32,0,0)
        val reader = channel.inputStream.reader()
        input = channel.outputStream
        channel.connect(12000)
        shell = channel
        return reader
    }

    @Synchronized fun send(text: String) {
        check(shell?.isClosed == false) { "终端已断开" }
        val out = checkNotNull(input)
        out.write(text.toByteArray())
        out.flush()
    }

    // Keep the service attached to its own PTY, never kill a PID by name.
    @Synchronized fun startBoard(path: String, env: String, remote: Int, local: Int) {
        stopBoard()
        val channel = session.openChannel("exec") as ChannelExec
        val conda = if (env.isBlank()) "" else "conda run --no-capture-output -n " + quote(env) + " "
        channel.setPty(true)
        channel.setCommand("exec " + conda + "tensorboard --host 127.0.0.1 --port $remote --logdir " + quote(path))
        try {
            channel.connect(10000)
            service = channel
            localPort = session.setPortForwardingL("127.0.0.1",local,"127.0.0.1",remote)
            Thread.sleep(700)
            check(serving) { "启动失败，请检查端口、环境和 TensorBoard 安装" }
        } catch (e: Exception) {
            channel.disconnect()
            stopBoard()
            throw e
        }
    }

    @Synchronized fun stopBoard() {
        runCatching { service?.sendSignal("INT") }
        service?.disconnect()
        service = null
        if (localPort!=0) runCatching { session.delPortForwardingL("127.0.0.1",localPort) }
        localPort = 0
    }

    companion object {
        private val deadlines = Executors.newScheduledThreadPool(1)
    }
}
