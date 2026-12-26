package io.remoteanything.mobile

import android.content.Intent
import android.net.Uri
import android.widget.LinearLayout
import java.util.TreeMap

private fun TreeMap<Long,Double>.samples(): DoubleArray {
    val out=DoubleArray(size*2)
    var n=0
    for((step,value) in this) {
        out[n++]=step.toDouble()
        out[n++]=value
    }
    return out
}

fun MainActivity.compact(frame: LinearLayout,s: Server) = with(frame) {
    setPadding(dp(8),dp(4),dp(8),dp(4))
    val tr=s.training
    val line=tr?.lines?.entries?.firstOrNull { it.key.tag==tr.selected && it.key.run !in tr.hidden }
    val time=if(line==null) s.latest?.time else tr?.time
    val stale=!s.online || time==null || System.currentTimeMillis()-time>30000
    val name=line?.key?.tag ?: "CPU"
    label(s.address.name+"  ·  "+name,13,WHITE,true).maxLines=1
    val value=if(line==null) percent(s.latest?.rates?.get(0) ?: -1.0) else
        fmt(line.value.lastEntry()!!.value)+"   Step "+line.value.lastKey()
    label(value,15,WHITE,true).maxLines=1
    val points=line?.value?.samples() ?: indexed(s.history.map { it.rates[0] })
    attach(Plot(context,listOf(points),mini=true),1f,h=0)
    label((if(!s.online) "● 已断线" else if(stale) "● 数据已过期" else "● 已同步")+
        if(time!=null && time>0) "   "+stamp(time) else "",11,if(stale) 0xffffbd76.toInt() else 0xff60e0cb.toInt())
    Unit
}

fun MainActivity.logDirectory(s: Server) {
    val f=stack()
    val path=f.field("远程目录或事件文件",s.training?.path ?: prefs.getString("logs:"+s.address.id,"").orEmpty())
    f.label("读取目录及其子目录中的 TensorFlow 事件文件。建议指定实验目录。",13,SUB)
    dialog("训练日志",f,"开始同步") {
        val dir=path.text.toString().trim()
        when {
            dir.isBlank() -> { toast("请输入路径"); false }
            s.link?.serving==true -> { toast("请先停止当前 TensorBoard 服务"); false }
            else -> {
                prefs.edit().putString("logs:"+s.address.id,dir).apply()
                s.training=Training(dir)
                open(Page.TRAIN,s)
                true
            }
        }
    }
}

private fun MainActivity.board(s: Server,tr: Training) {
    val f=stack()
    f.label(tr.path,13,SUB)
    val env=f.field("Conda 环境名（选填）")
    val remote=f.field("远程端口","6006")
    val local=f.field("手机端口（0 自动分配）","0")
    f.label("远程服务仅绑定回环地址。连接期间请保持 SSH 在线。",13,SUB)
    dialog("启动 TensorBoard",f,"启动并转发") {
        val rp=remote.text.toString().toIntOrNull() ?: -1
        val lp=local.text.toString().toIntOrNull() ?: -1
        val name=env.text.toString().trim()
        if(rp !in 1..65535 || lp !in 0..65535 || name.startsWith("-")) {
            toast("请检查端口和 Conda 环境名")
            false
        } else {
            task(s,"TensorBoard 已启动") { it.startBoard(tr.path,name,rp,lp) }
            true
        }
    }
}

fun MainActivity.training(body: LinearLayout,s: Server) = with(body) {
    row {
        button("内置看板",!external,1f) { external=false; render(false) }
        button("TensorBoard 链接",external,1f) { external=true; render(false) }
    }
    val tr=s.training
    if(tr==null) {
        card {
            label("训练日志",18,INK,true)
            label("添加远程日志目录后，直接查看指标或启动原版 TensorBoard。",14,SUB)
            button("＋ 添加日志目录",true) { logDirectory(s) }
        }
        return@with
    }
    val link=s.link
    if(external) {
        card {
            label("原版 TensorBoard",19,INK,true)
            label(tr.path,14,SUB).setTextIsSelectable(true)
            if(link?.serving==true) {
                val url="http://127.0.0.1:"+link.localPort+"/"
                label("本机访问链接",14,TEAL,true)
                label(url,16,INK,true).setTextIsSelectable(true)
                row {
                    button("在浏览器中打开",true,1f) {
                        runCatching { startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(url))) }.onFailure { toast("未找到浏览器") }
                    }
                    button("停止") { task(s,"已停止转发") { it.stopBoard() } }
                }
                label("浏览器中使用时请保持 SSH 连接。启动服务可能需要几秒。",13,SUB)
            } else {
                button("启动并生成链接",true) { board(s,tr) }
                button("更换日志目录") { logDirectory(s) }
            }
        }
        return@with
    }
    val runs=tr.lines.keys.map { it.run }.distinct()
    val tags=tr.lines.keys.map { it.tag }.distinct()
    val selected=tr.lines.filterKeys { it.tag==tr.selected && it.run !in tr.hidden }.entries.take(5)
    card(true) {
        label(tr.path,14,WHITE,true).setTextIsSelectable(true)
        label(if(!s.online) "已断线 · 显示缓存" else tr.status,17,WHITE,true)
        val step=selected.maxOfOrNull { it.value.lastKey() }
        if(step!=null) label("Step  "+step+"      "+stamp(tr.time),22,WHITE,true)
    }
    row {
        button("更换目录",weight=1f) { logDirectory(s) }
        button(if(smooth) "平滑 0.65" else "原始值",smooth,1f) { smooth=!smooth; render() }
        button("刷新") { tr.next=0; toast("已请求同步") }
    }
    if(tags.isEmpty()) return@with
    label("实验对比",17,INK,true)
    strip {
        for(run in runs) button(if(run==".") "根目录" else run,run !in tr.hidden) {
            if(!tr.hidden.remove(run)) tr.hidden.add(run)
            render()
        }
    }
    strip {
        for(tag in tags) button(tag,tr.selected==tag) { tr.selected=tag; render() }
    }
    if(selected.isEmpty()) {
        label("请勾选包含此指标的实验",14,SUB)
        return@with
    }
    card {
        label(tr.selected,17,INK,true)
        selected.forEachIndexed { index,line ->
            label(line.key.run+"     "+fmt(line.value.lastEntry()!!.value),15,palette[index],true)
        }
        attach(Plot(context,selected.map { it.value.samples() },if(smooth) .65 else 0.0),h=220)
        label("滑动查看原始值，双指缩放最近步数。最多同屏对比 5 组。",12,SUB)
    }
    card {
        label("原始记录",16,INK,true)
        for((k,line) in selected) {
            label(k.run+"   ·   "+line.size+" 点",14,BLUE,true)
            val lo=line.entries.minBy { it.value }
            val hi=line.entries.maxBy { it.value }
            label("最低   "+fmt(lo.value)+"   ·   Step "+lo.key)
            label("最高   "+fmt(hi.value)+"   ·   Step "+hi.key)
        }
        label("统计范围为手机当前保留的有限数值。",12,SUB)
    }
    Unit
}
