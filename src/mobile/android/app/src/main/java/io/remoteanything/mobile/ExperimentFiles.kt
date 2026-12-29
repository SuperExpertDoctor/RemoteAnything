package io.remoteanything.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStream
import java.util.Base64

// Only opaque archive IDs are accepted. Remote names never become local paths.
// Write each immutable snapshot before atomically replacing the small catalog.
class ExperimentFiles(private val root: File) {
    private val id = Regex("[rw][a-f0-9]{24}")
    private val limit = 1024 * 1024

    private fun files() = root.listFiles()?.filter { id.matches(it.name) } ?: emptyList()
    private fun target(key: String, prefix: Char): File {
        require(id.matches(key) && key.startsWith(prefix))
        return File(root, key)
    }

    fun call(action: String, data: JSONObject): String = synchronized(ExperimentFiles::class.java) {
        check(root.isDirectory || root.mkdirs())
        val key = data.optString("key")
        when (action) {
            "files" -> JSONArray(files().map { JSONArray(listOf(it.name, it.length())) }).toString()
            "read", "write" -> {
                val index = key == "index"
                val dest = if (index) File(root, "index") else target(key, 'r')
                val max = if (index) 262144 else limit
                check(dest.length() <= max)
                if (action == "read") {
                    if (!dest.exists() && index) "null" else dest.readText()
                } else {
                    val value = data.getString("value").toByteArray()
                    check(value.size <= max)
                    val obj = JSONObject(value.toString(Charsets.UTF_8))
                    check(obj.optInt("version") == 1)
                    if (index) {
                        val rev = if (dest.exists()) JSONObject(dest.readText()).getInt("revision") else 0
                        check(obj.getInt("revision") == rev + 1)
                    } else {
                        val existing = files()
                        check(!dest.exists() && existing.size < 192 && existing.sumOf { it.length() } + value.size <= 1024L * limit)
                    }
                    val pending = File(root, "pending")
                    FileOutputStream(pending).use { it.write(value); it.fd.sync() }
                    check(pending.renameTo(dest))
                    "true"
                }
            }
            "weight" -> {
                val dest = target(key, 'w')
                val offset = data.getInt("offset")
                val size = data.getInt("size")
                check(size in 1..(512 * limit) && offset in 0 until size && dest.length() == offset.toLong())
                val chunk = Base64.getDecoder().decode(data.getString("chunk"))
                check(chunk.size == minOf(limit, size-offset))
                if (offset == 0) {
                    val existing = files()
                    check(existing.size < 192 && existing.sumOf { it.length() } + size <= 1024L * limit)
                    check(root.usableSpace > size + 8L * limit && dest.createNewFile())
                }
                FileOutputStream(dest, true).use {
                    it.write(chunk)
                    if (offset + chunk.size == size) it.fd.sync()
                }
                dest.length().toString()
            }
            "delete" -> {
                require(id.matches(key))
                val file = File(root, key)
                check(!file.exists() || file.delete())
                "true"
            }
            else -> error("请求无效")
        }
    }

    fun export(data: JSONObject, out: OutputStream) {
        val key = data.optString("key")
        if (key.isEmpty()) {
            val bytes = data.getString("value").toByteArray()
            require(bytes.size <= limit)
            out.write(bytes)
        } else {
            val file = target(key, 'w')
            require(file.length() == data.getLong("size"))
            file.inputStream().use { it.copyTo(out) }
        }
    }
}

fun Server.experimentResources(): String {
    val samples = JSONArray()
    for (s in history.toList().takeLast(120)) {
        val gpu = s.gpus.map { it.load }.filter { it in 0..100 }.average()
        val used = s.gpus.map { it.used }.filter { it >= 0 }.takeIf { it.isNotEmpty() }?.sum()
        samples.put(JSONArray().put(s.time).put(s.rates[0].takeIf { it in 0.0..100.0 })
            .put(s.memory[0] / 1048576.0).put(gpu.takeIf { it.isFinite() }).put(used))
    }
    return samples.toString()
}
