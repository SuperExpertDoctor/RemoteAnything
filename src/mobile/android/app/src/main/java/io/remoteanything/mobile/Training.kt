package io.remoteanything.mobile

import android.content.Intent
import android.net.Uri
import android.widget.LinearLayout

fun MainActivity.compact(frame: LinearLayout,s: Server) = with(frame) {
    setPadding(dp(8),dp(4),dp(8),dp(4))
    val tr=s.training
    val line=tr?.lines?.entries?.firstOrNull { it.key.tag==tr.selected && it.key.run !in tr.hidden }
    val time=if(line==null) s.latest?.time else tr?.time
    val stale=!s.online || time==null || System.currentTimeMillis()-time>30000
    val name=line?.key?.tag ?: "CPU"
    label(s.address.name+"  ·  "+name,13,WHITE,true).maxLines=1
    val value=if(line==null) percent(s.latest?.rates?.get(0) ?: -1.0) else
        fmt(line.value.latest())+"   Step "+line.value.lastKey()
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
            s.boardBusy || s.link?.serving==true -> { toast("请先停止当前 TensorBoard 服务"); false }
            else -> {
                prefs.edit().putString("logs:"+s.address.id,dir).apply()
                s.training=Training(dir)
                open(Page.TRAIN,s)
                true
            }
        }
    }
}

private fun MainActivity.boardOperation(s: Server, stopping: Boolean, op: (Remote)->Unit) {
    val remote=s.link ?: return
    if(s.boardBusy) return
    s.boardBusy=true
    s.boardNote=if(stopping) "正在停止服务…" else "正在启动并验证服务…"
    refresh(s)
    pool.execute {
        val result=runCatching { op(remote) }
        runOnUiThread {
            if(isDestroyed || s.link!==remote) return@runOnUiThread
            s.boardBusy=false
            s.boardNote=result.fold(
                { if(stopping) "成功 · 已停止服务和转发" else "成功 · TensorBoard 已就绪" },
                { "失败 · "+(it.message?.take(150) ?: "请检查服务状态") }
            )
            if(result.isFailure) notice(s.address.name+" · TensorBoard · "+s.boardNote)
            refresh(s)
        }
    }
}

private fun MainActivity.board(s: Server,tr: Training) {
    val f=stack()
    f.label(tr.path,13,SUB)
    val key="board:"+s.address.id
    val owner=prefs.getString("tensorboard-owner",null) ?: java.util.UUID.randomUUID().toString().also {
        prefs.edit().putString("tensorboard-owner",it).apply()
    }
    var tmux=prefs.getBoolean(key,false)
    val line=stack(true)
    f.attach(line)
    val hint=f.label("",13,SUB)
    fun mode(value: Boolean) {
        tmux=value
        hint.text=if(tmux)"断线后保留服务，同一设备可重新接管。" else "服务随 SSH 连接结束，无需安装 tmux。"
        line.removeAllViews()
        line.button("SSH 直连",!tmux,1f){mode(false)}
        line.button("tmux 常驻",tmux,1f){mode(true)}
    }
    mode(tmux)
    val env=f.field("Conda 环境名（选填）",prefs.getString("env:"+s.address.id,"").orEmpty())
    val remote=f.field("远端端口（留空自动分配）")
    val local=f.field("手机端口（留空自动分配）")
    f.label("仅限本机访问，浏览网页时请保持 SSH 连接。",13,SUB)
    dialog("启动 TensorBoard",f,"启动并转发") {
        val rp=remote.text.toString().trim().ifBlank { "0" }.toIntOrNull() ?: -1
        val lp=local.text.toString().trim().ifBlank { "0" }.toIntOrNull() ?: -1
        val name=env.text.toString().trim()
        if(rp !in 0..65535 || lp !in 0..65535 || name.startsWith("-") || name.length>512 ||
           tr.path.length>4096 || '\u0000' in name || '\u0000' in tr.path) {
            toast("请检查端口和 Conda 环境名")
            false
        } else {
            prefs.edit().putBoolean(key,tmux).putString("env:"+s.address.id,name).apply()
            boardOperation(s,false) { link ->
                fun source(file:String)=assets.open(file).bufferedReader().use { it.readText() }
                val code=source("worker.py")+"\n"+source("mobile_board.py")
                val args=listOf("import sys;ra_source=sys.argv.pop(1);exec(ra_source)",code,tr.path,rp.toString(),
                    if(tmux)"tmux" else "direct",owner,name,"")
                link.startBoard("exec python3 -I -u -B -c "+args.joinToString(" "){quote(it)},rp,lp,tmux)
            }
            true
        }
    }
}

fun MainActivity.training(body: LinearLayout,s: Server) = with(body) {
    row {
        button("综合看板",true,1f) { presentBench(s,"training") }
        button("标量",!external,0.7f) { external=false; render(false) }
        button("TensorBoard",external,1f) { external=true; render(false) }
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
            if(s.boardNote.isNotBlank()) label(s.boardNote,14,if(s.boardNote.startsWith("失败"))0xffaf273c.toInt() else TEAL,true)
            if(s.boardBusy) {
                attach(android.widget.ProgressBar(context))
            } else if(link?.serving==true) {
                val url="http://127.0.0.1:"+link.localPort+"/"
                label((if(link.persistent)"tmux 常驻" else "SSH 直连")+"  ·  "+link.actualPort+" → "+link.localPort,14,TEAL,true)
                label(url,16,INK,true).setTextIsSelectable(true)
                row {
                    button("在浏览器中打开",true,1f) {
                        runCatching { startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(url))) }.onFailure { toast("未找到浏览器") }
                    }
                    button("停止") { boardOperation(s,true) { it.stopBoard() } }
                }
                label("浏览时保持 SSH 连接。停止服务后可切换启动方式。",13,SUB)
            } else {
                button("启动并生成链接",true) { board(s,tr) }
                button("更换日志目录") { logDirectory(s) }
            }
        }
        return@with
    }
    val runs=tr.lines.keys.map { it.run }.distinct()
    val visible=runs.filterNot { it in tr.hidden }
    val allTags=tr.tags()
    val sections=tr.sections(allTags)
    val byTag=tr.lines.entries.filter { it.key.run !in tr.hidden }.groupBy { it.key.tag }
    if(tr.selected !in byTag && byTag.isNotEmpty()) tr.selected=byTag.keys.first()
    val step=byTag[tr.selected]?.take(5)?.maxOfOrNull { it.value.lastKey() }
    card {
        row {
            label(tr.path,14,INK,true,1f).apply {
                maxLines=2
                ellipsize=android.text.TextUtils.TruncateAt.MIDDLE
                setTextIsSelectable(true)
            }
            button("更换目录") { logDirectory(s) }
        }
        row {
            label(if(!s.online) "已断线 · 重连后同步" else tr.status,13,if(s.online) TEAL else SUB,false,1f)
            if(tr.time>0) label(stamp(tr.time),12,SUB)
        }
        row {
            label(if(step==null) "等待数据" else "Step  $step",18,INK,true,1f)
            button(if(smooth) "平滑 0.65" else "原始值",smooth) { smooth=!smooth; render() }
            button("刷新") { tr.next=0; toast("已请求同步") }
        }
    }
    if(sections.isEmpty()) return@with
    row {
        setPadding(dp(7),dp(6),dp(6),dp(1))
        label("实验对比",16,INK,true,1f)
        label("已选 ${visible.size} / ${runs.size}",13,SUB)
    }
    strip {
        for(run in runs) {
            val on=run !in tr.hidden
            val color=if(on) palette[visible.indexOf(run)%palette.size] else SUB
            button((if(on) "●  " else "")+run.ifRoot()) {
                if(!tr.hidden.remove(run)) tr.hidden.add(run)
                render()
            }.apply {
                setTextColor(color)
                background=rounded(if(on) (color and 0xffffff) or 0x14000000 else WHITE,12)
                    .apply { setStroke(dp(1),if(on) (color and 0xffffff) or 0x55000000 else LIGHT) }
                isSelected=on
            }
        }
    }
    if(visible.isEmpty()) {
        label("请至少选择一个实验",14,SUB)
        return@with
    }
    if(visible.size>5) label("每个指标最多对比前 5 个有数据的实验。",12,SUB)
    // A horizontal level at a time keeps the whole chart width on narrow screens.
    val parent = tr.branch.takeIf { it.isNotEmpty() }?.plus("/").orEmpty()
    val children=allTags.filter { it.startsWith(parent) }.map { it.removePrefix(parent) }
    val folders=children.filter { '/' in it }.map { it.substringBefore('/') }.distinct().filter { it.isNotEmpty() }
    val leafNames=children.filter { it.isNotEmpty() && '/' !in it }
    if (folders.isNotEmpty() || parent.isNotEmpty() || leafNames.size>1) {
        if(parent.isNotEmpty()) row {
            button("上一级") { tr.drill(tr.branch.substringBeforeLast('/',"")); render() }
            label(tr.branch,14,INK,true,1f).apply {
                maxLines=1
                ellipsize=android.text.TextUtils.TruncateAt.MIDDLE
            }
        }
        strip {
            button(if(parent.isEmpty()) "全部指标" else "全部子项",tr.leaf.isEmpty()) {
                tr.drill(tr.branch); render()
            }
            folders.forEach { folder ->
                val size=children.count { it.startsWith("$folder/") }
                button("$folder  $size  ›") { tr.drill(parent+folder); render() }
            }
            leafNames.forEach { name ->
                button(name,tr.leaf==parent+name) {
                    tr.drill(tr.branch,parent+name); render()
                }.apply { maxWidth=dp(210); maxLines=1; ellipsize=android.text.TextUtils.TruncateAt.MIDDLE }
            }
        }
    }
    sections.entries.forEachIndexed { index,(section,tags) ->
        val limit=tr.sectionLimits[section] ?: if(index<3 || tr.selected in tags) 3 else 0
        val title=section.ifBlank { "未分组" }
        val header=stack(true).apply {
            label(title,17,INK,true,1f).apply {
                compoundDrawablePadding=dp(8)
                val caret=headerIcon(if(limit==0) HeaderIcon.RIGHT else HeaderIcon.DOWN)
                setCompoundDrawables(caret,null,null,null)
            }
            label("${tags.size} 个指标",13,SUB)
            minimumHeight=dp(48)
            setPadding(dp(5),dp(5),dp(5),0)
            isFocusable=true
            contentDescription=title+if(limit==0) "，展开指标" else "，收起指标"
            setOnClickListener {
                tr.sectionLimits[section]=if(limit==0) 3 else 0
                render()
            }
        }
        attach(header)
        if(limit>0) {
            for(tag in tags.take(limit)) {
                val lines=byTag[tag].orEmpty().take(5)
                val available=palette.toMutableList()
                val colors=lines.map {
                    val preferred=palette[visible.indexOf(it.key.run)%palette.size]
                    if(available.remove(preferred)) preferred else available.removeAt(0)
                }.toIntArray()
                card {
                    row {
                        val name=if(section.isBlank()) tag else tag.removePrefix("$section/")
                        label(name.ifBlank { tag },17,INK,true,1f).contentDescription=tag
                        val active=tr.selected==tag
                        button(if(active) "小窗指标" else "设为小窗") { tr.selected=tag; render() }.apply {
                            setTextColor(if(active) BLUE else SUB)
                            background=rounded(if(active) LIGHT else BG,10)
                            textSize=12f
                        }
                    }
                    if(lines.isEmpty()) {
                        label("已选实验没有此指标",13,SUB)
                        return@card
                    }
                    val legend=MetricLegend(context)
                    lines.forEachIndexed { i,line ->
                        legend.label("● "+line.key.run.ifRoot()+"   "+fmt(line.value.latest()),13,colors[i],true)
                            .setPadding(dp(3),dp(4),dp(11),dp(4))
                    }
                    attach(legend)
                    attach(Plot(context,emptyList(),if(smooth) .65 else 0.0,colors=colors,
                        supply={ lines.map { it.value.samples() } }),h=175)
                    val expanded=tag in tr.details
                    row {
                        label("Step  "+lines.maxOf { it.value.lastKey() },12,SUB,false,1f)
                        button(if(expanded) "收起记录" else "原始记录") {
                            if(!tr.details.remove(tag)) tr.details.add(tag)
                            render()
                        }.apply { background=null; textSize=12f }
                    }
                    if(expanded) {
                        lines.forEachIndexed { i,(k,line) ->
                            label(k.run.ifRoot()+"   ·   "+line.size+" 点",14,colors[i],true)
                            val lo=line.extreme(true)
                            val hi=line.extreme(false)
                            label("最低   "+fmt(lo.second)+"   ·   Step "+lo.first)
                            label("最高   "+fmt(hi.second)+"   ·   Step "+hi.first)
                        }
                        label("统计范围为手机当前保留的有限数值。",12,SUB)
                    }
                }
            }
            if(tags.size>limit) button("再显示 ${minOf(3,tags.size-limit)} 个指标") {
                tr.sectionLimits[section]=limit+3
                render()
            }
        }
    }
    Unit
}

// Never clip a reading when names or accessibility fonts make the legend wider than the card.
private class MetricLegend(context: android.content.Context) : LinearLayout(context) {
    override fun onMeasure(widthMeasureSpec: Int,heightMeasureSpec: Int) {
        val width=(0 until childCount).sumOf { i ->
            val item=getChildAt(i) as android.widget.TextView
            item.paint.measureText(item.text.toString()).toInt()+item.paddingLeft+item.paddingRight+1
        }
        orientation=if(width>MeasureSpec.getSize(widthMeasureSpec)) VERTICAL else HORIZONTAL
        super.onMeasure(widthMeasureSpec,heightMeasureSpec)
    }
}

private fun String.ifRoot() = if(this==".") "根目录" else this
