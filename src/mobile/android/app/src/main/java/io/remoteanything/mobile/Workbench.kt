package io.remoteanything.mobile

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.webkit.*
import android.widget.LinearLayout
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean

private const val HELP = "https://superexpertdoctor.github.io/RemoteAnything.github.io/"

fun MainActivity.openGuide(page: String) {
    runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(HELP+page+".html"))) }
        .onFailure { toast("没有可用的浏览器") }
}

// The renderer has no navigation, files or network permissions. The single
// message entry point only dispatches bundled probes on this connection.
@SuppressLint("SetJavaScriptEnabled")
class Workbench(val host: MainActivity, val server: Server, val page: String) {
    private val offline = page == "archive"
    private val link = if (offline) null else requireNotNull(server.link)
    private val library = ExperimentFiles(java.io.File(host.noBackupFilesDir,"experiments-v1"))
    private val web = WebView(host)
    private var granted = ""
    private var disposed = false
    private var started = false
    private var active = true
    private var dialog: AlertDialog? = null
    private val analysis = AnalysisClient()
    private val storageKey = "control-v1:"+server.address.id
    private val outstanding = AtomicBoolean()
    private val title = when (page) { "training" -> "实验中心"; "archive" -> "本机实验库"; "git" -> "Git Graph"; else -> "进程管理" }
    private val source = when (page) { "training" -> server.training?.path.orEmpty(); "git" -> server.repository; else -> "" }
    private fun literal(s: String) = JSONObject.quote(s).replace("\u2028","\\u2028").replace("\u2029","\\u2029")
    private fun script(name: String) = host.assets.open(name).bufferedReader().use { it.readText() }
    private fun valid() = !disposed && !host.isDestroyed && (offline || server.link===link)
    private fun evaluate(js: String) { if (valid()) web.evaluateJavascript(js,null) }

    init {
        web.settings.apply {
            allowFileAccess=false
            allowContentAccess=false
            blockNetworkLoads=true
            mixedContentMode=WebSettings.MIXED_CONTENT_NEVER_ALLOW
            javaScriptCanOpenWindowsAutomatically=false
            domStorageEnabled=false
            setSupportMultipleWindows(false)
            javaScriptEnabled=true
        }
        web.isLongClickable=true
        web.importantForAutofill=android.view.View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        web.webViewClient=object:WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest)=true
            override fun onPageFinished(view:WebView, url:String) {
                if(!valid() || started || !url.startsWith("https://remoteanything.invalid/")) return
                started=true
                val args=listOf(page,server.address.name,source,if(page=="process")server.watches else "[]",
                    if(page=="process")host.prefs.getString(storageKey,"{}").orEmpty() else "{}",
                    if(page=="training")server.address.id else "",host.prefs.getBoolean("inside",true).toString(),
                    if(page=="training")server.address.user else "",if(page=="training")server.address.host else "",
                    if(page=="training")server.address.port.toString() else "").joinToString(","){literal(it)}
                evaluate("RA.start("+args+")")
            }
            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail):Boolean {
                if(valid()){host.notice(title+" · 视图已关闭，请重新打开");host.leaveBench()}
                return true
            }
        }
        web.addJavascriptInterface(this,"Handset")
        host.pool.execute {
            val local=runCatching{script("workbench.html")}
            host.runOnUiThread {
                if(valid()) local.onSuccess {
                    web.loadDataWithBaseURL("https://remoteanything.invalid/",it,"text/html","UTF-8",null)
                }.onFailure { host.notice(title+" · 无法加载视图");host.leaveBench() }
            }
        }
    }
    fun show(frame: LinearLayout) = with(host) {
        val header=stack(true).apply {
            setBackgroundColor(WHITE)
            setPadding(dp(6),dp(5),dp(6),dp(5))
            button("") { this@Workbench.back() }.apply {
                contentDescription="返回"
                minWidth=dp(42)
                background=null
                setCompoundDrawables(headerIcon(HeaderIcon.BACK),null,null,null)
            }
            label(this@Workbench.title,18,INK,true,1f).apply {
                maxLines=1
                ellipsize=android.text.TextUtils.TruncateAt.END
            }
            button("?") { openGuide(when(page){"archive"->"experiments";"training"->"tensorboard";"git"->"git-graph";else->"processes"}) }.apply {
                contentDescription="本页帮助"
                minWidth=dp(42)
            }
        }
        frame.attach(header)
        (web.parent as? ViewGroup)?.removeView(web)
        frame.attach(web,1f,0)
    }
    fun back() {
        if(!started){host.leaveBench();return}
        web.evaluateJavascript("RA.back()"){if(it!="true" && valid())host.leaveBench()}
    }
    fun foreground(flag:Boolean) {
        if(disposed||flag==active)return
        active=flag
        if(flag) web.onResume()
        evaluate("window.RA&&RA.active("+flag+")")
        if(!flag){ analysis.cancel(); web.onPause() }
    }
    fun dispose() {
        if(disposed)return
        disposed=true
        analysis.cancel()
        dialog?.dismiss()
        dialog=null
        granted=""
        (web.parent as? ViewGroup)?.removeView(web)
        web.removeJavascriptInterface("Handset")
        web.destroy()
    }
    private fun reply(id:Int, value:String="null", error:String="") {
        outstanding.set(false)
        if(valid()) evaluate("RA.receive("+id+","+literal(value)+","+literal(error)+")")
    }
    @JavascriptInterface
    fun postMessage(text:String){
        if(text.length>5_000_000)return
        val packet=runCatching{JSONObject(text)}.getOrNull()?:return
        host.runOnUiThread {
            if(!valid())return@runOnUiThread
            val id=packet.optInt("id",-1)
            val kind=packet.optString("kind")
            val action=packet.optString("action")
            val payload=packet.optString("payload")
            val label=packet.optString("label").take(1700)
            val elevated=packet.optBoolean("elevate")
            if(kind=="report"&&id==0){
                host.notice(server.address.name+" · "+label.take(72)+if(action in listOf("exit","review","ai"))"" else "失败",shown=action!="exit")
                return@runOnUiThread
            }
            // These calls are local to the phone. No secrets or analysis prompts enter SSH.
            if (page=="process" && kind=="control" && id==0 && action=="save" && payload.length<=200000) {
                if (runCatching { JSONObject(payload).optInt("version")==1 }.getOrDefault(false)) {
                    val edit=host.prefs.edit()
                    if(payload=="{\"version\":1}")edit.remove(storageKey) else edit.putString(storageKey,payload)
                    edit.apply()
                }
                return@runOnUiThread
            }
            if(kind=="watch"&&page=="process"&&id==0&&payload.length<=32768){
                if(runCatching{JSONArray(payload).length()<=32}.getOrDefault(false))server.watches=payload
                return@runOnUiThread
            }
            if(id<=0||!outstanding.compareAndSet(false,true))return@runOnUiThread
            if(!active){reply(id,error="cancel");return@runOnUiThread}
            val data=runCatching{JSONObject(payload)}.getOrNull()
            if(data==null||!action.matches(Regex("[a-z-]{1,24}"))){reply(id,error="请求无效");return@runOnUiThread}
            if ((page=="training" || offline) && kind=="library" && !elevated && action!="weight") {
                when (action) {
                    "resources" -> reply(id, if(offline) "[]" else server.experimentResources())
                    "export" -> {
                        val name=data.optString("name")
                        if(!name.matches(Regex("[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,179}")) || host.picker!=null) {
                            reply(id,error="请选择可用的文件名")
                            return@runOnUiThread
                        }
                        runCatching {
                            host.pick(name) { uri ->
                                host.pool.execute {
                                    val ok=runCatching {
                                        requireNotNull(host.contentResolver.openOutputStream(uri,"wt")).use { library.export(data,it) }
                                    }.isSuccess
                                    host.runOnUiThread { if(!host.isDestroyed)host.notice(if(ok)"实验文件已导出" else "导出失败，请检查保存位置") }
                                }
                            }
                            reply(id,"true")
                        }.onFailure { host.picker=null; reply(id,error="无法打开文件选择器") }
                    }
                    else -> host.pool.execute {
                        val answer=runCatching { library.call(action,data) }
                        host.runOnUiThread {
                            answer.onSuccess { reply(id,it) }.onFailure { reply(id,error="本机实验库操作失败，请检查剩余空间并重新打开") }
                        }
                    }
                }
                return@runOnUiThread
            }
            if(page=="process" && kind=="ai" && !elevated && action in listOf("models","test","analyse") && payload.length<=20000) {
                host.pool.execute {
                    val value = runCatching { analysis.query(data) }.getOrNull()
                    host.runOnUiThread {
                        if(!active || !valid())reply(id,error="cancel")
                        else if(value==null)reply(id,error="无法连接 AI，请检查地址、网络或证书")
                        else reply(id,value)
                    }
                }
                return@runOnUiThread
            }
            val path=data.optString("path")
            if(page=="git"&&kind=="access"){
                granted=""
                if(action=="lock"){reply(id,"true");return@runOnUiThread}
                if(action!="unlock"||!path.startsWith("/")||server.repository!=path){reply(id,error="请先打开仓库");return@runOnUiThread}
                dialog=AlertDialog.Builder(host).setTitle("允许更改仓库？")
                    .setMessage(server.address.name+"\n"+path+"\n\n仅信任的仓库可开启写操作。Git 可能运行仓库钩子，终端使用当前账户权限。")
                    .setNegativeButton("取消"){_,_->reply(id,error="cancel")}
                    .setOnCancelListener {reply(id,error="cancel")}
                    .setPositiveButton("允许更改"){_,_->if(valid()&&active){granted=path;reply(id,"true")}else reply(id,error="cancel")}.show()
                return@runOnUiThread
            }
            if(page=="git"&&kind=="terminal"&&granted.isNotEmpty()&&path==granted){
                server.terminalDraft="cd -- "+quote(path)
                host.leaveBench(Page.TERMINAL)
                host.toast("已填入仓库路径，确认后发送")
                return@runOnUiThread
            }
            val allowed=when(page){
                "training"->kind=="events" || (kind=="related" && action in listOf("scan","stop")) ||
                    (kind=="artifacts" && action in listOf("scan","part","processes","browse","observe"))
                "process"->kind=="agent"
                "git"->kind=="reader"||kind=="worktree"
                else->false
            }
            if(!allowed || (elevated&&(kind!="agent"||action !in listOf("end","inspect")||payload.length>8192))){
                reply(id,error="此操作不可用");return@runOnUiThread
            }
            val scope=granted
            fun execute(password:String?) {
                if(!valid()||!active||scope!=granted){reply(id,error="cancel");return}
                host.pool.execute {
                    val output=runCatching {
                        val program=if(kind=="events")script("events.py")
                            else if(kind=="related") "__name__='ra'\n"+listOf("worker","agent","related_agent","mobile_rpc").joinToString("\n"){script(it+".py")}
                            else "__name__='ra'\n"+script(kind+".py")+"\n"+script("mobile_rpc.py")
                        val args=if(kind=="events")"" else " "+quote(action)+" "+quote(scope)+if(elevated)" "+quote(payload)else ""
                        val interpreter=if(elevated)"sudo -k -S -p '' -- /usr/bin/python3" else "python3"
                        val command=interpreter+" -I -B -u -c "+quote(program)+args
                        val prefix=if(kind=="events")"RA_EVENTS " else "RA_RESULT "
                        val raw=requireNotNull(link).exec(command,(password?:payload)+"\n")
                        val result=raw.lineSequence().firstOrNull { it.startsWith(prefix) }?.removePrefix(prefix)
                            ?:error(if(elevated)"sudo 授权失败" else "远端助手未返回数据，请检查 Python 3")
                        check(result.length<9*1024*1024){"数据超过移动端上限"}
                        val repo=if(kind=="reader"&&action=="page")JSONObject(result).optString("root") else ""
                        if(kind=="artifacts" && action=="part"){
                            val response=JSONObject(result)
                            if(response.has("error")) result to repo else {
                                data.put("chunk",response.getString("chunk"))
                                library.call("weight",data) to repo
                            }
                        } else result to repo
                    }
                    host.runOnUiThread{
                        if(valid()) output.onSuccess{ (body,repo)->
                            if(repo.isNotBlank())server.repository=repo
                            reply(id,body)
                        }.onFailure { reply(id,error=if(elevated)"sudo 授权失败，请检查密码与权限" else it.message?.take(180)?:"请求失败") }
                    }
                }
            }
            if(!elevated){execute(null);return@runOnUiThread}
            val content=host.stack().apply {setPadding(host.dp(22),host.dp(10),host.dp(22),0)}
            val secret=with(host){content.field("当前远程用户的 sudo 密码",pass=true)}
            secret.imeOptions=EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            secret.importantForAutofill=android.view.View.IMPORTANT_FOR_AUTOFILL_NO
            dialog=AlertDialog.Builder(host).setTitle("本次操作需要 sudo")
                .setMessage(server.address.name+"\n"+label).setView(content)
                .setOnCancelListener {reply(id,error="cancel")}
                .setNegativeButton("取消"){_,_->reply(id,error="cancel")}
                .setPositiveButton("继续"){_,_->
                    val pass=secret.text.toString()
                    if(pass.isEmpty()||pass.length>4096||pass.any{it=='\n'||it=='\r'||it=='\u0000'})reply(id,error="密码格式不正确")
                    else execute(pass)
                }.setOnDismissListener {secret.text.clear();dialog=null}.show()
        }
    }
}
