import { common } from '@kit.AbilityKit'
import { preferences } from '@kit.ArkData'
import { picker, fileIo as fs } from '@kit.CoreFileKit'
import { util } from '@kit.ArkTS'
import { notificationManager } from '@kit.NotificationKit'
import { call } from 'libmetrics.so'
import { Server, Host, GPU, Snapshot, Trace, quoted } from './Monitor'

const navy = '#14223E'
const blue = '#315AE7'
const green = '#008C79'
const dim = '#586780'

@Styles function panel() {
  .width('100%').backgroundColor('#FFFFFF').padding(16).borderRadius(18)
}

@Entry
@Component
struct Index {
  @State private page: string = '服务器'
  @State private small: boolean = false
  @State private host: string = ''
  @State private name: string = ''
  @State private port: string = '22'
  @State private user: string = ''
  @State private pwd: string = ''
  @State private key: string = ''
  @State private useKey: boolean = false
  @State private busy: boolean = false
  @State private hosts: Host[] = []
  @State private current: string = ''
  @State private online: string[] = []
  @State private state: Snapshot = new Snapshot()
  @State private notices: string[] = []
  @State private command: string = ''
  @State private terminal: string = ''
  @State private path: string = ''
  @State private metrics: Trace[] = []
  @State private metric: number = 0
  @State private status: string = ''
  @State private output: string = ''
  @State private remoteFile: string = ''
  @State private link: string = ''
  @State private external: boolean = false
  @State private env: string = ''
  @State private enabled: boolean = false
  @State private info: string = ''
  private tabs: string[] = ['服务器','资源','训练','终端','文件','消息']
  private timer: number = -1
  private sessions: Map<string,Server> = new Map()
  private selected?: Server
  private ctx: common.UIAbilityContext = this.getUIContext().getHostContext() as common.UIAbilityContext
  private prefs: preferences.Preferences = preferences.getPreferencesSync(this.ctx, {name:'profiles'})
  private probe: string = ''
  private events: string = ''
  private drawing: CanvasRenderingContext2D = new CanvasRenderingContext2D(new RenderingContextSettings(true))

  aboutToAppear(): void {
    this.hosts = JSON.parse(this.prefs.getSync('servers','[]') as string) as Host[]
    this.probe = this.readAsset('probe.py')
    this.events = this.readAsset('events.py')
    this.timer = setInterval(() => this.poll(), 700)
  }
  aboutToDisappear(): void {
    clearInterval(this.timer)
    this.sessions.forEach((s:Server) => { this.close(s) })
  }
  private readAsset(name: string): string {
    const bytes = this.ctx.resourceManager.getRawFileContentSync(name)
    return util.TextDecoder.create('utf-8').decodeToString(bytes)
  }
  private async event(message: string): Promise<void> {
    this.notices = [new Date().toLocaleTimeString() + '    ' + message].concat(this.notices).slice(0,100)
    if (!this.enabled) return
    try {
      await notificationManager.publish({
        id: Math.floor(Date.now()/1000) % 100000,
        content: {contentType:notificationManager.ContentType.NOTIFICATION_CONTENT_BASIC_TEXT,
          normal:{title:'RemoteAnything',text:message}}
      })
    } catch { this.enabled = false }
  }
  private async alerts(): Promise<void> {
    if (this.enabled) { this.enabled = false; return }
    try {
      await notificationManager.requestEnableNotification(this.ctx)
      this.enabled = await notificationManager.isNotificationEnabled()
    } catch { this.info = '请在系统设置中开启通知' }
  }
  private async close(s: Server): Promise<void> {
    s.connected = false
    this.online = this.online.filter((id: string) => id !== s.address.id)
    this.sessions.delete(s.address.id)
    if (s === this.selected) {
      this.selected = undefined
      this.current = ''
      this.terminal = ''
      this.link = ''
      this.page = '服务器'
    }
    try { await call(s.address.id,'close',[]) } catch {}
  }
  private select(s: Server): void {
    this.selected = s
    this.current = s.address.name
    this.state = s.snapshot
    this.terminal = s.terminal
    this.path = s.log.path
    this.metrics = s.trace.slice()
    this.metric = 0
    this.link = s.link
    this.status = s.status
    this.page = '资源'
    this.info = ''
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
    this.key = ''
    this.pwd = ''
    this.page = '连接'
  }
  private async login(): Promise<void> {
    if (!this.host.trim() || !this.user.trim() || !/^\d{1,5}$/.test(this.port) ||
      Number(this.port) < 1 || Number(this.port) > 65535 || (this.useKey ? !this.key : !this.pwd)) {
      this.info = '请检查地址、端口和登录凭据'
      return
    }
    this.busy = true
    const address = this.host.trim()
    const addressPort = String(Number(this.port))
    const endpoint = '[' + address + ']:' + addressPort
    const user = this.user.trim()
    const h: Host = {id:user+'@'+endpoint,name:this.name.trim() || address,host:address,port:addressPort,user:user}
    try {
      const old = this.sessions.get(h.id)
      if (old) { this.select(old); return }
      let pin = this.prefs.getSync('pin:'+endpoint,'') as string
      if (!pin) {
        pin = await call(h.id,'fingerprint',[address,addressPort])
        const choice = await this.getUIContext().getPromptAction().showDialog({
          title:'核对 SSH 主机指纹', message:endpoint+'\n'+pin+'\n请向管理员核对，一致后再信任。',
          buttons:[{text:'取消',color:dim},{text:'信任',color:blue}]
        })
        if (choice.index !== 1) return
        this.prefs.putSync('pin:'+endpoint,pin)
      }
      await call(h.id,'login',[address,addressPort,pin,user,this.pwd,this.useKey ? this.key.trim()+'\n' : ''])
      const machine = new Server(h)
      this.sessions.set(h.id,machine)
      this.online = Array.from(this.sessions.keys())
      this.hosts = [h].concat(this.hosts.filter((v: Host) => v.id !== h.id))
      this.prefs.putSync('servers',JSON.stringify(this.hosts))
      await this.prefs.flush()
      this.select(machine)
      this.event(h.name+' · SSH 已连接')
    } catch (err) { this.info = (err as Error).message }
    finally { this.pwd = ''; this.key = ''; this.busy = false }
  }

  private poll(): void {
    this.sessions.forEach((s: Server) => {
      if (!s.busy && s.connected) this.sample(s)
    })
  }
  private async sample(s: Server): Promise<void> {
    s.busy = true
    try {
      if (Date.now() > s.next) {
        s.next = Date.now()+5000
        await s.measure(this.probe)
        if (!s.connected) return
        if (s === this.selected) this.state = s.snapshot
        s.notices.splice(0).forEach((note: string) => this.event(s.address.name+' · '+note))
        if (s.link && await call(s.address.id,'serving',[]) === 'no') {
          await call(s.address.id,'stop',[])
          s.link = ''
          if (s === this.selected) this.link = ''
          this.event(s.address.name + ' · TensorBoard 已停止')
        }
      }
      if (s.log.path && Date.now() >= s.nextLog) {
        await s.train(this.events)
        if (s === this.selected) {
          this.metrics = s.trace.slice()
          if (this.metric >= this.metrics.length) this.metric = 0
          this.status = s.status
        }
      }
      if (s === this.selected && this.page === '终端') await this.send('')
      if (s === this.selected) this.draw()
    } catch (err) {
      const reason = (err as Error).message
      if (s === this.selected) this.info = reason
      if (reason.includes('SSH 通道') || reason.includes('超时')) {
        this.event(s.address.name+' · SSH 连接异常')
        await this.close(s)
      }
    } finally { s.busy = false }
  }
  private async send(data: string): Promise<void> {
    const s = this.selected
    if (!s) return
    try {
      const chunk = await call(s.address.id,'shell',[data])
      if (chunk) {
        s.terminal = (s.terminal+chunk.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,'')).slice(-65536)
        if (this.selected === s) this.terminal = s.terminal
      }
    } catch (err) { this.info = (err as Error).message }
  }
  private async board(): Promise<void> {
    const s = this.selected
    if (!s || (!s.link && !this.path.trim())) { this.info = '请先填写日志目录'; return }
    this.busy = true
    try {
      if (s.link) {
        await call(s.address.id,'stop',[])
        s.link = ''
      } else {
        const env = this.env.trim() ? 'conda run --no-capture-output -n '+quoted(this.env.trim())+' ' : ''
        const command = 'exec '+env+'tensorboard --host 127.0.0.1 --port 6006 --logdir '+quoted(this.path.trim())
        const port = await call(s.address.id,'start',[command,'6006'])
        s.link = 'http://127.0.0.1:'+port+'/'
      }
      if (s === this.selected) this.link = s.link
    } catch (err) { this.info = (err as Error).message }
    finally { this.busy = false }
  }
  private async transfer(op: string): Promise<void> {
    const s = this.selected
    const path = this.remoteFile.trim()
    if (op !== 'key' && (!s || !path)) { this.info = '填写服务器上的完整文件名'; return }
    this.busy = true
    try {
      const p = new picker.DocumentViewPicker(this.ctx)
      const uris = op === 'download' ? await p.save({newFileNames:[path.split('/').pop() || 'file']}) :
        await p.select({maxSelectNumber:1})
      if (!uris.length) return
      const file = fs.openSync(uris[0],op === 'download' ? fs.OpenMode.WRITE_ONLY | fs.OpenMode.TRUNC : fs.OpenMode.READ_ONLY)
      try {
        if (op === 'key') {
          const size = fs.statSync(file.fd).size
          if (size <= 0 || size > 262144) throw new Error('私钥大小无效')
          const bytes = new ArrayBuffer(size)
          if (fs.readSync(file.fd,bytes) !== size) throw new Error('文件读取不完整')
          this.key = util.TextDecoder.create('utf-8').decodeToString(new Uint8Array(bytes))
          this.useKey = true
        } else if (s) {
          await call(s.address.id,op,[path,String(file.fd)])
          this.event(s.address.name+' · 文件传输完成')
          this.info = '文件传输完成'
        }
      } finally { fs.closeSync(file.fd) }
    } catch (err) { this.info = (err as Error).message }
    finally { this.busy = false }
  }
  private draw(): void {
    const c = this.drawing
    const points = this.page === '训练' ? this.metrics[this.metric]?.graph() : this.state.cpuSeries
    c.clearRect(0,0,c.width,c.height)
    if (!points || points.length < 2) return
    let low = points[1]
    let high = low
    for (let i = 1; i < points.length; i+=2) {
      low = Math.min(low,points[i])
      high = Math.max(high,points[i])
    }
    c.strokeStyle = blue
    c.lineWidth = 2
    c.beginPath()
    for (let i=0; i<points.length; i+=2) {
      const x = 4+(c.width-8)*(points[i]-points[0])/Math.max(1,points[points.length-2]-points[0])
      const y = c.height-6-(c.height-12)*(points[i+1]-low)/Math.max(1e-15,high-low)
      if (i === 0) c.moveTo(x,y)
      else c.lineTo(x,y)
    }
    c.stroke()
  }

  @Builder
  private loginForm() {
    Column({space:10}) {
      Text('新建 SSH 连接').fontSize(21).fontWeight(700).fontColor(navy)
      TextInput({placeholder:'名称',text:this.name}).onChange((v: string) => this.name=v)
      TextInput({placeholder:'地址',text:this.host}).onChange((v: string) => this.host=v)
      TextInput({placeholder:'端口',text:this.port}).type(InputType.Number).onChange((v: string) => this.port=v)
      TextInput({placeholder:'用户名',text:this.user}).onChange((v: string) => this.user=v)
      Row({space:6}) {
        Button('密码').onClick(() => this.useKey=false)
        Button('密钥文件').onClick(() => this.transfer('key'))
        Button('粘贴密钥').onClick(() => this.useKey=true)
      }
      if (this.useKey) {
        TextArea({placeholder:'粘贴 PEM 或 OpenSSH 私钥',text:this.key}).height(92)
          .onChange((v: string) => this.key=v)
      }
      TextInput({placeholder:this.useKey ? '私钥口令（如有）' : '密码',text:this.pwd})
        .type(InputType.Password).onChange((v: string) => this.pwd=v)
      Text('仅保存连接信息与指纹。长按输入框使用系统编辑菜单。').fontSize(13).fontColor(dim)
      Button('连接服务器').width('100%').backgroundColor(blue).enabled(!this.busy).onClick(() => this.login())
    }.panel()
  }

  @Builder
  private home() {
    Column({space:10}) {
      Text('在线服务器').fontColor(Color.White).fontSize(14)
      Text(this.online.length+' / '+this.hosts.length+' 台').fontColor(Color.White).fontWeight(700).fontSize(30)
    }.width('100%').padding(22).backgroundColor(blue).borderRadius(18)
    ForEach(this.hosts,(h: Host) => {
      Column({space:8}) {
        Text(h.name+(this.online.includes(h.id) ? '   ● 在线' : '    连接')).fontColor(navy).fontWeight(700)
        Text(h.id).fontSize(13).fontColor(dim)
      }.panel().onClick(() => this.form(h))
    }, (h: Host) => h.id+this.online.includes(h.id))
    Button('＋  添加 SSH 连接').backgroundColor(blue).onClick(() => this.form())
  }

  @Builder
  private resourcesView() {
    Column({space:8}) {
      Text('CPU   '+this.state.cpu).fontColor(blue).fontWeight(700).fontSize(22)
      Canvas(this.drawing).width('100%').height(this.small ? 56 : 124).onReady(() => this.draw())
      Text(this.state.time + ' 更新').fontSize(12).fontColor(dim)
      if (!this.small) {
        Text('内存  '+this.state.memory).fontColor(navy)
        Text(this.state.network).fontColor(green)
        ForEach(this.state.disks,(s: string) => { Text(s).fontColor(dim).fontSize(14) })
      }
    }.panel()
    if (!this.small) {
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
      TextInput({text:this.path,placeholder:'远程日志目录'}).onChange((v: string) => this.path=v)
      Row({space:8}) {
        Button('内置看板').backgroundColor(this.external ? dim : blue).onClick(() => {
          this.external=false
          if (this.path.trim() && this.selected) {
            this.selected.changePath(this.path.trim())
            this.metrics=[]
            this.status='同步中'
          }
        })
        Button('TensorBoard 链接').backgroundColor(this.external ? blue : dim).onClick(() => this.external=true)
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
          TextInput({text:this.env,placeholder:'Conda 环境（可选）'}).onChange((v: string) => this.env=v)
        }
        Button(this.link ? '停止' : '启动并转发').enabled(!this.busy).onClick(() => this.board())
        Text('远程 6006 → 本机回环地址 · 保持 SSH 在线').fontColor(dim).fontSize(12)
      }.panel()
    } else {
      if (!this.small) {
        Scroll() {
          Row({space:5}) {
            ForEach(this.metrics,(t: Trace,i: number) => {
              Button(t.run+' · '+t.name).fontSize(13).backgroundColor(i===this.metric ? blue : dim)
                .onClick(() => { this.metric=i; this.draw() })
            },(t: Trace) => t.run+'/'+t.name)
          }
        }.scrollable(ScrollDirection.Horizontal).width('100%')
      }
      Column({space:6}) {
        if (this.metrics.length > this.metric) {
          Text(this.metrics[this.metric].name).fontColor(navy).fontWeight(700)
          Text(this.metrics[this.metric].latest()).fontColor(blue).fontSize(18)
          Canvas(this.drawing).width('100%').height(this.small ? 58 : 168).onReady(() => this.draw())
        }
        Text(this.status || '输入目录后轻触内置看板开始同步').fontColor(dim).fontSize(12)
      }.panel()
    }
  }

  @Builder
  private terminalView() {
    Text(this.terminal || '正在打开 PTY…').width('100%').backgroundColor(navy).fontColor('#B8F2EA')
      .fontFamily('monospace').fontSize(13).padding(14).borderRadius(14).copyOption(CopyOptions.LocalDevice)
    Row({space:6}) {
      Button('Ctrl+C').onClick(() => this.send('\x03'))
      Button('↑').onClick(() => this.send('\x1b[A'))
      Button('Tab').onClick(() => this.send('\t'))
      Button('GPU').onClick(() => this.send('nvidia-smi\r'))
    }
    TextInput({text:this.command,placeholder:'输入命令'}).onChange((v: string) => this.command=v)
    Button('发送').onClick(() => { this.send(this.command+'\r'); this.command='' })
  }
  build() {
    Column() {
      Row({space:8}) {
        Image($r('app.media.icon')).width(30).height(30)
        Text(this.current || 'RemoteAnything').fontSize(18).fontWeight(700).fontColor(navy).layoutWeight(1)
        if (this.small && this.selected) {
          Button(this.page==='训练'?'CPU':'训练').onClick(() => this.page=this.page==='训练'?'资源':'训练')
        }
      }.padding(10).backgroundColor(Color.White).width('100%')
      Scroll() {
        Column({space:12}) {
          if (this.info) { Text(this.info).fontColor('#AE3551').fontSize(13) }
          if (this.page==='服务器') { this.home() }
          else if (this.page==='连接') { this.loginForm() }
          else if (this.page==='消息') {
            Button(this.enabled?'关闭系统通知':'开启系统通知').onClick(() => this.alerts())
            ForEach(this.notices,(n: string) => { Text(n).fontColor(navy).panel() })
          } else if (this.page==='资源') { this.resourcesView() }
          else if (this.page==='训练') { this.trainingView() }
          else if (this.page==='终端') { this.terminalView() }
          else if (this.page==='文件') {
            Text('SFTP 文件传输').fontSize(20).fontWeight(700).fontColor(navy)
            TextInput({placeholder:'远程完整文件名',text:this.remoteFile}).onChange((v: string) => this.remoteFile=v)
            Button('手机 → 远端').enabled(!this.busy).onClick(() => this.transfer('upload'))
            Button('远端 → 手机').enabled(!this.busy).onClick(() => this.transfer('download'))
            Text('上传时不会覆盖已有文件。').fontColor(dim)
          }
        }.padding(12).width('100%')
      }.layoutWeight(1).width('100%')
      if (!this.small || !this.current || (this.page!=='资源' && this.page!=='训练')) {
        Row() {
          ForEach(this.tabs,(tab: string) => {
            Text(tab).fontSize(13).height(52).layoutWeight(1).textAlign(TextAlign.Center)
              .fontColor(this.page===tab?blue:dim).onClick(() => {
                this.page = tab==='服务器' || tab==='消息' || this.selected ? tab : '服务器'
                this.info = ''
                this.key = ''
                this.pwd = ''
              })
          })
        }.width('100%').backgroundColor(Color.White)
      }
    }.width('100%').height('100%').backgroundColor('#F3F6FC')
    .onAreaChange((_old: Area,area: Area) => this.small=Number(area.width)<310 || Number(area.height)<350)
  }
}
