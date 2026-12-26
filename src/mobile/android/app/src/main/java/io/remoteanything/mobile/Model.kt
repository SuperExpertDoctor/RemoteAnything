package io.remoteanything.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.util.TreeMap

object Core {
    init { System.loadLibrary("metrics") }
    external fun curve(points: DoubleArray, limit: Int, smoothing: Double): DoubleArray
    external fun rates(previous: DoubleArray, current: DoubleArray): DoubleArray
    external fun idle(load: Double, used: Double, max: Double, mib: Double): Boolean
}

fun JSONArray.rows() = (0 until length()).map { getJSONArray(it) }
fun JSONArray.strings() = (0 until length()).map { getString(it) }
fun JSONArray.numbers() = DoubleArray(length()) { getDouble(it) }

data class Gpu(val index: String, val name: String, val load: Int, val used: Int, val total: Int, val temp: Int)
data class Snapshot(val data: JSONObject, val rates: DoubleArray, val latency: Long, val time: Long) {
    val memory = data.getJSONArray("memory").numbers()
    val gpus = data.getJSONArray("gpu").rows().map {
        Gpu(it.getString(0),it.getString(1),it.getInt(2),it.getInt(3),it.getInt(4),it.getInt(5))
    }
}

data class Series(val run: String, val tag: String)
class Training(val path: String) {
    var cursor = JSONObject()
    val lines = linkedMapOf<Series, TreeMap<Long, Double>>()
    var selected = ""
    val hidden = mutableSetOf<String>()
    var time = 0L
    var status = "准备同步"
    var busy = false
    var next = 0L
    fun request() = JSONObject().put("path",path).put("state",cursor).put("recursive",true)
    fun merge(update: JSONObject) {
        if (update.has("error")) error(when(update.getString("error")) {
            "missing" -> "日志目录不存在"
            "permission" -> "无权读取日志"
            else -> "读取失败，请缩小日志目录"
        })
        val resets = update.getJSONArray("resets").strings()
        lines.keys.removeAll { it.run in resets }
        val cuts = update.getJSONObject("purges")
        for ((key,line) in lines) cuts.optJSONObject(key.run)?.let {
            val step = minOf(it.optLong("*",Long.MAX_VALUE),it.optLong(key.tag,Long.MAX_VALUE))
            line.tailMap(step).clear()
        }
        val points = update.getJSONObject("points")
        for (run in points.keys()) {
            val tags = points.getJSONObject(run)
            for (tag in tags.keys()) {
                val key = Series(run,tag)
                if (lines.size>=128 && key !in lines) continue
                val line = lines.getOrPut(key) { TreeMap() }
                for (point in tags.getJSONArray(tag).rows()) {
                    val step = point.getLong(0)
                    val y = point.optDouble(2)
                    if (y.isFinite()) line[step] = y else line.remove(step)
                }
            }
        }
        lines.entries.removeAll { it.value.isEmpty() }
        val limit = minOf(12000,80000/maxOf(1,lines.size))
        for (line in lines.values) while(line.size>limit) line.pollFirstEntry()
        if (lines.keys.none { it.tag==selected }) selected = lines.keys.firstOrNull()?.tag.orEmpty()
        cursor = update.getJSONObject("state")
        time = System.currentTimeMillis()
        val backlog = update.optBoolean("backlog")
        val count = update.optInt("files")
        status = when {
            backlog -> "正在追赶历史记录"
            count==0 -> "未找到事件文件"
            lines.isEmpty() -> "暂未读到标量"
            else -> "已同步 · $count 个日志文件"
        }
        next = time + if (backlog) 1000 else 10000
    }
}

class Server(val address: Address) {
    var link: Remote? = null
    var busy = false
    var sampling = false
    var next = 0L
    var issue = ""
    val history = ArrayDeque<Snapshot>()
    val latest get() = history.lastOrNull()
    val online get() = link?.connected == true
    var training: Training? = null
    var terminal = ""
    var directory = "."
    var entries = emptyList<com.jcraft.jsch.ChannelSftp.LsEntry>()
    var loading = false
    var transfer = ""
    var idle = emptySet<String>()
    var alerted = emptySet<String>()
    fun append(data: JSONObject, latency: Long) {
        val prev = latest?.data?.getJSONArray("counters")?.numbers() ?: doubleArrayOf()
        val rates = Core.rates(prev,data.getJSONArray("counters").numbers())
        history.add(Snapshot(data,rates,latency,System.currentTimeMillis()))
        while(history.size>720) history.removeFirst()
    }
}
