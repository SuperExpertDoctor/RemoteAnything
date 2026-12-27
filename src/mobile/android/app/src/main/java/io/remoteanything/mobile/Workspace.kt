package io.remoteanything.mobile

import android.app.AlertDialog
import android.content.Context
import android.graphics.Typeface
import android.provider.OpenableColumns
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.*
import com.jcraft.jsch.ChannelSftp
import com.jcraft.jsch.SftpException
import java.util.UUID

fun MainActivity.task(s: Server, message: String, block: (Remote)->Unit) {
    val remote=s.link
    if(remote==null || !remote.connected) { toast("请先连接服务器"); return }
    pool.execute {
        val result=runCatching { block(remote) }
        runOnUiThread {
            if(isDestroyed || s.link!==remote) return@runOnUiThread
            result.onSuccess {
                if(message.isNotEmpty()) { toast(message); notice(s.address.name+" · "+message,false) }
            }.onFailure {
                toast(it.message?.take(180) ?: "操作失败")
                notice(s.address.name+" · 操作失败，请检查当前页面")
            }
            refresh(s)
        }
    }
}

private val ansi=Regex("\u001b\\[[0-?]*[ -/]*[@-~]|\u001b\\][^\u0007]{0,2048}\u0007")
fun MainActivity.startTerminal(s: Server) {
    val remote = s.link ?: return
    if(s.terminalBuffer!=null) return
    val queue = TerminalBuffer()
    s.terminalBuffer = queue
    fun flush() {
        if(s.link!==remote || s.terminalBuffer!==queue || isDestroyed) return
        val chunk = queue.drain()
        if(chunk.isEmpty()) return
        s.terminal = (s.terminal+chunk).takeLast(65536)
        if(terminalOwner===s) terminalText?.let { text ->
            if(text.length()+chunk.length<=65536) text.append(chunk)
            else text.text=s.terminal
        }
    }
    // Blocking PTY reads must not occupy a worker that sends commands or polls.
    kotlin.concurrent.thread(name="ssh-pty",isDaemon=true) {
        val result = runCatching {
            val input = remote.terminal() ?: return@runCatching
            val buffer = CharArray(4096)
            input.use {
                while(true) {
                    val n=it.read(buffer)
                    if(n<0) break
                    val data=ansi.replace(String(buffer,0,n),"").replace("\r\n","\n").replace('\r','\n')
                    if(!queue.write(data) { postTerminal { flush() } }) break
                }
            }
        }
        runOnUiThread {
            if(s.link!==remote || s.terminalBuffer!==queue || isDestroyed) return@runOnUiThread
            flush()
            s.terminalBuffer=null
            toast(if(result.isFailure) "终端连接失败" else "终端会话结束，再次轻触终端可重新连接")
        }
    }
}

// Follow new output and IME resizes only while the user is reading the end.
class TranscriptPane(context: Context) : ScrollView(context) {
    private var follow=true
    override fun onScrollChanged(x: Int,y: Int,oldX: Int,oldY: Int) {
        super.onScrollChanged(x,y,oldX,oldY)
        follow=!canScrollVertically(1)
    }
    override fun onLayout(changed: Boolean,l: Int,t: Int,r: Int,b: Int) {
        val atEnd=follow
        super.onLayout(changed,l,t,r,b)
        if(atEnd && childCount>0) scrollTo(0,getChildAt(0).bottom)
    }
}

class TerminalLayout(context: Context) : LinearLayout(context) {
    init { orientation=VERTICAL }
    lateinit var heading: View
    lateinit var shortcuts: View
    lateinit var controls: View
    override fun onMeasure(widthMeasureSpec: Int,heightMeasureSpec: Int) {
        // Reserve room for the transcript and composer before measuring the dock.
        val room=View.MeasureSpec.getSize(heightMeasureSpec)
        heading.visibility=if(room<context.dp(260)) View.GONE else View.VISIBLE
        shortcuts.visibility=if(room<context.dp(335)) View.GONE else View.VISIBLE
        controls.visibility=if(room<context.dp(180)) View.GONE else View.VISIBLE
        super.onMeasure(widthMeasureSpec,heightMeasureSpec)
    }
}

fun MainActivity.terminal(body: TerminalLayout,s: Server) = with(body) {
    val surface=0xff0e192d.toInt()
    val bar=0xff172641.toInt()
    val keyColor=0xff243856.toInt()
    val mint=0xff68e2c6.toInt()
    setBackgroundColor(surface)
    terminalOwner=s
    val pane=scroll
    val jump=TextView(context).apply {
        text="↓ 最新"
        textSize=13f
        gravity=android.view.Gravity.CENTER
        setTextColor(mint)
        visibility=View.GONE
        setPadding(dp(8),0,dp(8),0)
        setOnClickListener { pane.scrollTo(0,pane.getChildAt(0).bottom) }
    }
    heading=stack(true).apply {
        setBackgroundColor(bar)
        setPadding(dp(12),0,dp(8),0)
        label("SSH  /  PTY",14,WHITE,true)
        label(s.address.user+"@"+s.address.host,12,0xffa8bedb.toInt(),false,1f).apply {
            maxLines=1
            ellipsize=android.text.TextUtils.TruncateAt.END
        }
        attach(jump,h=44)
        button("清屏") { s.terminalBuffer?.drain(); s.terminal=""; terminalText?.text="" }.apply {
            background=null
            setTextColor(mint)
        }
    }
    attach(heading)
    val output=TextView(context).apply {
        text=s.terminal
        textSize=13f
        setLineSpacing(0f,1.22f)
        setTextColor(0xffd0e7f4.toInt())
        setPadding(dp(14),dp(14),dp(14),dp(12))
        typeface=Typeface.MONOSPACE
        setTextIsSelectable(true)
    }
    terminalText=output
    pane.addView(output)
    pane.setOnScrollChangeListener { _,_,_,_,_ ->
        jump.visibility=if(pane.canScrollVertically(1)) View.VISIBLE else View.GONE
    }
    attach(pane,1f,h=0)
    fun send(data: String) = task(s,"") { it.send(data) }
    val dock=stack().apply {
        setBackgroundColor(bar)
        setPadding(dp(8),dp(5),dp(8),dp(6))
    }
    val composer=stack(true)
    val command=composer.field("输入命令",value=s.terminalDraft,weight=1f).apply {
        setSelection(text.length)
        addTextChangedListener(object: android.text.TextWatcher {
            override fun afterTextChanged(x:android.text.Editable?) { s.terminalDraft=x.toString().take(8192) }
            override fun beforeTextChanged(t:CharSequence?,a:Int,b:Int,c:Int){}
            override fun onTextChanged(t:CharSequence?,a:Int,b:Int,c:Int){}
        })
        typeface=Typeface.MONOSPACE
        background=rounded(surface,12).apply { setStroke(dp(1),0xff395073.toInt()) }
        setTextColor(WHITE)
        setHintTextColor(0xff9fb3cf.toInt())
        minHeight=dp(46)
        imeOptions=EditorInfo.IME_ACTION_SEND or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
    }
    fun submit() {
        send(command.text.toString()+"\r")
        command.text.clear()
    }
    command.setOnEditorActionListener { _,action,_ ->
        if(action==EditorInfo.IME_ACTION_SEND) { submit(); true } else false
    }
    composer.button(" 发送 ↵ ",true) { submit() }
    fun LinearLayout.shortcut(name: String, weight: Float, accent: Boolean, action: ()->Unit) {
        button(name,weight=weight,action=action).apply {
            textSize=if(accent) 12f else 14f
            setTextColor(if(accent) mint else WHITE)
            typeface=Typeface.MONOSPACE
            background=rounded(if(accent) bar else keyColor,9)
            setPadding(dp(6),dp(4),dp(6),dp(4))
            minWidth=dp(38)
            maxLines=1
            minHeight=dp(44)
        }
    }
    shortcuts=HorizontalScrollView(context).apply {
        isHorizontalScrollBarEnabled=false
        addView(stack(true).apply {
            for(cmd in listOf("pwd","ls -lh","nvidia-smi","conda env list")) shortcut(cmd,0f,true) { send(cmd+"\r") }
        })
    }
    dock.attach(shortcuts)
    controls=HorizontalScrollView(context).apply {
        isFillViewport=true
        isHorizontalScrollBarEnabled=false
        addView(stack(true).apply {
            val keys=listOf("Esc" to "\u001b","Tab" to "\t","Ctrl+C" to "\u0003","↑" to "\u001b[A",
                "↓" to "\u001b[B","←" to "\u001b[D","→" to "\u001b[C")
            for((name,data) in keys) {
                shortcut(name,if(name=="Ctrl+C") 1.65f else 1f,false) {
                    val text=command.text.toString()
                    send((if(name=="Tab") text else "")+data)
                    if(name=="Tab") command.text.clear()
                }
            }
        })
    }
    dock.attach(controls)
    dock.attach(composer)
    attach(dock)
}

fun MainActivity.browse(s: Server,path: String) {
    if(s.loading) return
    val remote=s.link ?: return
    s.loading=true
    pool.execute {
        val result=runCatching {
            remote.files { fs ->
                fs.cd(sftpPath(path))
                val cwd=fs.pwd()
                val data=mutableListOf<ChannelSftp.LsEntry>()
                fs.ls(".") {
                    if(it.filename!="." && it.filename!="..") data.add(it)
                    if(data.size>1000) ChannelSftp.LsEntrySelector.BREAK else ChannelSftp.LsEntrySelector.CONTINUE
                }
                cwd to data.sortedWith(compareBy({ !it.attrs.isDir },{ it.filename }))
            }
        }
        runOnUiThread {
            if(remote!==s.link) return@runOnUiThread
            s.loading=false
            result.onSuccess { s.directory=it.first; s.entries=it.second }
                .onFailure { toast("无法打开 SFTP 目录") }
            if(showingFiles(s)) render(false)
        }
    }
}

private fun MainActivity.transfer(s: Server, name: String, work: (ChannelSftp)->Unit) {
    val link=s.link ?: return
    if(s.transfer.isNotEmpty()) { toast("已有文件正在传输"); return }
    s.transfer=name
    render()
    pool.execute {
        val result=runCatching { link.files(work) }
        runOnUiThread {
            if(s.link!==link) return@runOnUiThread
            s.transfer=""
            val status=if(result.isSuccess) "文件传输完成" else "传输失败，检查权限和目标文件是否已存在"
            toast(status)
            notice(s.address.name+" · "+status)
            if(showingFiles(s)) browse(s,s.directory)
        }
    }
}

fun MainActivity.files(body: LinearLayout,s: Server) = with(body) {
    val directory=s.directory
    card {
        label("远程目录  ·  SFTP",17,INK,true)
        label(directory,14,SUB).setTextIsSelectable(true)
        row {
            button("上一级",weight=1f) { browse(s,directory.trimEnd('/')+"/..") }
            button("刷新",weight=1f) { browse(s,directory) }
            button("上传",true,1f) {
                pick { uri ->
                    val name=contentResolver.query(uri,arrayOf(OpenableColumns.DISPLAY_NAME),null,null,null)?.use {
                        if(it.moveToFirst()) it.getString(0) else null
                    } ?: "upload"
                    if(name.isBlank() || name=="." || name==".." || name.contains('/') || name.contains('\u0000')) {
                        toast("文件名无效")
                        return@pick
                    }
                    val dest=sftpPath(directory.trimEnd('/')+"/"+name)
                    val tmp=sftpPath(directory.trimEnd('/')+"/.upload-"+UUID.randomUUID())
                    AlertDialog.Builder(this@files).setTitle("上传文件").setMessage("发送 "+name+" 到 "+directory+"？同名文件将跳过。")
                        .setPositiveButton("上传") { _,_ ->
                            transfer(s,name) { fs ->
                                try {
                                    fs.lstat(dest)
                                    error("目标已存在")
                                } catch(e: SftpException) {
                                    if(e.id!=ChannelSftp.SSH_FX_NO_SUCH_FILE) throw e
                                }
                                try {
                                    contentResolver.openInputStream(uri)!!.use { fs.put(it,tmp) }
                                    fs.rename(tmp,dest)
                                } catch(e: Exception) {
                                    runCatching { fs.rm(tmp) }
                                    throw e
                                }
                            }
                        }.setNegativeButton("取消",null).show()
                }
            }
        }
        if(s.loading) label("正在加载目录…",13,BLUE)
        if(s.transfer.isNotEmpty()) label("正在传输  ·  "+s.transfer,14,TEAL,true)
    }
    if(s.entries.size>1000) label("仅显示前 1000 项",13,SUB)
    for(entry in s.entries.take(1000)) {
        val name=entry.filename
        if(name.contains('/')) continue
        val path=directory.trimEnd('/')+"/"+name
        val folder=entry.attrs.isDir
        val line=label((if(folder) "▸   " else "↓   ")+name+if(folder) "" else "    "+size(entry.attrs.size.toDouble()),15,if(folder) BLUE else INK)
        line.minHeight=dp(46)
        line.setOnClickListener {
            if(folder) browse(s,path) else pick(name) { uri ->
                transfer(s,name) { fs ->
                    contentResolver.openOutputStream(uri,"wt")!!.use { fs.get(sftpPath(path),it) }
                }
            }
        }
        line.setOnLongClickListener {
            val details=stack()
            details.label(path,14,INK).setTextIsSelectable(true)
            dialog("文件路径",details,"用于训练看板") {
                if(s.link?.serving==true) { toast("请先停止 TensorBoard"); false }
                else { s.training=Training(path); external=false; open(Page.TRAIN,s); true }
            }
            true
        }
    }
}

private fun MainActivity.inspect(s: Server,title: String,command: String) {
    task(s,"") { link ->
        val output=link.exec(command)
        runOnUiThread {
            if(s.link!==link || isDestroyed) return@runOnUiThread
            val form=stack()
            val view=form.label(output.take(64000).ifBlank { "未返回数据" },12)
            view.typeface=Typeface.MONOSPACE
            view.setTextIsSelectable(true)
            dialog(title,form,"完成") { true }
        }
    }
}
fun MainActivity.tools(body: LinearLayout,s: Server) = with(body) {
    label("工作区工具",20,INK,true)
    card {
        button("进程管理  ·  监督、脚本与端口",true) { presentBench(s,"process") }
        button("Git Graph  ·  提交与更改") { presentBench(s,"git") }
        button("训练综合看板") { presentBench(s,"training") }
        button("GPU 进程与显存") { inspect(s,"GPU 进程","nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv 2>&1") }
        button("Conda 环境") { inspect(s,"Conda 环境","conda env list 2>&1") }
    }
    card {
        button("GPU 雷达") { open(Page.RADAR) }
        button("消息中心") { open(Page.MESSAGES) }
        button("提醒设置") { open(Page.SETTINGS) }
        button("断开 SSH") { disconnect(s); open(Page.HOME) }
    }
    Unit
}
