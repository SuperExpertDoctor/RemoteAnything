import { preferences } from '@kit.ArkData'
import { common } from '@kit.AbilityKit'
import { ExperimentFiles } from './ExperimentFiles'
import { AnalysisClient } from './AnalysisClient'
import { webview } from '@kit.ArkWeb'
import { util } from '@kit.ArkTS'
import { call } from 'libmetrics.so'
import { Server, quoted } from './Monitor'

class Packet {
  id: number = -1
  kind: string = ''
  action: string = ''
  label: string = ''
  payload: string = '{}'
  elevate: boolean = false
}

class Location {
  path: string = ''
  root: string = ''
}

// Bind a single method to a local rawfile. The page cannot request a URL,
// an arbitrary shell command, or access the credential input.
class Inbox {
  dispatch: (message: string) => void = () => {}
  postMessage(message: string): void {
    if (message.length <= 5000000) setTimeout(() => this.dispatch(message), 0)
  }
}

@Component
export struct Lab {
  @Require server: Server
  kind: string = ''
  path: string = ''
  notify: (value: string, shown?: boolean) => void = () => {}
  inside: boolean = true
  terminal: (value: string) => void = () => {}
  @Prop @Watch('power') foreground: boolean = true
  @State private approval: boolean = false
  @State private headline: string = ''
  @State private detail: string = ''
  @State private secret: string = ''
  @State private useSudo: boolean = false
  private controller: webview.WebviewController = new webview.WebviewController()
  private bridge: Inbox = new Inbox()
  private scope: string = ''
  private pending: Packet = new Packet()
  private loaded: boolean = false
  private ended: boolean = false

  private analysis: AnalysisClient = new AnalysisClient()
  private storage?: preferences.Preferences
  private controlKey(): string {
    return 'ops-'+this.server.address.id
  }
  private readState(): string {
    if (!this.storage || this.kind!=='process') return '{}'
    const count = this.storage.getSync(this.controlKey(),0) as number
    let raw = ''
    for(let i=0;i<Math.min(count,100);i++){
      raw += this.storage.getSync(this.controlKey()+'-'+i,'') as string
    }
    return raw || '{}'
  }
  private saveState(raw: string): void {
    if(!this.storage) return
    try {
      const count = this.storage.getSync(this.controlKey(),0) as number
      const next = raw==='{"version":1}' ? 0 : Math.ceil(raw.length/2000)
      for(let i=0;i<next;i++){
        this.storage.putSync(this.controlKey()+'-'+i, raw.slice(i*2000,(i+1)*2000))
      }
      for(let j=next;j<Math.min(count,100);j++)this.storage.deleteSync(this.controlKey()+'-'+j)
      this.storage.putSync(this.controlKey(),next)
      this.storage.flush().catch(()=>{ this.notify('管理设置保存失败') })
    } catch { this.notify('管理设置保存失败') }
  }
  private async analyse(msg: Packet): Promise<void> {
    try {
      const result = await this.analysis.query(msg.payload)
      if(this.pending.id===msg.id)this.reply(result)
    } catch {
      if(this.pending.id===msg.id)this.reply('null',this.foreground?'无法连接 AI，请检查地址、网络或证书':'cancel')
    }
  }

  aboutToAppear(): void {
    try {
      const ctx = this.getUIContext().getHostContext()
      if (ctx && this.kind==='process') this.storage = preferences.getPreferencesSync(ctx,{ name: 'control' })
    } catch { this.notify('管理设置读取失败') }
    this.ended = false
    this.loaded = false
    this.bridge.dispatch = (message: string) => { this.accept(message) }
  }
  aboutToDisappear(): void {
    this.analysis.cancel()
    this.ended = true
    this.loaded = false
    this.approval = false
    this.pending = new Packet()
    this.secret = ''
    this.scope = ''
    this.bridge.dispatch = () => {}
  }
  private power(): void {
    if (this.loaded) this.invoke('RA.active('+this.foreground+')')
    if (!this.foreground) this.analysis.cancel()
    if (!this.foreground && this.approval) this.cancel()
  }
  private async invoke(text: string): Promise<void> {
    try {
      if (!this.ended && (this.kind==='archive'||this.server.connected)) await this.controller.runJavaScript(text)
    } catch {
      if (!this.ended) this.notify('工作区显示失败，请重新打开')
    }
  }
  private ready(): void {
    if (this.loaded || this.ended) return
    this.loaded = true
    const args: string[] = [this.kind, this.server.address.name, this.path, this.kind==='process'?this.server.watches:'[]',
      this.readState(),this.kind==='training'?this.server.address.id:'',String(this.inside),
      this.kind==='training'?this.server.address.user:'',this.kind==='training'?this.server.address.host:'',
      this.kind==='training'?this.server.address.port:'']
    this.invoke('RA.start('+args.map((v: string) => JSON.stringify(v)).join(',')+')')
  }
  private reply(value: string = 'null', error: string = ''): void {
    const id = this.pending.id
    this.pending = new Packet()
    if (!this.ended && id>0) this.invoke('RA.receive('+id+','+JSON.stringify(value)+','+JSON.stringify(error)+')')
  }
  private asset(file: string): string {
    try {
      const context = this.getUIContext().getHostContext()
      if (!context) throw new Error('No host context')
      const data = context.resourceManager.getRawFileContentSync(file)
      return util.TextDecoder.create('utf-8').decodeToString(data)
    } catch {
      throw new Error('无法读取内置资源 ' + file + '，请检查安装包是否完整')
    }
  }
  private cancel(): void {
    this.approval = false
    this.secret = ''
    this.reply('null','cancel')
  }
  private authorize(title: string, body: string, sudo: boolean): void {
    this.useSudo = sudo
    this.secret = ''
    this.headline = title
    this.detail = this.server.address.name + '\n' + body
    this.approval = true
  }
  private allow(): void {
    if (!this.foreground || this.ended) { this.cancel(); return }
    this.approval = false
    if (this.useSudo) {
      const pass = this.secret
      this.secret = ''
      if (!pass || pass.length>4096 || /[\r\n\x00]/.test(pass)) {
        this.reply('null','密码格式不正确')
        return
      }
      this.execute(pass)
    } else {
      this.scope = this.server.repository
      this.reply('true')
    }
  }
  private accept(text: string): void {
    if (this.ended || (this.kind!=='archive' && !this.server.connected) || !this.loaded) return
    let msg: Packet
    try { msg = JSON.parse(text) as Packet } catch { return }
    if (msg.kind === 'report' && !msg.id) {
      this.notify(this.server.address.name+' · '+msg.label.slice(0,72)+(['exit','review','ai'].includes(msg.action)?'':'失败'),msg.action!=='exit')
      return
    }
    if (msg.kind==='control' && msg.action==='save' && !msg.id && this.kind==='process' && msg.payload.length<=200000) {
      this.saveState(msg.payload)
      return
    }
    if (msg.kind === 'watch' && this.kind==='process' && !msg.id && msg.payload.length<=32768) {
      this.server.watches = msg.payload
      return
    }
    if (msg.id<=0 || this.pending.id>0) return
    this.pending = msg
    if (!this.foreground) { this.cancel(); return }
    if (!/^[a-z-]{1,24}$/.test(msg.action)) { this.reply('null','请求无效'); return }
    if ((this.kind==='training' || this.kind==='archive') && msg.kind==='library' && !msg.elevate) {
      if (msg.action==='resources') this.reply(this.kind==='archive'?'[]':JSON.stringify(this.server.resourceSamples))
      else this.local(msg)
      return
    }
    if (this.kind==='process' && msg.kind==='ai' && !msg.elevate && ['models','test','analyse'].includes(msg.action) && msg.payload.length<=20000) {
      this.analyse(msg)
      return
    }
    if (this.kind==='git' && (msg.kind==='access'||msg.kind==='terminal')) {
      const where = (JSON.parse(msg.payload) as Location).path
      if (msg.kind==='terminal') {
        if (this.scope && this.scope===where) {
          this.terminal('cd -- '+quoted(where))
        } else { this.reply('null','只读模式无法打开终端') }
        return
      }
      this.scope = ''
      if (msg.action==='lock') { this.reply('true'); return }
      if (msg.action!=='unlock' || !where || where!==this.server.repository || !where.startsWith('/')) {
        this.reply('null','请先打开仓库')
        return
      }
      this.authorize('允许更改仓库？',where+'\nGit 可能运行仓库钩子。仅在信任该仓库时允许更改。',false)
      return
    }
    if (!(this.kind==='training' && (msg.kind==='events'||(msg.kind==='related' && ['scan','stop'].includes(msg.action)) ||
        (msg.kind==='artifacts' && ['scan','part','processes','browse','observe'].includes(msg.action)))) &&
        !(this.kind==='process' && msg.kind==='agent') &&
        !(this.kind==='git' && (msg.kind==='reader'||msg.kind==='worktree'))) {
      this.reply('null','请求无效')
      return
    }
    if (msg.elevate) {
      if (msg.kind!=='agent' || !['inspect','end'].includes(msg.action) || msg.payload.length>8192) {
        this.reply('null','此操作无法授权')
        return
      }
      this.authorize('本次操作需要 sudo',msg.label.slice(0,1700),true)
    } else {
      this.execute('')
    }
  }
  private async local(req: Packet): Promise<void> {
    try {
      const context = this.getUIContext().getHostContext() as common.UIAbilityContext
      const library = new ExperimentFiles(context)
      const result = await library.execute(req.action,req.payload)
      if (!this.ended && this.pending.id===req.id) this.reply(result)
    } catch (err) {
      if (!this.ended && this.pending.id===req.id)
        this.reply('null',(err as Error).message==='cancel'?'cancel':'本机实验库操作失败，请检查剩余空间并重新打开')
    }
  }
  private async execute(password: string): Promise<void> {
    const req = this.pending
    try {
      const log = req.kind==='events'
      const script = log ? this.asset('events.py') :
        req.kind==='related' ? "__name__='ra'\n"+this.asset('worker.py')+'\n'+this.asset('agent.py')+'\n'+this.asset('related_agent.py')+'\n'+this.asset('mobile_rpc.py') :
        "__name__='ra'\n"+this.asset(req.kind+'.py')+'\n'+this.asset('mobile_rpc.py')
      const params = log?'':' '+quoted(req.action)+' '+quoted(this.scope)+(req.elevate?' '+quoted(req.payload):'')
      const python = req.elevate ? "sudo -k -S -p '' -- /usr/bin/python3" : 'python3'
      const command = python + ' -I -B -u -c '+quoted(script)+params
      const raw = await call(this.server.sessionId,'exec',[command,(req.elevate?password:req.payload)+'\n'])
      if (this.ended || !this.server.connected) return
      const prefix = log?'RA_EVENTS ':'RA_RESULT '
      const pos = raw.indexOf(prefix)
      if (pos<0 || raw.length>9*1024*1024) throw new Error('请检查服务器 Python 3、SSH 和远程命令权限')
      const end = raw.indexOf('\n',pos)
      const data = raw.slice(pos+prefix.length,end<0?raw.length:end)
      if (req.kind==='artifacts' && req.action==='part') {
        const context = this.getUIContext().getHostContext() as common.UIAbilityContext
        const stored = await new ExperimentFiles(context).execute('weight',req.payload,data)
        if (!this.ended && this.pending.id===req.id) this.reply(stored)
        return
      }
      if (req.kind==='reader' && req.action==='page') {
        const canonical = (JSON.parse(data) as Location).root
        if (canonical) this.server.repository = canonical
      }
      this.reply(data)
    } catch (err) {
      this.reply('null',req.elevate?'sudo 授权失败，请检查密码与权限':(err as Error).message.slice(0,180))
    }
  }
  build() {
    Stack({alignContent:Alignment.Bottom}) {
      Web({src:$rawfile('workbench.html'),controller:this.controller})
        .width('100%').height('100%')
        .javaScriptAccess(true).fileAccess(false).domStorageAccess(false).blockNetwork(true)
        .onOverrideUrlLoading((req: WebResourceRequest) => this.loaded || !req.getRequestUrl().startsWith('resource://'))
        .javaScriptProxy({object:this.bridge,name:'Handset',methodList:['postMessage'],controller:this.controller})
        .onPageEnd(() => this.ready())
      if (this.approval) {
        Column().width('100%').height('100%').backgroundColor('#640B1830').onClick(() => this.cancel())
        Scroll() {
          Column({space:14}) {
            Text(this.headline).fontSize(19).fontWeight(700).fontColor('#182A47').width('100%')
            Text(this.detail).fontColor('#485E80').width('100%').wordBreak(WordBreak.BREAK_ALL)
            if (this.useSudo) {
              TextInput({text:this.secret,placeholder:'当前远程用户的 sudo 密码'})
                .type(InputType.Password).enableAutoFill(false).onChange((v:string) => this.secret=v)
            }
            Row({space:10}) {
              Button('取消').layoutWeight(1).fontColor('#345ADB').backgroundColor('#E9EFFF').onClick(() => this.cancel())
              Button('继续').layoutWeight(1).backgroundColor('#345ADB').onClick(() => this.allow())
            }.width('100%')
          }.padding(20).width('100%')
        }.width('100%').constraintSize({maxHeight:'94%',maxWidth:600}).backgroundColor(Color.White).borderRadius(19)
      }
    }.width('100%').layoutWeight(1)
  }
}
