import { Lab } from './Lab'
import { common } from '@kit.AbilityKit'
import { preferences } from '@kit.ArkData'
import { picker, fileIo as fs } from '@kit.CoreFileKit'
import { util } from '@kit.ArkTS'
import { notificationManager } from '@kit.NotificationKit'
import { call } from 'libmetrics.so'
import { Server, Host, GPU, Snapshot, Trace, quoted, NetworkState } from './Monitor'

const navy = '#14223E'
const blue = '#315AE7'
const green = '#008C79'
const dim = '#586780'

class BoardCandidate {
  pid: number = 0
  port: number = 0
  identity: string = ''
}

@Styles function panel() {
  .width('100%').backgroundColor('#FFFFFF').padding(16).borderRadius(18)
}

const chartColors: string[] = [blue,'#008C79','#8650BE','#AE671F','#B13C7B']

function drawSeries(c: CanvasRenderingContext2D, lines: number[][]): void {
  c.clearRect(0,0,c.width,c.height)
  let low = Infinity
  let high = -Infinity
  let left = Infinity
  let right = -Infinity
  lines.forEach((points:number[])=>{
    for (let i = 0; i < points.length; i+=2) {
      low = Math.min(low,points[i+1])
      high = Math.max(high,points[i+1])
      left = Math.min(left,points[i])
      right = Math.max(right,points[i])
    }
  })
  c.lineWidth = 2
  lines.forEach((points:number[],index:number)=>{
    c.strokeStyle = chartColors[index%5]
    c.beginPath()
    for (let i=0; i<points.length; i+=2) {
      const x = 4+(c.width-8)*(points[i]-left)/Math.max(1,right-left)
      const y = high===low ? c.height/2 : c.height-6-(c.height-12)*(points[i+1]-low)/(high-low)
      if (points.length===2) c.arc(x,y,2.5,0,Math.PI*2)
      else if (i === 0) c.moveTo(x,y)
      else c.lineTo(x,y)
    }
    c.stroke()
  })
}

@Component
struct MetricPlot {
  @Prop @Watch('redraw') revision: number = 0
  read: () => number[][] = (): number[][] => []
  private visible: boolean = false
  private canvas: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true))

  private redraw(): void {
    if (this.visible) drawSeries(this.canvas, this.read())
  }
  build() {
    Canvas(this.canvas).width('100%').height(156)
      .onReady(() => this.redraw())
      .onVisibleAreaChange([0.0], (visible: boolean) => {
        this.visible = visible
        this.redraw()
      })
  }
}

function metricSection(tag: string): string {
  const slash = tag.indexOf('/')
  return slash < 0 ? '' : tag.substring(0, slash)
}

@Entry
@Component
struct Index {
  @State private page: string = '服务器'
  @State private lab: string = ''
  @State private foreground: boolean = true
  @State private small: boolean = false
  @State private host: string = ''
  @State private name: string = ''
  @State private port: string = '22'
  @State private user: string = ''
  @State private pwd: string = ''
  @State private privateKey: string = ''
  @State private authMode: string = 'password'
  @State private connecting: boolean = false
  private formRevision: number = 0
  @State private busy: boolean = false
  @State private hosts: Host[] = []
  @State private current: string = ''
  @State private online: string[] = []
  @State private state: Snapshot = new Snapshot()
  @State private network: NetworkState = NetworkState.Offline
  @State private notices: string[] = []
  @State private command: string = ''
  @State private terminal: string = ''
  @State private path: string = ''
  @State @Watch('chartsChanged') private metrics: Trace[] = []
  @State @Watch('chartsChanged') private metric: number = 0
  @State @Watch('chartsChanged') private chosenRuns: string[] = []
  @State private revision: number = 0
  @State private collapsed: string[] = []
  @State private branch: string = ''
  @State private leaf: string = ''
  private transcript: Scroller = new Scroller()
  private follow: boolean = true
  @State private status: string = ''
  @State private output: string = ''
  @State private remoteFile: string = ''
  @State private link: string = ''
  @State private external: boolean = false
  @State private env: string = ''
  @State private persistentBoard: boolean = false
  @State private boardNote: string = ''
  @State private boardForward: boolean = false
  @State private boardChoices: BoardCandidate[] = []
  @State private relatedPopup: boolean = false
  @State private remotePort: string = ''
  @State private localPort: string = ''
  @State private notificationsEnabled: boolean = false
  @State private inside: boolean = true
  @State private showDetails: boolean = false
  @State private banner: string = ''
  private bannerTimer: number = -1
  private notificationID: number = 0
  private localLibrary: Server = new Server({name:'本机',host:'',port:'',user:'',id:''},'')
  @State private info: string = ''
  private tabs: string[] = ['服务器','资源','训练','终端','文件','更多']
  private timer: number = -1
  private lifetime: number = 0
  private sessions: Map<string,Server> = new Map()
  private selected?: Server
  private ctx: common.UIAbilityContext = this.getUIContext().getHostContext() as common.UIAbilityContext
  private prefs?: preferences.Preferences
  @State private startupProblem: string = ''
  private probe: string = ''
  private events: string = ''
  private drawing: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true))

  aboutToAppear(): void {
    this.lifetime++
    this.loadLocalState()
  }

  private loadLocalState(): void {
    this.startupProblem = ''
    try {
      this.probe = this.readAsset('probe.py')
      this.events = this.readAsset('events.py')
    } catch (error) {
      this.startupProblem = (error as Error).message
      return
    }
    try {
      const store = preferences.getPreferencesSync(this.ctx, {name:'profiles'})
      const raw = store.getSync('servers','[]')
      if (typeof raw !== 'string') throw new Error('Invalid profiles')
      const saved = JSON.parse(raw) as Host[]
      if (!Array.isArray(saved) || !saved.every((h: Host) => h !== null &&
        typeof h.id === 'string' && typeof h.name === 'string' && typeof h.host === 'string' &&
        typeof h.port === 'string' && typeof h.user === 'string')) throw new Error('Invalid profiles')
      this.hosts = saved
      this.prefs = store
      this.inside = store.getSync('inside',true) as boolean
      this.showDetails = store.getSync('alertDetails',false) as boolean
      this.notificationsEnabled = store.getSync('systemAlerts',false) as boolean
    } catch {
      // Never write a blank list over an existing store or silently forget host pins.
      this.prefs = undefined
      this.startupProblem = '无法读取本机连接记录，已保留原数据。请重试或重启应用。'
    }
  }

  private startPolling(): void {
    if (!this.foreground || !this.sessions.size || this.timer !== -1) return
    this.timer = setInterval(() => this.poll(), 700)
    this.poll()
  }
  private stopPolling(): void {
    if (this.timer !== -1) clearInterval(this.timer)
    this.timer = -1
  }
  onPageHide(): void {
    this.foreground = false
    clearTimeout(this.bannerTimer)
    this.banner = ''
    this.stopPolling()
    if (this.terminal.length > 24000) this.terminal=this.terminal.slice(-24000)
  }
  onPageShow(): void {
    this.foreground = true
    this.startPolling()
  }
  onBackPress(): boolean {
    if (this.lab) { this.lab = ''; return true }
    if (this.page !== '服务器') { this.changePage('服务器'); return true }
    return false
  }
  private isLoginPage(): boolean {
    return this.page === '连接' || (this.page === '服务器' && !this.hosts.length && !this.startupProblem)
  }
  private changePage(page: string): void {
    if (page === this.page) return
    this.formRevision++
    this.privateKey = ''
    this.pwd = ''
    this.info = ''
    this.page = page
  }
  private help(): void {
    let slug = 'mobile'
    if (this.lab==='training' || this.lab==='archive' || (!this.lab && this.page==='训练')) slug='tensorboard'
    else if (this.lab==='process') slug='processes'
    else if (this.lab==='git') slug='git-graph'
    else if (this.page==='终端' || this.page==='文件') slug='files'
    else if (this.page==='资源') slug='resources'
    else if (this.isLoginPage()) slug='ssh'
    this.ctx.startAbility({action:'ohos.want.action.viewData',
      uri:'https://superexpertdoctor.github.io/RemoteAnything.github.io/'+slug+'.html'})
      .catch(() => { this.event('没有可用的浏览器') })
  }
  aboutToDisappear(): void {
    clearTimeout(this.bannerTimer)
    this.lifetime++
    this.formRevision++
    this.connecting = false
    this.busy = false
    this.privateKey = ''
    this.pwd = ''
    this.stopPolling()
    this.sessions.forEach((s:Server) => { this.close(s) })
  }
  private readAsset(name: string): string {
    try {
      const bytes = this.ctx.resourceManager.getRawFileContentSync(name)
      return util.TextDecoder.create('utf-8').decodeToString(bytes)
    } catch {
      throw new Error('无法读取内置资源 ' + name + '，请检查安装包是否完整')
    }
  }
  private async event(message: string, shown: boolean = false): Promise<void> {
    this.notices = [new Date().toLocaleTimeString() + '    ' + message].concat(this.notices).slice(0,100)
    if (this.foreground) {
      if (this.inside && !shown && (this.page!=='更多'||this.lab)) {
        clearTimeout(this.bannerTimer)
        this.banner = message
        this.bannerTimer = setTimeout(()=>{ this.banner='' },4400)
      }
      return
    }
    if (!this.notificationsEnabled) return
    try {
      await notificationManager.publish({
        id: ++this.notificationID % 100000,
        content: {notificationContentType:notificationManager.ContentType.NOTIFICATION_CONTENT_BASIC_TEXT,
          normal:{title:'RemoteAnything',text:this.showDetails?message:'有新消息，请打开应用查看'}}
      })
    } catch { this.notificationsEnabled = false; this.storeAlerts() }
  }
  private storeAlerts(): void {
    if (!this.prefs) return
    try {
      this.prefs.putSync('inside',this.inside)
      this.prefs.putSync('alertDetails',this.showDetails)
      this.prefs.putSync('systemAlerts',this.notificationsEnabled)
      this.prefs.flush().catch(()=>{ this.info='无法保存提醒设置' })
    } catch { this.info='无法保存提醒设置' }
  }
  private async alerts(): Promise<void> {
    if (this.notificationsEnabled) { this.notificationsEnabled = false; this.storeAlerts(); return }
    try {
      await notificationManager.requestEnableNotification(this.ctx)
      this.notificationsEnabled = await notificationManager.isNotificationEnabled()
      this.storeAlerts()
    } catch { this.info = '请在系统设置中开启通知' }
  }
  private async close(s: Server): Promise<void> {
    if (this.sessions.get(s.address.id) !== s) return
    s.connected = false
    this.online = this.online.filter((id: string) => id !== s.address.id)
    this.sessions.delete(s.address.id)
    if (!this.sessions.size) this.stopPolling()
    if (s === this.selected) {
      this.lab = ''
      this.selected = undefined
      this.current = ''
      this.metrics = []
      this.metric = 0
      this.state = new Snapshot()
      this.network = NetworkState.Offline
      this.command = ''
      this.path = ''
      this.terminal = ''
      this.link = ''
      this.page = '服务器'
    }
    try { await call(s.sessionId,'close',[]) } catch {}
  }
  private select(s: Server): void {
    this.selected = s
    this.current = s.address.name
    this.state = s.snapshot
    this.network = s.networkState()
    this.terminal = s.terminal
    this.path = s.log.path
    this.metrics = s.trace.slice()
    this.chosenRuns = this.runs().slice(0,2)
    this.metric = 0
    this.collapsed = []
    this.branch = this.leaf = ''
    this.follow = true
    this.command = ''
    this.link = s.link
    this.boardNote = s.boardNote
    this.boardForward = s.boardForward
    this.boardChoices = []
    this.relatedPopup = this.prefs?.getSync('relatedPopup',false) === true
    this.info = ''
    this.persistentBoard = s.link ? s.boardTmux : false
    this.env = ''
    try {
      if (!s.link) this.persistentBoard = this.prefs?.getSync('tmux:'+s.address.id,false) === true
      const env = this.prefs?.getSync('env:'+s.address.id,'')
      if (typeof env === 'string') this.env = env
    } catch {
      this.info = '未能读取 TensorBoard 偏好，请核对启动方式和环境。'
    }
    this.remotePort = ''
    this.localPort = ''
    this.status = s.status
    this.page = '资源'
  }
  private form(h?: Host): void {
    if (h) {
      const s = this.sessions.get(h.id)
      if (s) { this.select(s); return }
    }
    this.name = h?.name ?? ''
    this.host = h?.host ?? ''
    this.port = h?.port ?? '22'
    this.user = h?.user ?? ''
    this.privateKey = ''
    this.pwd = ''
    this.authMode = 'password'
    this.changePage('连接')
  }
  private async login(): Promise<void> {
    const prefs = this.prefs
    if (this.busy || !prefs || this.startupProblem || !this.isLoginPage()) return
    const formRevision = this.formRevision
    if (!this.host.trim() || !this.user.trim() || !/^\d{1,5}$/.test(this.port) ||
      Number(this.port) < 1 || Number(this.port) > 65535 || (this.authMode !== 'password' ? !this.privateKey.trim() : !this.pwd)) {
      this.info = '请检查地址、端口和登录凭据'
      return
    }
    this.info = ''
    this.busy = true
    this.connecting = true
    const lifetime = this.lifetime
    // The endpoint is stable for saved profiles. Each login owns a distinct native handle.
    const sessionId = util.generateRandomUUID()
    const address = this.host.trim()
    const addressPort = String(Number(this.port))
    const endpoint = '[' + address + ']:' + addressPort
    const user = this.user.trim()
    const h: Host = {id:user+'@'+endpoint,name:this.name.trim() || address,host:address,port:addressPort,user:user}
    try {
      const old = this.sessions.get(h.id)
      if (old) { this.select(old); return }
      let pin = prefs.getSync('pin:'+endpoint,'')
      if (typeof pin !== 'string') throw new Error('SSH 主机指纹记录无效，请检查本机连接记录')
      if (!pin) {
        pin = await call(sessionId,'fingerprint',[address,addressPort])
        if (lifetime !== this.lifetime || formRevision !== this.formRevision) return
        const choice = await this.getUIContext().getPromptAction().showDialog({
          title:'核对 SSH 主机指纹', message:endpoint+'\n'+pin+'\n请向管理员核对，一致后再信任。',
          buttons:[{text:'取消',color:dim},{text:'信任',color:blue}]
        })
        if (choice.index !== 1 || lifetime !== this.lifetime || formRevision !== this.formRevision) return
        prefs.putSync('pin:'+endpoint,pin)
      }
      await call(sessionId,'login',[address,addressPort,pin,user,this.pwd,this.authMode !== 'password' ? this.privateKey.trim()+'\n' : ''])
      if (lifetime !== this.lifetime || formRevision !== this.formRevision || this.sessions.has(h.id)) {
        await call(sessionId,'close',[])
        return
      }
      const machine = new Server(h, sessionId)
      this.sessions.set(h.id,machine)
      this.online = Array.from(this.sessions.keys())
      this.hosts = [h].concat(this.hosts.filter((v: Host) => v.id !== h.id))
      this.select(machine)
      this.startPolling()
      this.event(h.name+' · SSH 已连接')
      try {
        prefs.putSync('servers',JSON.stringify(this.hosts))
        await prefs.flush()
      } catch {
        if (this.selected === machine && lifetime === this.lifetime) {
          this.info = 'SSH 已连接，但未能保存连接记录或主机指纹。'
          this.event(h.name+' · 未能保存连接记录或主机指纹')
        }
      }
    } catch (err) {
      if (lifetime === this.lifetime && formRevision === this.formRevision) this.info = (err as Error).message
    } finally {
      if (lifetime === this.lifetime) { this.pwd = ''; this.privateKey = ''; this.connecting = false; this.busy = false }
    }
  }

  private poll(): void {
    if (!this.foreground) return
    // Mark slow samples even when the previous SSH request has not returned.
    if (this.selected) {
      const network = this.selected.networkState()
      if (this.network !== network) this.network = network
    }
    this.sessions.forEach((s: Server) => {
      if (!s.busy && s.connected) this.sample(s)
    })
  }
  private async sample(s: Server): Promise<void> {
    s.busy = true
    let measuring = false
    try {
      if (Date.now() > s.next) {
        s.next = Date.now()+5000
        measuring = true
        await s.measure(this.probe,!(s===this.selected && this.lab==='process'))
        measuring = false
        if (!s.connected) return
        if (s === this.selected) {
          this.state = s.snapshot
          this.network = s.networkState()
        }
        s.notices.splice(0).forEach((note: string) => this.event(s.address.name+' · '+note))
        if (s.link && !s.boardBusy && await call(s.sessionId,'serving',[]) === 'no' && !s.boardBusy && s.link) {
          if (!s.connected) return
          await call(s.sessionId,'stop',[])
          if (!s.connected) return
          s.link = ''
          s.boardNote = '失败 · TensorBoard 服务已退出，请检查后重新启动'
          if (s === this.selected) { this.link = ''; this.boardNote=s.boardNote }
          this.event(s.address.name + ' · '+s.boardNote)
        }
      }
      if (!s.connected) return
      if (s.log.path && Date.now() >= s.nextLog && !(this.selected===s && this.lab==='training')) {
        await s.train(this.events)
        if (s === this.selected) {
          const previous = this.metrics[this.metric]
          this.metrics = s.trace.slice()
          const nextRuns = this.runs()
          this.chosenRuns = this.chosenRuns.filter((r:string)=>nextRuns.includes(r))
          if (!this.chosenRuns.length) this.chosenRuns=nextRuns.slice(0,2)
          this.metric = Math.max(0,this.metrics.findIndex((t: Trace) => t.name === previous?.name && t.run === previous?.run))
          if (this.branch && !this.selectedMetrics().some((t: Trace) => t.name.startsWith(this.branch + '/'))) {
            this.branch = ''
          }
          if (this.leaf && !this.selectedMetrics().some((t: Trace) => t.name === this.leaf)) this.leaf = ''
          const active = this.sections()
          this.collapsed = this.collapsed.filter((section: string) => active.includes(section))
          this.status = s.status
        }
      }
      if (s === this.selected && this.page === '终端') await this.send('')
      if (s === this.selected) this.draw()
    } catch (err) {
      if (!s.connected) return
      const reason = (err as Error).message
      const disconnected = reason.includes('SSH 通道') || reason.includes('超时')
      if (measuring) {
        s.sampleFailed = true
        if (s === this.selected) this.network = s.networkState()
      }
      if (s === this.selected && (!measuring || disconnected)) this.info = reason
      if (disconnected) {
        this.event(s.address.name+' · SSH 连接异常')
        await this.close(s)
      }
    } finally { s.busy = false }
  }
  private async send(data: string): Promise<void> {
    const s = this.selected
    if (!s) return
    try {
      const chunk = await call(s.sessionId,'shell',[data])
      if (chunk && s.connected) {
        s.terminal = (s.terminal+chunk.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,'')).slice(-65536)
        if (this.selected === s) this.terminal = s.terminal
      }
    } catch (err) { this.info = (err as Error).message }
  }
  private async board(chosen?: BoardCandidate): Promise<void> {
    const s = this.selected
    if (!s || !s.connected || s.boardBusy) return
    const path = this.path.trim()
    let remote = this.remotePort.trim() || '0'
    const local = this.localPort.trim() || '0'
    const env = this.env.trim()
    const persistent = this.persistentBoard
    if (!s.link && (!path || path.length>4096 || env.length>512 || env.startsWith('-') ||
        !/^[0-9]{1,5}$/.test(remote) || !/^[0-9]{1,5}$/.test(local) || Number(remote)>65535 || Number(local)>65535)) {
      this.info = '请检查日志目录、环境和端口'
      return
    }
    this.busy = true
    s.boardBusy = true
    this.boardChoices = []
    this.boardNote = s.boardNote = s.link ? '正在停止…' : '正在启动并验证服务…'
    let started = false
    try {
      if (s.link) {
        try { await call(s.sessionId,'stop',['finish']) }
        finally { s.link = '' }
        s.boardNote = s.boardForward ? '成功 · 仅停止转发，保留远端服务' : '成功 · 已停止服务和转发'
        s.boardForward = false
      } else {
        const prefs = this.prefs
        if (!prefs) throw new Error('无法读取本机连接记录')
        let owner = prefs.getSync('tensorboard-owner','') as string
        if (!owner) {
          owner=util.generateRandomUUID()
          prefs.putSync('tensorboard-owner',owner)
        }
        prefs.putSync('tmux:'+s.address.id,persistent)
        prefs.putSync('env:'+s.address.id,env)
        await prefs.flush()
        if (!s.connected) return
        const script = this.readAsset('worker.py')+'\n'+this.readAsset('mobile_board.py')
        let pick: BoardCandidate | undefined = chosen
        if (!pick) {
          const scan: string[] = ['import sys;ra_source=sys.argv.pop(1);exec(ra_source)',script,path,'0',
            persistent?'scan-tmux':'scan',owner,'','']
          const raw = await call(s.sessionId,'exec',['exec python3 -I -u -B -c '+scan.map((arg:string)=>quoted(arg)).join(' '),''])
          if (this.selected !== s || !s.connected || this.path.trim() !== path) return
          const marker = raw.indexOf('RA_FOUND ')
          if (marker<0) throw new Error('检测失败，请检查日志目录与 Python 3')
          const choices = JSON.parse(raw.slice(marker+9).split('\n')[0]) as BoardCandidate[]
          if (choices.length>0 && (this.relatedPopup || choices.length !== 1 || choices[0].port <= 0 ||
              (Number(remote)>0 && Number(remote)!==choices[0].port))) {
            this.boardChoices = choices
            s.boardNote = '请选择同目录服务。未确认监听的服务请稍后重新检测。'
            if (this.relatedPopup) {
              await this.getUIContext().getPromptAction().showDialog({
                title:'关联进程', message:choices.slice(0,8).map((v: BoardCandidate)=>
                  'PID '+v.pid+'    ·    '+(v.port>0?'端口 '+v.port:'未确认监听')).join('\n')+'\n仅建立转发，远端服务会保留。',
                buttons:[{text:'返回选择服务',color:blue}]
              })
            }
            return
          }
          if (choices.length===1) pick=choices[0]
        }
        if (pick) remote=String(pick.port)
        const mode = pick ? 'reuse:'+pick.pid+':'+pick.identity : (persistent?'tmux':'direct')
        const args: string[] = ['import sys;ra_source=sys.argv.pop(1);exec(ra_source)',script,path,
          remote,mode,owner,pick?'':env,'']
        const command = 'exec python3 -I -u -B -c '+args.map((arg:string)=>quoted(arg)).join(' ')
        const port = await call(s.sessionId,'start',[command,remote,local,'v2'])
        started = true
        for (let i=0;i<360 && s.connected;i++) {
          const state = await call(s.sessionId,'boardState',[])
          if (state.startsWith('ready ')) {
            s.boardPort=state.slice(6)
            s.boardTmux=persistent && !pick
            s.boardForward=!!pick
            s.link='http://127.0.0.1:'+port+'/'
            s.boardNote='成功 · '+(pick?'仅转发':(persistent?'tmux 常驻':'SSH 直连'))+' · '+s.boardPort+' → '+port
            break
          }
          if (state.startsWith('error ')) throw new Error(state.slice(6))
          if (state!=='starting') throw new Error('请检查 Conda、Python 与 TensorBoard 安装')
          await new Promise<void>((resolve: () => void) => { setTimeout(resolve,250) })
        }
        if (!s.link) throw new Error('启动超时，请检查服务状态')
      }
    } catch (err) {
      if (started && s.connected) {
        try { await call(s.sessionId,'stop',[]) } catch {}
      }
      s.boardNote='失败 · '+(err as Error).message.slice(0,160)
      if (s.connected) this.event(s.address.name+' · TensorBoard · '+s.boardNote)
    } finally {
      if (s === this.selected) { this.link=s.link; this.boardNote=s.boardNote; this.boardForward=s.boardForward }
      s.boardBusy=false
      this.busy=false
    }
  }
  private async transfer(op: string): Promise<void> {
    if (this.busy) return
    const revision = this.formRevision
    const s = this.selected
    const path = this.remoteFile.trim()
    if (op !== 'key' && (!s || !path)) { this.info = '填写服务器上的完整文件名'; return }
    this.busy = true
    try {
      const p = new picker.DocumentViewPicker(this.ctx)
      const uris = op === 'download' ? await p.save({newFileNames:[path.split('/').pop() || 'file']}) :
        await p.select({maxSelectNumber:1})
      if (!uris.length || (op === 'key' && (revision !== this.formRevision || this.authMode !== 'file'))) return
      const file = fs.openSync(uris[0],op === 'download' ? fs.OpenMode.WRITE_ONLY | fs.OpenMode.TRUNC : fs.OpenMode.READ_ONLY)
      try {
        if (op === 'key') {
          const size = fs.statSync(file.fd).size
          if (size <= 0 || size > 262144) throw new Error('私钥大小无效')
          const bytes = new ArrayBuffer(size)
          if (fs.readSync(file.fd,bytes) !== size) throw new Error('文件读取不完整')
          this.privateKey = util.TextDecoder.create('utf-8').decodeToString(new Uint8Array(bytes))
          this.info = ''
        } else if (s) {
          await call(s.sessionId,op,[path,String(file.fd)])
          this.event(s.address.name+' · 文件传输完成')
          this.info = '文件传输完成'
        }
      } finally { fs.closeSync(file.fd) }
    } catch (err) { this.info = (err as Error).message }
    finally { this.busy = false }
  }
  private chartsChanged(): void {
    this.revision++
  }
  private draw(): void {
    if (this.page !== '资源' && !(this.page === '训练' && this.small && !this.external)) return
    const c = this.drawing
    const points = this.page === '训练' ? this.metrics[this.metric]?.graph() : this.state.cpuSeries
    drawSeries(c, [points || []])
  }

  private runs(): string[] {
    return Array.from(new Set<string>(this.metrics.map((t:Trace)=>t.run)))
  }
  private selectedMetrics(): Trace[] {
    return this.metrics.filter((t:Trace)=>this.chosenRuns.includes(t.run))
  }
  private linesFor(tag: string): number[][] {
    return this.chosenRuns.map((run:string)=>{
      const trace = this.metrics.find((t:Trace)=>t.name===tag && t.run===run)
      return trace ? trace.graph() : []
    })
  }
  private focusRun(run:string): void {
    this.chosenRuns = [run]
    this.metric=Math.max(0,this.metrics.findIndex((t:Trace)=>t.run===run))
    this.chooseBranch('')
  }
  private toggleRun(run:string, on:boolean): void {
    if (on===this.chosenRuns.includes(run)) return
    if (on && this.chosenRuns.length<5) this.chosenRuns=this.chosenRuns.concat([run])
    else if (!on && this.chosenRuns.length>1) this.chosenRuns=this.chosenRuns.filter((r:string)=>r!==run)
    if (!this.chosenRuns.includes(this.metrics[this.metric]?.run || '')) {
      this.metric = Math.max(0,this.metrics.findIndex((t: Trace) => this.chosenRuns.includes(t.run)))
    }
    if (this.branch || this.leaf) {
      if (!this.selectedMetrics().some((t:Trace)=>this.leaf ? t.name===this.leaf : t.name.startsWith(this.branch+'/'))) this.chooseBranch('')
    }
  }
  private children(folders: boolean): string[] {
    const prefix = this.branch ? this.branch + '/' : ''
    const values: Set<string> = new Set<string>()
    this.selectedMetrics().forEach((t: Trace) => {
      if (!t.name.startsWith(prefix)) return
      const name = t.name.substring(prefix.length)
      const slash = name.indexOf('/')
      if (folders && slash > 0) values.add(name.substring(0, slash))
      if (!folders && slash < 0 && name) values.add(name)
    })
    return Array.from(values).sort()
  }
  private chooseBranch(path: string, tag: string = ''): void {
    this.branch = path
    this.leaf = tag
    this.collapsed = []
  }
  private sections(): string[] {
    if (this.branch || this.leaf) return [this.branch]
    return Array.from(new Set<string>(this.selectedMetrics().map((t: Trace) => metricSection(t.name))))
  }
  private tagsFor(section: string): string[] {
    if (this.leaf) return [this.leaf]
    const tags = this.selectedMetrics().filter((t: Trace) =>
      this.branch ? t.name.startsWith(this.branch + '/') : metricSection(t.name) === section
    ).map((t: Trace) => t.name)
    return Array.from(new Set<string>(tags))
  }
  private traceFor(tag: string): Trace {
    const run = this.metrics[this.metric]?.run
    const matches = this.selectedMetrics().filter((t: Trace) => t.name === tag)
    return matches.find((t: Trace) => t.run === run) || matches[0] || new Trace('', tag)
  }
  private toggleSection(section: string): void {
    if (this.collapsed.includes(section)) {
      this.collapsed = this.collapsed.filter((name: string) => name !== section)
    } else {
      this.collapsed = this.collapsed.concat([section])
    }
  }

  private chooseAuth(mode: string): void {
    if (this.busy || this.authMode === mode) return
    this.privateKey = ''
    this.pwd = ''
    this.info = ''
    this.authMode = mode
  }

  @Builder
  private method(label: string, mode: string) {
    Button(label, {type:ButtonType.Normal})
      .height(38).layoutWeight(mode==='password' ? 0.8 : 1.1)
      .fontSize(13).fontWeight(this.authMode===mode ? 600 : 400)
      .padding({left:1,right:1}).borderRadius(9)
      .backgroundColor(this.authMode===mode ? blue : '#EDF2FC')
      .fontColor(this.authMode===mode ? Color.White : navy)
      .accessibilityText(label + (this.authMode===mode ? '，已选择' : ''))
      .onClick(() => this.chooseAuth(mode))
  }

  @Builder
  private loginForm() {
    Column({space:11}) {
      Text('连接服务器').width('100%').fontSize(21).fontWeight(700).fontColor(navy)
      Text('SSH 地址').width('100%').fontColor(dim).fontSize(13)
      Row({space:8}) {
        TextInput({placeholder:'IP 或主机名',text:this.host}).layoutWeight(1).borderRadius(11)
          .onChange((v: string) => this.host=v)
        TextInput({placeholder:'端口',text:this.port}).type(InputType.Number).width(78).borderRadius(11)
          .accessibilityText('SSH 端口').maxLength(5).onChange((v: string) => this.port=v)
      }.width('100%')
      TextInput({placeholder:'用户名',text:this.user}).borderRadius(11).onChange((v: string) => this.user=v)
      TextInput({placeholder:'服务器名称（选填）',text:this.name}).borderRadius(11)
        .onChange((v: string) => this.name=v)
      Text('登录方式').width('100%').fontColor(dim).fontSize(13).margin({top:4})
      Row({space:4}) {
        this.method('密码','password')
        this.method('密钥文件','file')
        this.method('粘贴密钥','paste')
      }.width('100%').padding(3).borderRadius(12).backgroundColor('#EDF2FC')
      if (this.authMode==='file') {
        Button(this.privateKey ? '已载入密钥 · 重新选择' : '选择密钥文件')
          .width('100%').height(44).borderRadius(11).fontColor(blue).fontSize(14)
          .backgroundColor('#EDF2FC').onClick(() => this.transfer('key'))
      } else if (this.authMode==='paste') {
        TextArea({placeholder:'粘贴 PEM 或 OpenSSH 私钥',text:this.privateKey})
          .height(92).fontSize(14).borderRadius(11).maxLength(262144)
          .onChange((v: string) => this.privateKey=v)
      }
      TextInput({placeholder:this.authMode==='password' ? 'SSH 登录密码' : '私钥口令（选填）',text:this.pwd})
        .type(InputType.Password).enableAutoFill(false).borderRadius(11).onChange((v: string) => this.pwd=v)
      if (this.info) {
        Text(this.info).fontColor('#AE3551').fontSize(13).width('100%').wordBreak(WordBreak.BREAK_ALL)
      }
      Button(this.connecting ? '正在连接…' : '连接服务器').width('100%').height(46)
        .borderRadius(12).fontWeight(600).backgroundColor(blue).onClick(() => this.login())
    }.panel().enabled(!this.busy)
  }

  @Builder
  private home() {
    Button('本机实验库  ·  离线分析').width('100%').height(44).fontColor(blue).backgroundColor('#E7EDFF')
      .onClick(() => { this.privateKey=''; this.pwd=''; this.lab='archive' })
    if (this.startupProblem) {
      Column({space:10}) {
        Text(this.startupProblem).fontSize(14).fontColor('#AE3551')
        Button('重新读取').backgroundColor(blue).onClick(() => this.loadLocalState())
      }.panel()
    } else if (this.hosts.length===0) {
      this.loginForm()
    } else {
      Row({space:12}) {
        Text('我的服务器').fontSize(20).fontWeight(700).fontColor(navy).layoutWeight(1)
        Text(this.online.length+' / '+this.hosts.length+' 在线').fontColor(blue).fontSize(14)
      }.width('100%').padding({top:6,bottom:2})
      ForEach(this.hosts,(h: Host) => {
        Column({space:7}) {
          Row({space:10}) {
            Text(h.name).fontColor(navy).fontWeight(700).layoutWeight(1)
              .maxLines(1).textOverflow({overflow:TextOverflow.Ellipsis})
            Text(this.online.includes(h.id) ? '● 在线' : '连接')
              .fontColor(this.online.includes(h.id) ? green : blue).fontSize(14)
          }.width('100%')
          Text(h.id).width('100%').fontSize(13).fontColor(dim).wordBreak(WordBreak.BREAK_ALL)
        }.panel().onClick(() => this.form(h))
      }, (h: Host) => h.id+'|'+h.name+'|'+this.online.includes(h.id))
      Button('＋  添加 SSH 连接').width('100%').height(46).borderRadius(12)
        .backgroundColor(blue).onClick(() => this.form())
    }
  }

  private stateColor(): string {
    if (this.network === NetworkState.Healthy) return '#00725F'
    if (this.network === NetworkState.Offline) return '#B0334E'
    return this.network === NetworkState.Waiting ? dim : '#925500'
  }
  private stateTint(): string {
    if (this.network === NetworkState.Healthy) return '#E0F6EE'
    if (this.network === NetworkState.Offline) return '#FFEAF0'
    return this.network === NetworkState.Waiting ? '#F3F6FC' : '#FFF1D7'
  }
  @Builder
  private rateTile(label: string, rate: string, upload: boolean) {
    Column({space:6}) {
      Text(label).fontColor(upload ? blue : '#007A68').fontSize(13).fontWeight(600)
      Text(this.network === NetworkState.Healthy ? rate : '—')
        .fontColor(navy).fontWeight(700).minFontSize(11).maxFontSize(17).maxLines(1)
    }.layoutWeight(1).padding(11).borderRadius(12).alignItems(HorizontalAlign.Start)
      .backgroundColor(upload ? '#F3F6FC' : '#EEF9F6')
  }
  @Builder
  private networkCard() {
    Column({space:10}) {
      Row({space:8}) {
        Text('网络速率').fontSize(17).fontWeight(700).fontColor(navy).layoutWeight(1)
        Row({space:5}) {
          Row().width(7).height(7).borderRadius(4).backgroundColor(this.stateColor())
          Text(this.network).fontSize(12).fontColor(this.stateColor()).fontWeight(600)
        }.padding({left:10,right:10,top:5,bottom:5}).borderRadius(18).backgroundColor(this.stateTint())
      }.width('100%')
      Row({space:8}) {
        this.rateTile('↓ 接收',this.state.receive,false)
        this.rateTile('↑ 上传',this.state.upload,true)
      }.width('100%')
      if (this.network === NetworkState.Failed) {
        Text('资源采集失败，请检查远端 Python 3 和目录权限。').fontSize(12).fontColor(this.stateColor())
      }
      if (this.state.time) {
        Text(this.state.time + ' 采样   ·   耗时 ' + this.state.latency + ' ms').fontSize(12).fontColor(dim)
      }
    }.panel().alignItems(HorizontalAlign.Start)
  }
  @Builder
  private resourcesView() {
    Column({space:8}) {
      Text('CPU   '+this.state.cpu).fontColor(blue).fontWeight(700).fontSize(22)
      Canvas(this.drawing).width('100%').height(this.small ? 56 : 124).onReady(() => this.draw())
      if (this.state.time) { Text(this.state.time + ' 更新').fontSize(12).fontColor(dim) }
      if (!this.small) {
        Text('内存  '+this.state.memory).fontColor(navy)
        ForEach(this.state.disks,(s: string) => { Text(s).fontColor(dim).fontSize(14) })
      }
    }.panel()
    if (!this.small) {
      this.networkCard()
      ForEach(this.state.cards,(g: GPU) => {
        Column({space:6}) {
          Text(g.label).fontWeight(700).fontColor(navy)
          Text((g.free ? '空闲   ' : '')+g.load+'%     '+g.used+' / '+g.total+' MiB').fontColor(green)
          Progress({value:Math.max(g.used,0),total:Math.max(g.total,1)}).color(green)
        }.panel()
      })
      Button('断开 SSH').onClick(() => { if(this.selected) this.close(this.selected) })
    }
  }
  @Builder
  private trainingView() {
    if (!this.small) {
      TextInput({text:this.path,placeholder:'远程日志目录'}).onChange((v: string) => { this.path=v; this.boardChoices=[] })
      Row({space:8}) {
        Button('综合看板').fontSize(14).layoutWeight(1).backgroundColor(blue).onClick(() => this.lab='training')
        Button('标量').fontSize(14).layoutWeight(0.75).backgroundColor(this.external ? dim : blue).onClick(() => {
          this.external=false
          if (this.path.trim() && this.selected && this.selected.log.path !== this.path.trim()) {
            this.selected.changePath(this.path.trim())
            this.metrics=[]
            this.chosenRuns=[]
            this.metric=0
            this.collapsed=[]
            this.branch = this.leaf = ''
            this.status='同步中'
          }
        })
        Button('TensorBoard').fontSize(14).layoutWeight(1.2).backgroundColor(this.external ? blue : dim).onClick(() => this.external=true)
      }
    }
    if (this.external) {
      Column({space:10}) {
        Text('原版 TensorBoard').fontColor(navy).fontSize(18).fontWeight(700)
        if (this.link) {
          Text(this.link).fontColor(blue).copyOption(CopyOptions.LocalDevice)
          Button('在浏览器中打开').onClick(() => {
            this.ctx.startAbility({action:'ohos.want.action.viewData',uri:this.link}).catch(() => { this.info='请复制链接到浏览器' })
          })
        } else {
          Column({space:8}) {
            Row({space:8}) {
              Button('SSH 直连').layoutWeight(1).backgroundColor(this.persistentBoard?dim:blue)
                .onClick(()=>this.persistentBoard=false)
              Button('tmux 常驻').layoutWeight(1).backgroundColor(this.persistentBoard?blue:dim)
                .onClick(()=>this.persistentBoard=true)
            }.width('100%')
            Text(this.persistentBoard?'断线后保留服务，同一设备可重新接管。':'服务随 SSH 连接结束，无需安装 tmux。')
              .width('100%').fontColor(dim).fontSize(13)
            Row({space:10}) {
              Text('启动时弹出关联进程窗口').fontSize(14).fontColor(navy).layoutWeight(1)
              Toggle({type:ToggleType.Switch,isOn:this.relatedPopup}).onChange((on:boolean)=>{
                this.relatedPopup=on
                this.prefs?.putSync('relatedPopup',on)
                this.prefs?.flush()
              })
            }.width('100%')
            TextInput({text:this.env,placeholder:'Conda 环境（可选）'}).onChange((v: string) => this.env=v)
            Row({space:8}) {
              TextInput({text:this.remotePort,placeholder:'远端端口 · 自动'}).type(InputType.Number)
                .maxLength(5).layoutWeight(1).onChange((v:string)=>this.remotePort=v)
              TextInput({text:this.localPort,placeholder:'本地端口 · 自动'}).type(InputType.Number)
                .maxLength(5).layoutWeight(1).onChange((v:string)=>this.localPort=v)
            }.width('100%')
          }.enabled(!this.busy)
        }
        if (this.boardNote) {
          Text(this.boardNote).fontSize(14).fontColor(this.boardNote.startsWith('失败')?'#AD243C':green)
        }
        if (!this.link) {
          ForEach(this.boardChoices,(entry: BoardCandidate)=>{
            Button('PID '+entry.pid+'  ·  '+(entry.port>0?'端口 '+entry.port+'    复用':'未确认监听'))
              .enabled(!this.busy && entry.port>0).onClick(()=>this.board(entry))
          },(entry:BoardCandidate)=>String(entry.pid))
        }
        Button(this.link ? (this.boardForward?'停止转发':'停止服务与转发') : (this.boardChoices.length?'重新检测':'启动并转发')).enabled(!this.busy).onClick(() => this.board())
        Text('仅限本机访问 · 浏览网页时请保持 SSH 在线').fontColor(dim).fontSize(12)
      }.panel()
    } else {
      if (this.small) {
        Column({space:6}) {
          if (this.metrics.length > this.metric) {
            Text(this.metrics[this.metric].name).fontColor(navy).fontWeight(700)
            Text(this.metrics[this.metric].latest()).fontColor(blue).fontSize(18)
            Canvas(this.drawing).width('100%').height(58).onReady(() => this.draw())
          }
          Text(this.status).fontColor(dim).fontSize(12)
        }.panel()
      } else {
        Text(this.status || '输入目录后轻触内置看板开始同步').fontColor(dim).fontSize(12)
        if (this.metrics.length) {
          Text('点名称看全部指标，勾选可叠加最多 5 次运行。').fontColor(dim).fontSize(12)
          Scroll() {
            Row({space:8}) {
              ForEach(this.runs(),(run:string)=>{
                Row() {
                  Checkbox().select(this.chosenRuns.includes(run))
                    .enabled(this.chosenRuns.includes(run)?this.chosenRuns.length>1:this.chosenRuns.length<5)
                    .accessibilityText('叠加 '+run).onChange((on:boolean)=>this.toggleRun(run,on))
                  Button(run==='.'?'根目录':run).fontSize(13).constraintSize({maxWidth:220})
                    .fontColor(this.chosenRuns.includes(run)?chartColors[this.chosenRuns.indexOf(run)]:dim)
                    .backgroundColor('#EEF3FF').accessibilityText('查看 '+run+' 的全部指标').onClick(()=>this.focusRun(run))
                }
              },(run:string)=>run)
            }
          }.scrollable(ScrollDirection.Horizontal).width('100%')
        }
        if (this.branch) {
          Row({space:10}) {
            Button('上一级').fontSize(14).backgroundColor('#E8EEFF').fontColor(blue)
              .onClick(() => this.chooseBranch(this.branch.substring(0,Math.max(0,this.branch.lastIndexOf('/')))))
            Text(this.branch).fontWeight(600).fontSize(14).fontColor(navy).layoutWeight(1)
              .maxLines(1).textOverflow({overflow:TextOverflow.Ellipsis})
          }.width('100%')
        }
        if (this.metrics.length > 1 || this.branch) {
          Scroll() {
            Row({space:8}) {
              Button(this.branch ? '全部子项' : '全部指标').fontSize(14)
                .backgroundColor(this.leaf ? '#E8EEFF' : blue).fontColor(this.leaf ? blue : Color.White)
                .onClick(() => this.chooseBranch(this.branch))
              ForEach(this.children(true), (folder: string) => {
                Button(folder + '  ›').fontSize(14).fontColor(blue).backgroundColor('#E8EEFF')
                  .onClick(() => this.chooseBranch((this.branch ? this.branch + '/' : '') + folder))
              }, (folder: string) => 'path/' + this.branch + '/' + folder)
              ForEach(this.children(false), (name: string) => {
                Button(name).fontSize(14).backgroundColor('#E8EEFF').fontColor(blue)
                  .onClick(() => this.chooseBranch(this.branch,(this.branch ? this.branch + '/' : '') + name))
              }, (name: string) => 'leaf/' + this.branch + '/' + name)
            }
          }.scrollable(ScrollDirection.Horizontal).width('100%')
        }
        ForEach(this.sections(), (section: string) => {
          Row({space:10}) {
            Text(section || '未分组').fontColor(navy).fontWeight(700).fontSize(18).layoutWeight(1)
            Text(this.tagsFor(section).length+' 个指标').fontColor(dim).fontSize(13)
            Text(this.collapsed.includes(section) ? '＋' : '－').fontColor(blue).fontSize(18)
          }.width('100%').height(44).onClick(() => this.toggleSection(section))
          if (!this.collapsed.includes(section)) {
            ForEach(this.tagsFor(section), (tag: string) => {
              Column({space:8}) {
                Row({space:8}) {
                  Text((section ? tag.substring(section.length+1) : tag) || tag)
                    .fontColor(navy).fontWeight(700).layoutWeight(1)
                  Text(this.traceFor(tag).latest()).fontColor(blue).fontSize(13)
                }.width('100%')
                Scroll() {
                  Row({space:6}) {
                    ForEach(this.selectedMetrics().filter((t: Trace) => t.name === tag),(t: Trace) => {
                      Text('● '+(t.run==='.'?'根目录':t.run)+'  '+t.latest()).fontSize(13)
                        .fontColor(chartColors[this.chosenRuns.indexOf(t.run)])
                    }, (t: Trace) => t.run+'|'+t.latest()+'|'+this.chosenRuns.indexOf(t.run))
                  }
                }.scrollable(ScrollDirection.Horizontal).width('100%')
                MetricPlot({revision:this.revision, read:(): number[][] => this.linesFor(tag)})
              }.panel()
            }, (tag: string) => tag)
          }
        }, (section: string) => 'group/'+section)
      }
    }
  }

  @Builder
  private terminalKey(name: string, data: string) {
    Button(name).height(40).fontSize(14).fontColor(Color.White)
      .backgroundColor('#243856').borderRadius(9).onClick(() => this.send(data))
  }
  private submitCommand(): void {
    this.send(this.command+'\r')
    this.command=''
    this.follow=true
  }
  @Builder
  private terminalView() {
    Column() {
      if (!this.small) {
        Row() {
          Text('SSH  /  PTY').fontSize(14).fontColor(Color.White).fontWeight(700).layoutWeight(1)
          Button('清屏').backgroundColor('#172641').fontColor('#68E2C6').fontSize(14)
            .onClick(() => {
              if (this.selected) this.selected.terminal=''
              this.terminal=''
              this.follow=true
            })
        }.width('100%').backgroundColor('#172641').padding({left:14,right:6})
      }
      if (this.info) { Text(this.info).fontColor('#FFB790').fontSize(13) }
      Scroll(this.transcript) {
        Text(this.terminal).width('100%').fontColor('#D0E7F4')
          .fontFamily('monospace').fontSize(13).lineHeight(19).padding(14).copyOption(CopyOptions.LocalDevice)
          .onAreaChange(() => {
            if (this.follow) this.transcript.scrollEdge(Edge.Bottom)
          })
      }.layoutWeight(1).width('100%').align(Alignment.TopStart)
        .onDidScroll(() => { this.follow=this.transcript.isAtEnd() })
      Column({space:8}) {
        Scroll() {
          Row({space:6}) {
            this.terminalKey('Esc','\x1b')
            this.terminalKey('Tab','\t')
            this.terminalKey('Ctrl+C','\x03')
            this.terminalKey('↑','\x1b[A')
            this.terminalKey('↓','\x1b[B')
            this.terminalKey('GPU','nvidia-smi\r')
          }
        }.scrollable(ScrollDirection.Horizontal).width('100%')
        Row({space:8}) {
          TextInput({text:this.command,placeholder:'输入命令'}).layoutWeight(1).onChange((v: string) => this.command=v)
            .backgroundColor('#0E192D').fontColor(Color.White).placeholderColor('#9FB3CF').borderRadius(12)
            .enterKeyType(EnterKeyType.Send).onSubmit(() => this.submitCommand())
          Button('发送 ↵').backgroundColor(blue).borderRadius(12).onClick(() => this.submitCommand())
        }.width('100%')
      }.padding(10).width('100%').backgroundColor('#172641')
    }.width('100%').layoutWeight(1).backgroundColor('#0E192D')
  }

  build() {
    Column() {
      Row({space:8}) {
        if (this.lab) {
          Button('‹').fontSize(24).width(40).height(40).accessibilityText('返回')
            .backgroundColor('#EBF0FF').fontColor(blue).onClick(() => this.lab='')
          Text(this.lab==='training'?'实验中心':this.lab==='archive'?'本机实验库':this.lab==='git'?'Git Graph':'进程管理')
            .fontSize(18).fontWeight(700).fontColor(navy).layoutWeight(1)
        } else {
          Image($r('app.media.icon')).width(30).height(30)
          Text(this.current || 'RemoteAnything').fontSize(18).fontWeight(700).fontColor(navy).layoutWeight(1)
            .maxLines(1).textOverflow({overflow:TextOverflow.Ellipsis})
        }
        Button('?').width(40).height(40).accessibilityText('本页帮助')
          .backgroundColor('#EBF0FF').fontColor(blue).onClick(() => this.help())
        if (!this.lab && this.small && this.selected && (this.page==='训练' || this.page==='资源')) {
          Button(this.page==='训练'?'CPU':'训练').onClick(() => this.page=this.page==='训练'?'资源':'训练')
        }
      }.padding(10).backgroundColor(Color.White).width('100%')
      if (this.banner) {
        Text(this.banner).fontSize(14).fontColor(Color.White).maxLines(2).textOverflow({overflow:TextOverflow.Ellipsis})
          .padding(10).width('100%').backgroundColor(navy).onClick(()=>{ this.banner='' })
      }
      if (this.lab==='archive') {
        Lab({server:this.localLibrary,kind:'archive',foreground:this.foreground,inside:this.inside,
          notify:(text:string,shown?:boolean) => { this.event(text,shown) }})
      } else if (this.lab && this.selected) {
        Lab({server:this.selected,kind:this.lab,foreground:this.foreground,inside:this.inside,
          path:this.lab==='training'?this.path.trim():this.lab==='git'?this.selected.repository:'',
          notify:(text:string,shown?:boolean) => { this.event(text,shown) },
          terminal:(text:string) => { this.command=text; this.lab=''; this.page='终端' }})
      } else if (this.page==='终端') {
        this.terminalView()
      } else {
        Scroll() {
          Column({space:12}) {
            if (this.info && !this.isLoginPage()) { Text(this.info).fontColor('#AE3551').fontSize(13) }
            if (this.page==='服务器') { this.home() }
            else if (this.page==='连接') { this.loginForm() }
            else if (this.page==='更多') {
              if (this.selected) {
                Column({space:10}) {
                  Text('工作区工具').width('100%').fontSize(18).fontWeight(700).fontColor(navy)
                  Button('进程管理').width('100%').backgroundColor(blue).onClick(() => this.lab='process')
                  Button('Git Graph').width('100%').backgroundColor('#EBF0FF').fontColor(blue).onClick(() => this.lab='git')
                  Button('训练综合看板').width('100%').backgroundColor('#EBF0FF').fontColor(blue).onClick(() => this.lab='training')
                }.panel()
              }
              Text('通知中心').fontSize(17).fontColor(navy).fontWeight(700)
              Button(this.inside?'关闭前台应用内提醒':'开启前台应用内提醒')
                .onClick(() => { this.inside=!this.inside; this.storeAlerts() })
              Button(this.notificationsEnabled?'关闭后台系统通知':'开启后台系统通知').onClick(() => this.alerts())
              Button(this.showDetails?'隐藏系统通知详情':'显示系统通知详情')
                .onClick(() => { this.showDetails=!this.showDetails; this.storeAlerts() })
              ForEach(this.notices,(n: string) => { Text(n).fontColor(navy).panel() })
            } else if (this.page==='资源') { this.resourcesView() }
            else if (this.page==='训练') { this.trainingView() }
            else if (this.page==='文件') {
              Text('SFTP 文件传输').fontSize(20).fontWeight(700).fontColor(navy)
              TextInput({placeholder:'远程完整文件名',text:this.remoteFile}).onChange((v: string) => this.remoteFile=v)
              Button('手机 → 远端').enabled(!this.busy).onClick(() => this.transfer('upload'))
              Button('远端 → 手机').enabled(!this.busy).onClick(() => this.transfer('download'))
              Text('上传时不会覆盖已有文件。').fontColor(dim)
            }
          }.padding(this.small ? 8 : 12).width('100%').constraintSize({maxWidth: this.isLoginPage() ? 580 : '100%'})
        }.layoutWeight(1).width('100%').align(Alignment.Top)
      }
      if (!this.lab && (!this.small || !this.current || (this.page!=='资源' && this.page!=='训练'))) {
        Row() {
          ForEach(this.current ? this.tabs : ['服务器','更多'],(tab: string) => {
            Text(tab).fontSize(13).height(52).layoutWeight(1).textAlign(TextAlign.Center)
              .fontColor(this.page===tab || (this.page==='连接' && tab==='服务器') ? blue : dim)
              .onClick(() => this.changePage(tab))
          })
        }.width('100%').backgroundColor(Color.White)
      }
    }.width('100%').height('100%').backgroundColor('#F3F6FC')
    .onAreaChange((_old: Area,area: Area) => this.small=Number(area.width)<310 || Number(area.height)<350)
  }
}
