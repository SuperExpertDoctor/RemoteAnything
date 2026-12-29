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
class Snapshot(data: JSONObject, val rates: DoubleArray, val latency: Long, val time: Long) {
    val memory = data.getJSONArray("memory").numbers()
    val gpus = data.getJSONArray("gpu").rows().map {
        Gpu(it.getString(0),it.getString(1),it.getInt(2),it.getInt(3),it.getInt(4),it.getInt(5))
    }
}

data class Series(val run: String, val tag: String)
// The overview groups by namespace. The drill-down keeps complete tags as identities.
fun metricSection(tag: String): String = tag.substringBefore('/', "")

// Immutable arrays are shared between the UI and the polling worker. Only
// incoming steps need a sorted map, including corrections and missing values.
class MetricLine private constructor(private val steps: LongArray, private val values: DoubleArray) {
    constructor():this(LongArray(0),DoubleArray(0))
    val size get() = steps.size
    fun lastKey() = steps.last()
    fun latest() = values.last()
    fun extreme(low: Boolean): Pair<Long,Double> {
        val i = if(low) values.indices.minBy { values[it] } else values.indices.maxBy { values[it] }
        return steps[i] to values[i]
    }
    fun samples() = DoubleArray(size*2) { if(it%2==0) steps[it/2].toDouble() else values[it/2] }

    fun merge(rows: JSONArray?, cut: Long?, limit: Int): MetricLine {
        var i = size-1
        if(cut!=null) while(i>=0 && steps[i]>=cut) i--
        if(i==size-1 && size<=limit && (rows==null || rows.length()==0)) return this
        val changes = TreeMap<Long,Double>()
        if(rows!=null) for(j in 0 until rows.length()) {
            val row = rows.getJSONArray(j)
            changes[row.getLong(0)] = row.optDouble(2)
        }
        val count = minOf(i+1+changes.size,limit)
        val x = LongArray(count)
        val y = DoubleArray(count)
        var pos = count
        val it = changes.descendingMap().entries.iterator()
        var change = if(it.hasNext()) it.next() else null
        while(pos>0 && (i>=0 || change!=null)) {
            if(change!=null && (i<0 || change.key>=steps[i])) {
                if(i>=0 && steps[i]==change.key) i--
                if(change.value.isFinite()) {
                    x[--pos] = change.key
                    y[pos] = change.value
                }
                change = if(it.hasNext()) it.next() else null
            } else {
                x[--pos] = steps[i]
                y[pos] = values[i--]
            }
        }
        return if(pos==0) MetricLine(x,y)
            else MetricLine(x.copyOfRange(pos,count),y.copyOfRange(pos,count))
    }
}

data class BoardChoice(val pid:Int, val port:Int, val identity:String)
class Training(val path: String) {
    var choices:List<BoardChoice> = emptyList()
    var localChoice=0
    var cursor = JSONObject()
    var lines: Map<Series,MetricLine> = emptyMap()
        private set
    var selected = ""
    val hidden = mutableSetOf<String>()
    val sectionLimits = mutableMapOf<String,Int>()
    val details = mutableSetOf<String>()
    var branch = ""
    var leaf = ""
    fun tags() = lines.keys.map { it.tag }.distinct().sorted()
    fun drill(path: String, tag: String = "") {
        branch=path
        leaf=tag
        sectionLimits.clear()
    }
    fun sections(tags: List<String> = this.tags()): Map<String,List<String>> = when {
        leaf.isNotEmpty() -> mapOf(branch to listOf(leaf))
        branch.isEmpty() -> tags.groupBy(::metricSection)
        else -> mapOf(branch to tags.filter { it.startsWith("$branch/") })
    }
    var time = 0L
    var status = "准备同步"
    var busy = false
    var next = 0L
    fun request() = JSONObject().put("path",path).put("state",cursor).put("recursive",true)
    // A failed or stale read cannot advance the cursor or modify the visible chart.
    class Batch(val lines: Map<Series,MetricLine>, val state: JSONObject, val backlog: Boolean, val files: Int)
    fun prepare(update: JSONObject, prior: Map<Series,MetricLine>, budget: Int): Batch {
        if (update.has("error")) error(when(update.getString("error")) {
            "missing" -> "日志目录不存在"
            "permission" -> "无权读取日志"
            else -> "读取失败，请缩小日志目录"
        })
        val resets = update.getJSONArray("resets").strings().toSet()
        val cuts = update.getJSONObject("purges")
        val points = update.getJSONObject("points")
        val keys = prior.keys.filterTo(linkedSetOf()) { it.run !in resets }
        for (run in points.keys()) {
            val tags = points.getJSONObject(run)
            for (tag in tags.keys()) {
                if(keys.size>=128) break
                keys.add(Series(run,tag))
            }
        }
        val limit = (budget/maxOf(1,keys.size)).coerceIn(1,12000)
        val merged = linkedMapOf<Series,MetricLine>()
        for(key in keys) {
            val before = if(key.run in resets) null else prior[key]
            val changes = points.optJSONObject(key.run)?.optJSONArray(key.tag)
            val cut = cuts.optJSONObject(key.run)?.let {
                minOf(it.optLong("*",Long.MAX_VALUE),it.optLong(key.tag,Long.MAX_VALUE))
            }
            val line = (before ?: MetricLine()).merge(changes,cut,limit)
            if(line.size>0) merged[key] = line
        }
        return Batch(merged,update.getJSONObject("state"),update.optBoolean("backlog"),update.optInt("files"))
    }
    fun commit(batch: Batch) {
        lines = batch.lines
        hidden.retainAll(lines.keys.mapTo(mutableSetOf()) { it.run })
        val tags = lines.keys.mapTo(mutableSetOf()) { it.tag }
        details.retainAll(tags)
        if(branch.isNotEmpty() && tags.none { it.startsWith("$branch/") }) drill("")
        if(leaf !in tags) leaf=""
        sectionLimits.keys.retainAll(tags.map(::metricSection).toSet()+branch)
        if (lines.keys.none { it.tag==selected }) selected = lines.keys.firstOrNull()?.tag.orEmpty()
        cursor = batch.state
        time = System.currentTimeMillis()
        val backlog = batch.backlog
        val count = batch.files
        status = when {
            backlog -> "正在追赶历史记录"
            count==0 -> "未找到事件文件"
            lines.isEmpty() -> "暂未读到标量"
            else -> "已同步 · $count 个日志文件"
        }
        next = time + if (backlog) 1000 else 10000
    }
}

// Status describes the SSH transport and freshness of the remote probe.
// A zero speed or a missing counter is not a connection failure.
enum class NetworkState(val title: String) {
    OFFLINE("SSH 已断开"), CONNECTING("SSH 连接中"), WAITING("等待采样"),
    HEALTHY("SSH 在线"), DELAYED("采样延迟"), FAILED("采样异常");

    companion object {
        fun from(online: Boolean, connecting: Boolean, failed: Boolean, sampled: Boolean, ageMs: Long) = when {
            connecting -> CONNECTING
            !online -> OFFLINE
            failed -> FAILED
            ageMs >= 15_000 -> DELAYED
            !sampled -> WAITING
            else -> HEALTHY
        }
    }
}

class Server(val address: Address) {
    var link: Remote? = null
    var busy = false
    var sampling = false
    var lastResponseMs = 0L
    fun networkState(nowMs: Long) = NetworkState.from(online, busy, issue.isNotEmpty(), latest != null, nowMs-lastResponseMs)
    var next = 0L
    var issue = ""
    val history = ArrayDeque<Snapshot>()
    val latest get() = history.lastOrNull()
    private var counters = doubleArrayOf()
    var cores = 0
    var disks = JSONArray()
    var terminalBuffer: TerminalBuffer? = null
    val online get() = link?.connected == true
    var training: Training? = null
    var boardBusy = false
    var boardNote = ""
    var terminalDraft = ""
    var watches = "[]"
    var repository = ""
    fun trimHistory(){
        while(history.size>60)history.removeFirst()
        terminal=terminal.takeLast(24576)
        if(!online) entries=emptyList()
    }
    var terminal = ""
    var directory = "."
    var entries = emptyList<com.jcraft.jsch.ChannelSftp.LsEntry>()
    var loading = false
    var transfer = ""
    var idle = emptySet<String>()
    var alerted = emptySet<String>()
    fun releaseSamples() {
        history.clear()
        lastResponseMs = 0
        counters = doubleArrayOf()
        disks = JSONArray()
        cores = 0
        next = 0L
        idle = emptySet()
        alerted = emptySet()
        // Keep the directory and view choices, but reset the remote read position.
        training = training?.let { old -> Training(old.path).apply {
            selected = old.selected
            hidden.addAll(old.hidden)
            branch=old.branch
            leaf=old.leaf
            sectionLimits.putAll(old.sectionLimits)
            details.addAll(old.details)
        } }
    }
    fun append(data: JSONObject, latency: Long, limit: Int = 720) {
        val current = data.getJSONArray("counters").numbers()
        val rates = Core.rates(counters,current)
        counters = current
        cores = data.optInt("cores")
        disks = data.optJSONArray("disks") ?: JSONArray()
        history.add(Snapshot(data,rates,latency,System.currentTimeMillis()))
        while(history.size>limit.coerceIn(1,720)) history.removeFirst()
    }
}
