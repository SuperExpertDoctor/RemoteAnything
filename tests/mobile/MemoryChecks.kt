package io.remoteanything.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import kotlin.random.Random

private fun networkChecks() {
    fun checkAt(age: Long, sampled: Boolean=true) = NetworkState.from(true,false,false,sampled,age)
    check(checkAt(0,false)==NetworkState.WAITING)
    check(checkAt(15_000,false)==NetworkState.DELAYED)
    check(checkAt(14_999)==NetworkState.HEALTHY)
    check(checkAt(15_000)==NetworkState.DELAYED)
    check(NetworkState.from(true,false,true,true,50)==NetworkState.FAILED)
    check(NetworkState.from(false,false,true,true,20_000)==NetworkState.OFFLINE)
    check(NetworkState.from(false,true,false,false,0)==NetworkState.CONNECTING)
    check(checkAt(0)==NetworkState.HEALTHY)
}

// JVM smoke tests. Compile with the Android model, org.json and the JSch dependency.
fun main() {
    networkChecks()
    val tree = Training("/tree")
    val tags = listOf("collect/rollout/env_return", "collect/rollout/total_return",
        "collect/rollout2/env_return", "eval/rollout/env_return")
    tree.drill("collect/rollout")
    check(tree.sections(tags).values.single() == tags.take(2))
    tree.drill("collect/rollout", tags[0])
    check(tree.sections(tags).values.single() == tags.take(1))
    tree.drill("")
    check(tree.sections(tags).keys == setOf("collect", "eval"))
    val training = Training("/logs")
    fun batch(a: String, b: String = "", purge: String = "{}", reset: Boolean = false): Training.Batch {
        val tags = JSONObject().put("loss",JSONArray(a))
        if(b.isNotEmpty()) tags.put("acc",JSONArray(b))
        val response = JSONObject().put("points",JSONObject().put("demo",tags))
            .put("purges",JSONObject(purge)).put("state",JSONObject())
            .put("resets",if(reset) JSONArray().put("demo") else JSONArray())
        return training.prepare(response,training.lines,8)
    }
    val loss = Series("demo","loss")
    training.commit(batch("[[1,0,1],[2,0,2],[3,0,3]]","[[1,0,7]]"))
    val first = training.lines.getValue(loss)
    val update = batch("[[5,0,5],[1,0,2],[2,0,null],[1,0,4]]",purge="""{"demo":{"loss":3}}""")
    check(training.lines.getValue(loss)===first && first.size==3)
    training.commit(update)
    check(training.lines.size==2 && training.lines.getValue(loss).samples().contentEquals(doubleArrayOf(1.0,4.0,5.0,5.0)))
    training.commit(batch("[[0,0,8]]",reset=true))
    check(training.lines.size==1 && training.lines.getValue(loss).lastKey()==0L)
    val s = Server(Address("test","192.0.2.1",22,"example"))
    s.training=training
    s.releaseSamples()
    check(s.training?.path=="/logs" && s.training!!.lines.isEmpty())

    val rng = Random(123)
    var line = MetricLine()
    val reference = sortedMapOf<Long,Double>()
    repeat(500) {
        val cut = if(it%5==0) rng.nextLong(100) else null
        if(cut!=null) reference.tailMap(cut).clear()
        val rows = JSONArray()
        repeat(rng.nextInt(20)) {
            val step = rng.nextLong(100)
            val value = if(rng.nextInt(4)==0) null else rng.nextDouble()
            if(value==null) reference.remove(step) else reference[step]=value
            rows.put(JSONArray().put(step).put(0).put(value ?: JSONObject.NULL))
        }
        while(reference.size>32) reference.remove(reference.firstKey())
        line=line.merge(rows,cut,32)
        check(line.samples().contentEquals(reference.flatMap { listOf(it.key.toDouble(),it.value) }.toDoubleArray()))
    }

    val pending = TerminalBuffer(8)
    var callbacks = 0
    repeat(8) { check(pending.write("x") { callbacks++ }) }
    check(callbacks==1 && pending.drain()=="xxxxxxxx")
    val full = CountDownLatch(1)
    var completed = true
    val reader = thread(isDaemon=true) {
        completed = pending.write("123456789") { full.countDown() }
    }
    check(full.await(2,TimeUnit.SECONDS))
    pending.close()
    reader.join(2000)
    check(!reader.isAlive && !completed && pending.drain().isEmpty())
    println("Metric snapshots, rollbacks, history reset and terminal backpressure passed")
}
