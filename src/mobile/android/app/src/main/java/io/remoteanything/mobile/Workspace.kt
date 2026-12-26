package io.remoteanything.mobile

import android.app.AlertDialog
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
            }.onFailure { toast(it.message?.take(180) ?: "操作失败") }
            refresh(s)
        }
    }
}

private val ansi=Regex("\u001b\\[[0-?]*[ -/]*[@-~]|\u001b\\][^\u0007]{0,2048}\u0007")
fun MainActivity.startTerminal(s: Server) {
    task(s,"") { remote ->
        val input=remote.terminal() ?: return@task
        val buffer=CharArray(4096)
        input.use {
            while(true) {
                val n=it.read(buffer)
                if(n<0) break
                val data=ansi.replace(String(buffer,0,n),"").replace("\r\n","\n").replace('\r','\n')
                runOnUiThread {
                    if(s.link!==remote) return@runOnUiThread
                    s.terminal=(s.terminal+data).takeLast(65536)
                    if(terminalOwner===s) terminalText?.let { text ->
                        text.text=s.terminal
                        text.post { if(terminalOwner===s) scroll.fullScroll(View.FOCUS_DOWN) }
                    }
                }
            }
        }
        runOnUiThread { if(s.link===remote) toast("终端会话结束，再次轻触终端可重新连接") }
    }
}

fun MainActivity.terminal(body: LinearLayout,s: Server) = with(body) {
    setBackgroundColor(INK)
    row {
        label("SSH  ·  交互终端",16,WHITE,true,1f)
        button("清屏") { s.terminal=""; terminalText?.text="" }
    }
    terminalOwner=s
    terminalText=label(s.terminal,13,0xffb8f2ea.toInt()).apply {
        minLines=14
        typeface=Typeface.MONOSPACE
        setTextIsSelectable(true)
    }
    val command=field("输入命令")
    command.typeface=Typeface.MONOSPACE
    fun send(data: String) = task(s,"") { it.send(data) }
    fun submit() {
        send(command.text.toString()+"\r")
        command.text.clear()
    }
    command.imeOptions=EditorInfo.IME_ACTION_SEND or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
    command.setOnEditorActionListener { _,action,_ ->
        if(action==EditorInfo.IME_ACTION_SEND) { submit(); true } else false
    }
    strip {
        for(cmd in listOf("pwd","ls -lh","nvidia-smi","conda env list")) button(cmd) { send(cmd+"\r") }
    }
    strip {
        val keys=listOf("Esc" to "\u001b","Tab" to "\t","Ctrl+C" to "\u0003","↑" to "\u001b[A",
            "↓" to "\u001b[B","←" to "\u001b[D","→" to "\u001b[C")
        for((name,data) in keys) button(name) {
            val text=command.text.toString()
            send((if(name=="Tab") text else "")+data)
            if(name=="Tab") command.text.clear()
        }
    }
    button("发送  ↵",true) { submit() }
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
        button("进程监视  ·  PID / CPU / RSS") { inspect(s,"进程监视","ps -u \"$(id -u)\" -o pid,%cpu,rss,stat,comm --sort=-rss | head -61") }
        button("GPU 进程与显存") { inspect(s,"GPU 进程","nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv 2>&1") }
        button("监听端口") { inspect(s,"监听端口","ss -lnt 2>&1 | head -100") }
        button("Conda 环境") { inspect(s,"Conda 环境","conda env list 2>&1") }
        button("Git 提交图  ·  只读") {
            val form=stack()
            val path=form.field("仓库路径",s.directory)
            dialog("Git 提交图",form,"查看") {
                inspect(s,"Git 提交图","git -C "+quote(path.text.toString())+" log --graph --decorate --oneline -60 2>&1")
                true
            }
        }
    }
    card {
        button("GPU 雷达") { open(Page.RADAR) }
        button("消息中心") { open(Page.MESSAGES) }
        button("提醒设置") { open(Page.SETTINGS) }
        button("断开 SSH") { disconnect(s); open(Page.HOME) }
    }
    Unit
}
