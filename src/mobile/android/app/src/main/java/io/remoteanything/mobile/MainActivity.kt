package io.remoteanything.mobile

import android.app.*
import android.content.*
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Typeface
import android.net.Uri
import android.os.*
import android.util.Rational
import android.view.*
import android.widget.*
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.*

enum class Page(val title: String) {
    HOME("服务器"), RADAR("GPU 雷达"), MESSAGES("消息"), SETTINGS("设置"),
    STATUS("资源"), TRAIN("训练"), TERMINAL("终端"), FILES("文件"), TOOLS("更多")
}

class MainActivity : Views() {
    val prefs by lazy { getSharedPreferences("hosts",MODE_PRIVATE) }
    val pool = Executors.newFixedThreadPool(4)
    private val samplingPool = Executors.newFixedThreadPool(3)
    private val cleanup = Executors.newSingleThreadExecutor()
    private var refreshPending = false
    private var displayedNetwork: NetworkState? = null
    private val redraw = Runnable {
        refreshPending = false
        if(active || isInPictureInPictureMode) render()
    }
    fun postTerminal(flush: () -> Unit) { main.postDelayed({ flush() }, 50) }
    private val main = Handler(Looper.getMainLooper())
    private val notices by lazy { getSystemService(NotificationManager::class.java)!! }
    private val servers = mutableListOf<Server>()
    private val messages = ArrayDeque<String>()
    private var banner: TextView? = null
    private var unread = 0
    private var active = true
    private var current: Server? = null
    private var page = Page.HOME
    private var filter = 0
    private var model = ""
    private var minutes = 5
    private var maxLoad = 5
    private var maxMem = 1024
    var external = false
    var smooth = false
    fun showingFiles(s: Server) = current===s && page==Page.FILES
    var terminalOwner: Server? = null
    var terminalText: TextView? = null
    var picker: ((Uri)->Unit)? = null
    lateinit var scroll: ScrollView
    private lateinit var frame: LinearLayout
    private var bench: Workbench? = null
    fun presentBench(server:Server,kind:String){
        if(bench!=null || (kind!="archive" && !server.online)) return
        bench=runCatching { Workbench(this,server,kind) }.getOrElse {
            toast("请启用 Android 系统 WebView 后重试")
            return
        }
        render()
    }
    fun leaveBench(target:Page?=null){
        bench?.dispose()
        bench=null
        if(target!=null)open(target,current) else render()
    }
    @Deprecated("System memory hint")
    override fun onTrimMemory(level:Int){
        super.onTrimMemory(level)
        if(!active && !isInPictureInPictureMode) {
            if(level>=ComponentCallbacks2.TRIM_MEMORY_BACKGROUND){
                bench?.dispose()
                bench=null
            }
            servers.forEach { it.trimHistory() }
        }
    }
    private val events by lazy { assets.open("events.py").bufferedReader().use { it.readText() } }
    private val probe by lazy { assets.open("probe.py").bufferedReader().use { it.readText() } }
    private val tick = object: Runnable {
        override fun run() {
            if (active || isInPictureInPictureMode) {
                for(s in servers) poll(s)
                // A stalled request has no callback to change the badge. Reuse the
                // existing tick and redraw once when crossing the freshness limit.
                val host=current
                if(page==Page.STATUS && host!=null && !isInPictureInPictureMode &&
                    host.networkState(SystemClock.elapsedRealtime())!=displayedNetwork) refreshSoon()
            }
            main.postDelayed(this,1000)
        }
    }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        window.statusBarColor=WHITE
        window.navigationBarColor=WHITE
        window.decorView.systemUiVisibility=View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        frame=stack()
        setContentView(frame)
        if(Build.VERSION.SDK_INT>=35) frame.setOnApplyWindowInsetsListener { view,insets ->
            val edge=insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or WindowInsets.Type.displayCutout())
            view.setPadding(edge.left,edge.top,edge.right,edge.bottom)
            insets
        }
        maxLoad=prefs.getInt("load",5)
        maxMem=prefs.getInt("memory",1024)
        val list=JSONArray(prefs.getString("servers","[]")!!)
        for(i in 0 until list.length()) {
            val o=list.getJSONObject(i)
            servers.add(Server(Address(o.getString("name"),o.getString("host"),o.getInt("port"),o.getString("user"))))
        }
        notices.createNotificationChannel(NotificationChannel("events","连接与资源提醒",NotificationManager.IMPORTANCE_DEFAULT))
        render()
        main.post(tick)
    }

    override fun onStart() {
        super.onStart()
        active=true
        bench?.foreground(true)
        if(terminalOwner==null && ::frame.isInitialized) refreshSoon()
    }
    override fun onStop() {
        active=false
        dismissBanner()
        bench?.foreground(false)
        super.onStop()
    }
    override fun onDestroy() {
        bench?.dispose()
        bench=null
        main.removeCallbacks(tick)
        main.removeCallbacks(redraw)
        picker=null
        servers.forEach { disconnect(it) }
        samplingPool.shutdownNow()
        pool.shutdown()
        cleanup.shutdown()
        super.onDestroy()
    }
    override fun onConfigurationChanged(config: Configuration) {
        super.onConfigurationChanged(config)
        render()
    }
    override fun onPictureInPictureModeChanged(pip: Boolean, config: Configuration) {
        super.onPictureInPictureModeChanged(pip,config)
        render()
    }
    override fun onBackPressed() {
        if(bench!=null)bench?.back() else if(page!=Page.HOME) open(Page.HOME) else super.onBackPressed()
    }
    override fun onActivityResult(code: Int, result: Int, data: Intent?) {
        super.onActivityResult(code,result,data)
        if(code!=42) return
        val action=picker
        picker=null
        if(result==RESULT_OK) data?.data?.let { action?.invoke(it) }
    }
    fun pick(name: String?=null, accept: (Uri)->Unit) {
        picker=accept
        val intent=Intent(if(name==null) Intent.ACTION_OPEN_DOCUMENT else Intent.ACTION_CREATE_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.type="*/*"
        if(name!=null) intent.putExtra(Intent.EXTRA_TITLE,name)
        startActivityForResult(intent,42)
    }

    private fun dismissBanner() {
        banner?.let { (it.parent as? ViewGroup)?.removeView(it) }
        banner=null
    }

    private fun showBanner(message:String) {
        val parent=window.decorView as? FrameLayout ?: return
        dismissBanner()
        val alert=TextView(this).apply {
            text=message
            textSize=15f
            maxLines=3
            ellipsize=android.text.TextUtils.TruncateAt.END
            setTextColor(WHITE)
            background=rounded(INK,14)
            elevation=dp(10).toFloat()
            setPadding(dp(16),dp(12),dp(16),dp(12))
            accessibilityLiveRegion=View.ACCESSIBILITY_LIVE_REGION_POLITE
            setOnClickListener { dismissBanner(); open(Page.MESSAGES) }
        }
        parent.addView(alert,FrameLayout.LayoutParams(-2,-2,Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
            setMargins(dp(12),dp(44),dp(12),dp(12))
        })
        banner=alert
        main.postDelayed({ if(banner===alert) dismissBanner() },4400)
    }
    fun notice(message: String, notify: Boolean=true, shown: Boolean=false) {
        messages.addFirst(stamp(System.currentTimeMillis())+"   "+message)
        while(messages.size>100) messages.removeLast()
        if(page!=Page.MESSAGES) unread++
        if(!notify) return
        if(active || isInPictureInPictureMode) {
            if(!shown && page!=Page.MESSAGES && !isInPictureInPictureMode && prefs.getBoolean("inside",true)) showBanner(message)
            if(page==Page.MESSAGES)refreshSoon()
            return
        }
        if(!prefs.getBoolean("notify",false) || !notices.areNotificationsEnabled()) return
        val launch=Intent(this,MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val tap=PendingIntent.getActivity(this,0,launch,PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n=Notification.Builder(this,"events").setSmallIcon(R.drawable.notify)
            .setContentTitle("RemoteAnything").setContentText(if(prefs.getBoolean("privateAlerts",true)) "有新消息，请打开应用查看" else message)
            .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(tap).build()
        runCatching { notices.notify(message.hashCode(),n) }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        open(Page.MESSAGES)
    }
    fun open(p: Page, server: Server?=null) {
        bench?.dispose()
        bench=null
        page=p
        current=server
        if(page==Page.MESSAGES) unread=0
        if(page==Page.TERMINAL && server!=null) startTerminal(server)
        if(page==Page.FILES && server!=null) browse(server,server.directory)
        render(false)
    }
    private fun refreshSoon() {
        if(!refreshPending && !isDestroyed) {
            refreshPending=true
            main.postDelayed(redraw,80)
        }
    }
    fun refresh(s: Server) {
        if(current==null || (s==current && page!=Page.TERMINAL && page!=Page.FILES && page!=Page.TOOLS)) refreshSoon()
    }
    private fun saveServers() {
        prefs.edit().putString("servers",JSONArray(servers.map { it.address.json() }).toString()).apply()
    }
    fun disconnect(s: Server) {
        if(bench?.server===s){ bench?.dispose();bench=null }
        s.watches="[]"
        s.terminalDraft=""
        val link=s.link
        s.link=null
        s.boardNote=""
        s.boardBusy=false
        s.busy=false
        s.sampling=false
        s.loading=false
        s.transfer=""
        s.releaseSamples()
        s.terminalBuffer?.close()
        s.terminalBuffer=null
        s.terminal=""
        s.entries=emptyList()
        if(link!=null) cleanup.execute { link.close() }
    }

    private fun verify(s: Server, fingerprint: String): Boolean {
        val key="pin:"+s.address.endpoint.lowercase()
        val known=prefs.getString(key,null)
        if(known!=null) {
            check(known==fingerprint) { "主机密钥已变更，连接已拒绝。请向管理员核实。" }
            return true
        }
        val decision=CompletableFuture<Boolean>()
        runOnUiThread {
            if(isDestroyed || !s.busy) decision.complete(false) else {
                val form=stack()
                form.label(s.address.endpoint,16,INK,true)
                form.label("请与管理员提供的 SSH 主机密钥指纹核对。只有完全一致时才继续。")
                form.label(fingerprint,14,BLUE,true).setTextIsSelectable(true)
                val d=dialog("首次连接 · 验证主机",form,"指纹一致，信任") {
                    decision.complete(true)
                    true
                }
                d.setOnDismissListener { decision.complete(false) }
                main.postDelayed({ if(d.isShowing) d.dismiss() },55000)
            }
        }
        if(!decision.get(60,TimeUnit.SECONDS)) return false
        synchronized(prefs) {
            val existing=prefs.getString(key,null)
            return if(existing!=null) existing==fingerprint else prefs.edit().putString(key,fingerprint).commit()
        }
    }

    private fun login(existing: Server?=null) {
        val a=existing?.address
        val form=stack()
        val title=form.field("服务器名称（选填）",a?.name.orEmpty())
        val host=form.field("地址",a?.host.orEmpty())
        val port=form.field("端口",a?.port?.toString()?:"22")
        val user=form.field("用户名",a?.user.orEmpty())
        form.label("登录方式",15,INK,true)
        val controls=stack(true)
        form.attach(controls)
        val key=form.field("粘贴 OpenSSH / PEM 私钥",pass=true)
        key.setSingleLine(false)
        key.maxLines=5
        key.visibility=View.GONE
        val secret=form.field("SSH 登录密码",pass=true)
        var useKey=false
        fun mode(enabled: Boolean) {
            useKey=enabled
            key.visibility=if(enabled) View.VISIBLE else View.GONE
            secret.hint=if(enabled) "私钥口令（如有）" else "SSH 登录密码"
        }
        controls.button("密码",weight=1f) { mode(false) }
        controls.button("密钥文件",weight=1f) {
            mode(true)
            pick { uri ->
                pool.execute {
                    val result=runCatching {
                        val buffer=ByteArray(262145)
                        val n=contentResolver.openInputStream(uri)!!.use {
                            var count=0
                            while(count<buffer.size) {
                                val read=it.read(buffer,count,buffer.size-count)
                                if(read<0) break
                                count+=read
                            }
                            count
                        }
                        check(n in 1..262144)
                        String(buffer,0,n,Charsets.UTF_8).also { buffer.fill(0) }
                    }
                    runOnUiThread { result.onSuccess { key.setText(it) }.onFailure { toast("私钥不可读或超过 256 KiB") } }
                }
            }
        }
        controls.button("粘贴密钥",weight=1f) { mode(true); key.requestFocus() }
        form.label("只保存地址、用户名与主机指纹。密码和私钥仅用于本次连接。",12,SUB)
        val d=dialog("SSH 连接",form,"连接服务器") {
            val hostname=host.text.toString().trim().removeSurrounding("[","]")
            val username=user.text.toString().trim()
            val number=port.text.toString().toIntOrNull() ?: 0
            if(hostname.isBlank() || username.isBlank() || number !in 1..65535 ||
                (useKey && key.text.isBlank()) || (!useKey && secret.text.isEmpty())) {
                toast("请检查地址、端口、用户名和登录凭据")
                false
            } else {
                val address=Address(title.text.toString().trim().ifBlank { hostname },hostname,number,username)
                val server=servers.find { it.address.id==address.id } ?: Server(address).also { servers.add(it) }
                if(!server.busy && !server.online) {
                    val bytes=if(useKey) (key.text.toString().trim()+"\n").toByteArray() else null
                    connect(server,secret.text.toString().toByteArray(),bytes)
                } else toast("该服务器已连接或正在连接")
                true
            }
        }
        d.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        d.setOnDismissListener { secret.text.clear(); key.text.clear() }
    }

    private fun connect(s: Server, secret: ByteArray, key: ByteArray?) {
        val link=Remote(s.address)
        s.link=link
        s.busy=true
        s.issue=""
        render()
        pool.execute {
            val result=runCatching { link.connect(secret,key) { verify(s,it) } }
            runOnUiThread {
                if(s.link!==link || isDestroyed) { Thread { link.close() }.start(); return@runOnUiThread }
                s.busy=false
                result.onSuccess {
                    s.history.clear()
                    s.lastResponseMs=SystemClock.elapsedRealtime()
                    s.idle=emptySet()
                    s.alerted=emptySet()
                    saveServers()
                    notice(s.address.name+" · SSH 已连接",false)
                    open(Page.STATUS,s)
                    poll(s)
                }.onFailure {
                    disconnect(s)
                    s.issue=if(it is IllegalStateException) it.message.orEmpty() else "连接失败，请核对主机指纹、地址和凭据"
                    notice(s.address.name+" · "+s.issue,false)
                    render()
                }
            }
        }
    }

    private fun poll(s: Server) {
        val link=s.link ?: return
        if(s.busy) return
        if(!link.connected) {
            disconnect(s)
            s.issue="SSH 已断开"
            notice(s.address.name+" · SSH 已断开")
            render()
            return
        }
        if(!s.boardBusy && link.localPort!=0 && !link.serving) {
            s.boardBusy=true
            pool.execute {
                val expired=link.releaseExpiredBoard()
                runOnUiThread {
                    if(s.link===link) {
                        s.boardBusy=false
                        if(expired) {
                            s.boardNote="失败 · TensorBoard 服务已退出，请检查后重新启动"
                            notice(s.address.name+" · "+s.boardNote)
                            refresh(s)
                        }
                    }
                }
            }
        }
        val now=System.currentTimeMillis()
        if(!s.sampling && now>=s.next) {
            s.sampling=true
            s.next=now+5000
            val watches=if(bench?.server===s && bench?.page=="process")"[]" else s.watches
            samplingPool.execute {
                val result=runCatching {
                    val request=if(watches=="[]")null else JSONObject().put("watches",JSONArray(watches))
                    link.python(probe,"RA_METRICS ",request)
                }
                runOnUiThread {
                    if(link!==s.link) return@runOnUiThread
                    s.sampling=false
                    runCatching {
                        val cap = 2160 / maxOf(1,servers.count { it.online })
                        val data=result.getOrThrow()
                        s.append(data,System.currentTimeMillis()-now,cap)
                        if(s.watches==watches && data.has("watchState") && !(bench?.server===s&&bench?.page=="process")){
                            val updated=data.getString("watchState")
                            if(updated.length<=65536)s.watches=updated
                            val exits=data.optJSONArray("exits")?:JSONArray()
                            for(i in 0 until minOf(32,exits.length()))
                                notice(s.address.name+" · 监视进程已退出 · PID "+exits.optInt(i))
                        }
                        s.lastResponseMs=SystemClock.elapsedRealtime()
                        s.issue=""
                        val idle=s.latest!!.gpus.filter { idle(it) }.map { it.index }.toSet()
                        val stable=s.idle.intersect(idle)
                        for(index in stable-s.alerted) notice(s.address.name+" · GPU "+index+" 已空闲")
                        s.idle=idle
                        s.alerted=stable
                    }.onFailure { s.issue="资源采集失败，请检查远程 Linux 和 Python 3" }
                    if(page==Page.STATUS || page==Page.HOME || page==Page.RADAR || isInPictureInPictureMode) refresh(s)
                }
            }
        }
        val tr=s.training ?: return
        if(bench?.server===s&&bench?.page=="training")return
        if(tr.busy || now<tr.next) return
        tr.busy=true
        val request=tr.request()
        val prior=tr.lines
        val sources=servers.count { it.online && it.training!=null }
        val budget=minOf(80000,160000/maxOf(1,sources))
        samplingPool.execute {
            val result=runCatching {
                tr.prepare(link.python(events,"RA_EVENTS ",request),prior,budget)
            }
            runOnUiThread {
                if(s.link!==link || s.training!==tr) return@runOnUiThread
                tr.busy=false
                result.onSuccess { tr.commit(it) }.onFailure {
                    tr.status=if(it is IllegalStateException) it.message.orEmpty() else "日志同步失败"
                    tr.next=System.currentTimeMillis()+15000
                }
                if(page==Page.TRAIN || isInPictureInPictureMode) refresh(s)
            }
        }
    }

    fun render(keep: Boolean=true) {
        if(isDestroyed) return
        main.removeCallbacks(redraw)
        refreshPending=false
        bench?.let { sheet ->
            if(!isInPictureInPictureMode){
                if(frame.tag!==sheet){
                    frame.removeAllViews()
                    frame.tag=sheet
                    sheet.show(frame)
                }
                return
            }
        }
        frame.tag=null
        val y=if(keep && ::scroll.isInitialized) scroll.scrollY else 0
        frame.removeAllViews()
        frame.setBackgroundColor(BG)
        terminalText=null
        terminalOwner=null
        val s=current
        if(isInPictureInPictureMode && s!=null) {
            if(::scroll.isInitialized) scroll.removeAllViews()
            frame.setBackgroundColor(INK)
            // The activity frame retains its system insets when PiP is dismissed.
            val mini = stack()
            compact(mini,s)
            frame.attach(mini,1f,h=0)
            return
        }
        val head=stack(true)
        head.setBackgroundColor(WHITE)
        head.setPadding(dp(9),dp(6),dp(9),dp(6))
        if(s==null) {
            if(page==Page.HOME) head.attach(ImageView(this).apply { setImageResource(R.drawable.icon); adjustViewBounds=true },h=30,margin=4)
            head.label(if(page==Page.HOME) "RemoteAnything" else page.title,19,INK,true,1f)
            when(page) {
                Page.HOME -> head.button("＋",true) { login() }
                Page.RADAR -> head.button("空闲条件") { thresholds() }
                Page.MESSAGES -> head.button("清空") { messages.clear(); render() }
                else -> Unit
            }
        } else {
            head.setPadding(dp(3),dp(5),dp(9),dp(5))
            head.button("") { open(Page.HOME) }.apply {
                minWidth=dp(44)
                background=null
                contentDescription="返回服务器列表"
                setCompoundDrawables(headerIcon(HeaderIcon.BACK),null,null,null)
            }
            val serverTitle=TextView(this).apply {
                text=s.address.name
                setTextColor(INK)
                textSize=18f
                typeface=Typeface.DEFAULT_BOLD
                maxLines=1
                minHeight=dp(48)
                gravity=Gravity.CENTER_VERTICAL or Gravity.START
                ellipsize=android.text.TextUtils.TruncateAt.END
                compoundDrawablePadding=dp(6)
                setCompoundDrawables(null,null,headerIcon(HeaderIcon.DOWN),null)
                contentDescription=s.address.name+"，切换服务器"
                isFocusable=true
                setOnClickListener {
                    val list=servers.filter { it.online }
                    if(list.isEmpty()) { open(Page.HOME); return@setOnClickListener }
                    AlertDialog.Builder(this@MainActivity).setItems(list.map { it.address.name }.toTypedArray()) { _,i -> open(page,list[i]) }.show()
                }
            }
            head.attach(FrameLayout(this).apply {
                addView(serverTitle,FrameLayout.LayoutParams(-2,-2))
            },1f)
            head.button(if(s.online) "在线" else "重连") { if(s.online) manage(s) else login(s) }.apply {
                background=null
                setTextColor(if(s.online) TEAL else BLUE)
                if(s.online) {
                    compoundDrawablePadding=dp(5)
                    setCompoundDrawables(rounded(TEAL,4).apply { setBounds(0,0,dp(7),dp(7)) },null,null,null)
                    contentDescription="在线，管理连接"
                }
            }
            if(page==Page.TRAIN || page==Page.STATUS) {
                head.addView(View(this).apply { setBackgroundColor(0xffdce4f2.toInt()) },
                    LinearLayout.LayoutParams(dp(1),dp(18)))
                head.button("小窗") {
                    if(packageManager.hasSystemFeature(PackageManager.FEATURE_PICTURE_IN_PICTURE)) {
                        runCatching { enterPictureInPictureMode(PictureInPictureParams.Builder().setAspectRatio(Rational(4,3)).build()) }
                            .onFailure { toast("请允许系统画中画权限") }
                    } else toast("设备不支持画中画")
                }.apply {
                    background=null
                    compoundDrawablePadding=dp(5)
                    setCompoundDrawables(headerIcon(HeaderIcon.PIP),null,null,null)
                }
            }
        }
        val guide=when(page){
            Page.STATUS,Page.RADAR->"resources"
            Page.TRAIN->"tensorboard"
            Page.FILES,Page.TERMINAL->"files"
            Page.SETTINGS,Page.MESSAGES->"settings"
            else->"mobile"
        }
        head.button("?"){openGuide(guide)}.apply{
            minWidth=dp(38)
            background=null
            contentDescription="本页帮助"
        }
        frame.attach(head)
        val shell=page==Page.TERMINAL && s!=null
        scroll=if(shell) TranscriptPane(this) else ScrollView(this)
        val body=if(shell) {
            // Only the terminal transcript scrolls. The composer stays above the keyboard.
            TerminalLayout(this).also {
                terminal(it,requireNotNull(s))
                frame.attach(it,1f,h=0)
            }
        } else stack().also {
            it.setPadding(dp(9),dp(9),dp(9),dp(12))
            if(page==Page.TRAIN) {
                scroll.isVerticalFadingEdgeEnabled=true
                scroll.setFadingEdgeLength(dp(16))
            }
            scroll.addView(it)
            frame.attach(scroll,1f,h=0)
        }
        if(s==null) when(page) {
            Page.HOME -> body.home()
            Page.RADAR -> body.radar()
            Page.MESSAGES -> {
                if(messages.isEmpty()) body.card { label("暂时没有消息",15,SUB) }
                for(m in messages) body.card { label(m,14,INK,true).setTextIsSelectable(true) }
            }
            Page.SETTINGS -> body.settings()
            else -> Unit
        } else when(page) {
            Page.STATUS -> body.status(s)
            Page.TRAIN -> training(body,s)
            Page.TERMINAL -> Unit
            Page.FILES -> files(body,s)
            Page.TOOLS -> tools(body,s)
            else -> Unit
        }
        val nav=stack(true)
        nav.setBackgroundColor(WHITE)
        val pages=if(s==null) Page.entries.take(4) else Page.entries.drop(4)
        for(tab in pages) nav.button(tab.title+(if(tab==Page.MESSAGES && unread>0) " •" else ""),page==tab,1f) { open(tab,s) }
        frame.attach(nav)
        val pane=scroll
        if(!shell) pane.post { if(scroll===pane) pane.scrollTo(0,y) }
    }

    private fun idle(g: Gpu) = Core.idle(g.load.toDouble(),g.used.toDouble(),maxLoad.toDouble(),maxMem.toDouble())
    private fun available(s: Server) = if(s.online && s.issue.isBlank()) s.latest?.gpus.orEmpty() else emptyList()
    private fun manage(s: Server) {
        val items=if(s.online) arrayOf("断开连接") else arrayOf("重新连接","移除服务器","重置主机信任")
        AlertDialog.Builder(this).setTitle(s.address.id).setItems(items) { _,i ->
            when {
                s.online -> { disconnect(s); open(Page.HOME) }
                i==0 -> login(s)
                i==1 -> { disconnect(s); servers.remove(s); saveServers(); render() }
                else -> AlertDialog.Builder(this).setMessage("请先联系管理员核实变更。重置后再次连接需要重新核对指纹。")
                    .setPositiveButton("重置") { _,_ -> prefs.edit().remove("pin:"+s.address.endpoint.lowercase()).apply() }
                    .setNegativeButton("取消",null).show()
            }
        }.show()
    }
    private fun LinearLayout.home() {
        val online=servers.count { it.online }
        val gpu=servers.flatMap { available(it) }
        card(true) {
            label("●  在线服务器",13,WHITE,true)
            label(online.toString()+" / "+servers.size+" 台",28,WHITE,true)
            label("可用 GPU   "+gpu.size+"       空闲   "+gpu.count { idle(it) },15,WHITE,true)
        }
        button("本机实验库  ·  离线分析") { presentBench(Server(Address("本机","",0,"")),"archive") }
        label("我的服务器",18,INK,true)
        if(servers.isEmpty()) card {
            label("连接第一台 Linux 服务器",17,INK,true)
            label("通过 SSH 查看资源、跟踪训练或传输文件。",14,SUB)
            button("＋ 新建 SSH 连接",true) { login() }
        }
        for(s in servers) card {
            row {
                label(s.address.name,17,INK,true,1f)
                button(if(s.busy) "连接中" else if(s.online) "● 在线" else "连接") { if(!s.busy) { if(s.online) manage(s) else login(s) } }
            }
            label(s.address.id,13,SUB)
            if(s.issue.isNotBlank()) label(s.issue,12,RED)
            if(s.online) s.latest?.let {
                label("CPU  "+percent(it.rates[0])+"     内存  "+percent(100*it.memory[0]/it.memory[1])+
                    "     空闲 GPU  "+it.gpus.count { g->idle(g) }+" / "+it.gpus.size,14,BLUE,true)
            }
            setOnClickListener { if(!s.busy) { if(s.online) open(Page.STATUS,s) else login(s) } }
            setOnLongClickListener { if(!s.busy) manage(s); true }
        }
        if(servers.isNotEmpty()) label("轻触卡片进入工作区，长按管理连接",12,SUB)
    }

    private fun LinearLayout.radar() {
        val all=servers.flatMap { s -> available(s).map { s to it } }
        val list=all.filter { model.isEmpty() || it.second.name==model }
        val visible=if(filter==0) list else list.filter { idle(it.second)==(filter==1) }
        card {
            label("GPU 分布",18,INK,true)
            label("匹配   "+visible.size+" / "+list.size+"     空闲   "+list.count { idle(it.second) },20,TEAL,true)
            label("利用率 ≤ $maxLoad%  ·  已用显存 ≤ $maxMem MiB",13,SUB)
        }
        strip { for(name in listOf("")+all.map { it.second.name }.distinct()) button(name.ifBlank { "全部型号" },name==model){ model=name; render() } }
        row { listOf("全部","空闲","占用").forEachIndexed { i,name -> button(name,filter==i,1f) { filter=i; render() } } }
        for((s,g) in visible) gpu(s,g)
        if(all.isEmpty()) label("在线服务器尚未返回 NVIDIA GPU 数据",14,SUB)
        else if(visible.isEmpty()) label("没有符合当前筛选条件的 GPU",14,SUB)
    }
    private fun LinearLayout.gpu(s: Server,g: Gpu) {
        card {
            label("GPU "+g.index+"  ·  "+g.name,16,INK,true)
            label(s.address.name+"   "+(if(idle(g)) "空闲" else "占用或未知")+"   利用率 "+percent(g.load.toDouble()),14,if(idle(g)) TEAL else SUB)
            if(g.total>0 && g.used>=0) {
                label("已用显存  "+g.used+" / "+g.total+" MiB",13,SUB)
                meter(g.used.toDouble()/g.total,TEAL)
            }
            setOnClickListener {
                val d=stack()
                val values=s.history.mapNotNull { it.gpus.find { gpu -> gpu.index==g.index } }
                d.label("利用率  ·  "+percent(g.load.toDouble())+"     温度  "+if(g.temp>=0) g.temp.toString()+" ℃" else "—")
                d.attach(Plot(context,listOf(indexed(values.map { it.load.toDouble() }))),h=145)
                d.label("显存占用  ·  MiB")
                d.attach(Plot(context,listOf(indexed(values.map { it.used.toDouble() }))),h=145)
                dialog("GPU "+g.index+"  ·  "+g.name,d,"进入服务器") { open(Page.STATUS,s); true }
            }
        }
    }
    private fun LinearLayout.status(s: Server) {
        label("资源监视",22,INK,true)
        val state=s.networkState(SystemClock.elapsedRealtime())
        displayedNetwork=state
        if(s.issue.isNotBlank() && state!=NetworkState.OFFLINE)
            label(s.issue+(if(s.latest!=null) " · 显示上次采集" else ""),13,RED)
        val latest=s.latest ?: run { network(state,emptyList()); return }
        row { for(n in listOf(5,30,60)) button("$n 分钟",minutes==n,1f) { minutes=n; render() } }
        val records=s.history.filter { latest.time-it.time<minutes*60000 }
        card {
            label("CPU 利用率    "+percent(latest.rates[0])+"   ·   "+s.cores+" 核",16,INK,true)
            attach(Plot(context,listOf(indexed(records.map { it.rates[0] }))),h=110)
            label("系统内存    "+size(latest.memory[0]*1024)+" / "+size(latest.memory[1]*1024),15,INK,true)
            attach(Plot(context,listOf(indexed(records.map { 100*it.memory[0]/it.memory[1] }))),h=110)
        }
        network(state,records)
        card {
            label("存储空间",17,INK,true)
            for(row in s.disks.rows()) {
                label(row.getString(0)+"    "+size(row.getDouble(1))+" / "+size(row.getDouble(2)))
                meter(row.getDouble(1)/row.getDouble(2))
            }
        }
        for(g in latest.gpus) gpu(s,g)
    }
    private fun LinearLayout.network(state: NetworkState, records: List<Snapshot>) = card {
        val latest=records.lastOrNull()
        val (ink,fill)=when(state) {
            NetworkState.HEALTHY -> 0xff00725f.toInt() to 0xffe0f6ee.toInt()
            NetworkState.OFFLINE -> RED to 0xffffeaf0.toInt()
            NetworkState.DELAYED,NetworkState.FAILED -> 0xff925500.toInt() to 0xfffff1d7.toInt()
            else -> SUB to BG
        }
        row {
            label("网络速率",17,INK,true,1f)
            label(state.title,12,ink,true).apply {
                background=rounded(fill,18)
                compoundDrawablePadding=dp(5)
                setCompoundDrawables(rounded(ink,4).apply { setBounds(0,0,dp(7),dp(7)) },null,null,null)
                setPadding(dp(10),dp(5),dp(10),dp(5))
            }
        }
        val colors=intArrayOf(0xff007a68.toInt(),BLUE)
        row {
            for(n in 1..2) {
                val rate=latest?.rates?.get(n) ?: -1.0
                val value=if(state==NetworkState.HEALTHY && rate.isFinite() && rate>=0) size(rate)+"/s" else "—"
                attach(stack().apply {
                    background=rounded(if(n==1) 0xffeef9f6.toInt() else BG,12)
                    setPadding(dp(7),dp(2),dp(7),dp(3))
                    label(if(n==1) "↓ 接收" else "↑ 上传",13,colors[n-1],true)
                    label(value,17,INK,true).apply {
                        maxLines=1
                        setAutoSizeTextTypeUniformWithConfiguration(11,17,1,android.util.TypedValue.COMPLEX_UNIT_SP)
                    }
                },1f,margin=3)
            }
        }
        if(latest==null) return@card
        val peaks=(1..2).map { n ->
            records.maxOf { row -> row.rates[n].takeIf { it.isFinite() } ?: -1.0 }
        }
        val valid=(1..2).filter { n -> peaks[n-1]>=0 }
        if(valid.isNotEmpty()) {
            val max=peaks.max()
            val unit=when {
                max>=1_073_741_824 -> 1_073_741_824.0 to "GiB/s"
                max>=1_048_576 -> 1_048_576.0 to "MiB/s"
                max>=1024 -> 1024.0 to "KiB/s"
                else -> 1.0 to "B/s"
            }
            val inkByLine=valid.map { colors[it-1] }.toIntArray()
            attach(Plot(context,emptyList(),colors=inkByLine,zeroFloor=true,
                supply={ valid.map { n -> indexed(records.map { it.rates[n]/unit.first }) } }),h=138)
            label("单位 "+unit.second+"   ·   "+stamp(latest.time)+" 采样   ·   耗时 "+latest.latency+" ms",12,SUB)
        } else {
            label("等待两次有效的网卡计数",12,SUB)
        }
    }

    private fun thresholds() {
        val contents=stack()
        val load=contents.field("利用率上限 %",maxLoad.toString())
        val memory=contents.field("已用显存上限 MiB",maxMem.toString())
        contents.label("两个条件连续满足两次后提醒，直到再次占用前不重复发送。",13,SUB)
        dialog("空闲 GPU 判定",contents,"保存") {
            val cpu=load.text.toString().toIntOrNull() ?: -1
            val mib=memory.text.toString().toIntOrNull() ?: -1
            if(cpu !in 0..100 || mib<0) { toast("请检查阈值"); false }
            else {
                maxLoad=cpu
                maxMem=mib
                servers.forEach { it.idle=emptySet(); it.alerted=emptySet() }
                prefs.edit().putInt("load",cpu).putInt("memory",mib).apply()
                render()
                true
            }
        }
    }
    private fun LinearLayout.settings() {
        card {
            label("连接与提醒",17,INK,true)
            val inside=prefs.getBoolean("inside",true)
            button("前台应用内提醒  ·  "+if(inside) "已开启" else "未开启") {
                prefs.edit().putBoolean("inside",!inside).apply()
                render()
            }
            val notify=prefs.getBoolean("notify",false)
            button("后台系统通知  ·  "+if(notify && notices.areNotificationsEnabled()) "已开启" else "未开启") {
                prefs.edit().putBoolean("notify",!notify).apply()
                if(!notify && Build.VERSION.SDK_INT>=33) requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS),31)
                render()
            }
            val privacy=prefs.getBoolean("privateAlerts",true)
            button("隐藏系统通知详情  ·  "+if(privacy) "已开启" else "未开启") {
                prefs.edit().putBoolean("privateAlerts",!privacy).apply()
                render()
            }
            button("系统通知权限设置") {
                startActivity(Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(android.provider.Settings.EXTRA_APP_PACKAGE,packageName))
            }
            button("空闲 GPU 条件  ·  $maxLoad% / $maxMem MiB") { thresholds() }
            label("在应用可见或画中画时采集。切至后台后暂停轮询，系统可能回收连接。",13,SUB)
        }
    }
}
fun indexed(points: List<Double>) = points.flatMapIndexed { i,y ->
    if(y<0 || !y.isFinite()) emptyList() else listOf(i.toDouble(),y)
}.toDoubleArray()
