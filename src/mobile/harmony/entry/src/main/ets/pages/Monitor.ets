import { call, rates, idle, curve } from 'libmetrics.so'

export interface Host {
  name: string
  host: string
  port: string
  user: string
  id: string
}

interface Probe {
  watchState?: string
  exits?: number[]
  counters: number[]
  memory: number[]
  disks: Array<Array<number|string>>
  gpu: Array<Array<number|string>>
}
interface Batch {
  points: Record<string, Record<string, number[][]>>
  state: Object
  resets: string[]
  purges: Record<string, Record<string, number>>
  error: string
  files: number
  backlog: boolean
}
export class Request {
  path: string = ''
  recursive: boolean = true
  state: Object = new Object()
}

export class GPU {
  label: string = ''
  used: number = 0
  total: number = 0
  load: number = 0
  free: boolean = false
}

export class Snapshot {
  cpu: string = '—'
  cpuSeries: number[] = []
  memory: string = '—'
  receive: string = '—'
  upload: string = '—'
  latency: number = 0
  disks: string[] = []
  cards: GPU[] = []
  time: string = ''
}

export class Trace {
  run: string = ''
  name: string = ''
  data: number[] = []
  constructor(run: string, name: string) {
    this.run = run
    this.name = name
  }
  graph(): number[] {
    return curve(this.data, 400, 0)
  }
  latest(): string {
    const n = this.data.length
    return n > 1 ? this.data[n - 1].toPrecision(5) + '    Step ' + this.data[n - 2] : '—'
  }
}

export function quoted(value: string): string {
  return "'" + value.replace(/'/g, "'\\''") + "'"
}

function capacity(bytes: number): string {
  if (bytes < 0) return '—'
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KiB'
  if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + ' MiB'
  return (bytes / 1073741824).toFixed(1) + ' GiB'
}

export enum NetworkState {
  Waiting = '等待采样',
  Healthy = 'SSH 在线',
  Delayed = '采样延迟',
  Failed = '采样异常',
  Offline = 'SSH 已断开'
}

function speed(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—'
  return bytes < 1024 ? bytes.toFixed(0) + ' B/s' : capacity(bytes) + '/s'
}

export class Server {
  resourceSamples: number[][] = []
  repository: string = ''
  watches: string = '[]'
  address: Host
  sessionId: string
  connected: boolean = true
  snapshot: Snapshot = new Snapshot()
  previous: number[] = []
  private lastResponse: number = Date.now()
  sampleFailed: boolean = false
  trace: Trace[] = []
  log: Request = new Request()
  terminal: string = ''
  link: string = ''
  boardTmux: boolean = false
  boardPort: string = ''
  boardBusy: boolean = false
  boardNote: string = ''
  boardForward: boolean = false
  status: string = ''
  next: number = 0
  busy: boolean = false
  nextLog: number = 0
  notices: string[] = []
  stable: string[] = []
  constructor(address: Host, sessionId: string) {
    this.address = address
    this.sessionId = sessionId
  }
  async execute(command: string, request: string = ''): Promise<string> {
    return await call(this.sessionId, 'exec', [command, request])
  }
  async python(script: string, prefix: string, input: string = ''): Promise<string> {
    const text = await this.execute('python3 -I -u -c ' + quoted(script), input)
    const start = text.indexOf(prefix)
    if (start < 0) throw new Error('请检查服务器 Python 3 和目录权限')
    return text.slice(start + prefix.length).split('\n')[0]
  }
  // Transport and freshness are independent of RX/TX. A quiescent NIC or a
  // first sample without a measurement interval is still a valid SSH reply.
  networkState(): NetworkState {
    if (!this.connected) return NetworkState.Offline
    if (this.sampleFailed) return NetworkState.Failed
    if (Date.now() - this.lastResponse >= 15000) return NetworkState.Delayed
    return this.snapshot.time ? NetworkState.Healthy : NetworkState.Waiting
  }
  async measure(probe: string, watching: boolean = true): Promise<void> {
    const started = Date.now()
    const prior = watching ? this.watches : '[]'
    const data = JSON.parse(await this.python(probe, 'RA_METRICS ',prior==='[]'?'':prior+'\n')) as Probe
    if (watching && prior===this.watches && data.watchState && data.watchState.length<=65536) {
      this.watches=data.watchState
      if (data.exits) data.exits.slice(0,32).forEach((pid: number) => this.notices.push('监视进程已退出 · PID '+pid))
    }
    const diff = rates(this.previous, data.counters)
    const state = new Snapshot()
    state.cpuSeries = this.snapshot.cpuSeries.slice(-718)
    if (diff[0] >= 0) {
      state.cpu = diff[0].toFixed(1) + '%'
      state.cpuSeries.push(Date.now(), diff[0])
    }
    state.memory = capacity(data.memory[0] * 1024) + ' / ' + capacity(data.memory[1] * 1024)
    state.receive = speed(diff[1])
    state.upload = speed(diff[2])
    data.disks.forEach((disk: Array<number|string>) => {
      state.disks.push(String(disk[0]) + '   ' + capacity(Number(disk[1])) + ' / ' + capacity(Number(disk[2])))
    })
    const stable: string[] = []
    data.gpu.forEach((row: Array<number|string>) => {
      const g = new GPU()
      g.label = 'GPU ' + row[0] + '  ·  ' + row[1]
      g.load = Number(row[2])
      g.used = Number(row[3])
      g.total = Number(row[4])
      g.free = idle(g.load, g.used, 5, 1024)
      if (g.free && this.snapshot.cards.some((v: GPU) => v.label === g.label && v.free)) {
        stable.push(g.label)
        if (!this.stable.includes(g.label)) this.notices.push(g.label + ' 已空闲')
      }
      state.cards.push(g)
    })
    this.stable = stable
    this.previous = data.counters
    this.sampleFailed = false
    this.lastResponse = Date.now()
    const loads = state.cards.filter((g:GPU)=>g.load>=0 && g.load<=100)
    const memory = state.cards.filter((g:GPU)=>g.used>=0)
    const gpu = loads.length ? loads.reduce((n:number,g:GPU)=>n+g.load,0)/loads.length : -1
    const used = memory.length ? memory.reduce((n:number,g:GPU)=>n+g.used,0) : -1
    this.resourceSamples.push([this.lastResponse,diff[0],data.memory[0]/1048576,gpu,used])
    if (this.resourceSamples.length>120) this.resourceSamples.shift()
    state.latency = Math.max(0,this.lastResponse-started)
    state.time = new Date(this.lastResponse).toLocaleTimeString()
    this.snapshot = state
  }
  changePath(path: string): void {
    this.log = new Request()
    this.log.path = path
    this.trace = []
    this.nextLog = 0
    this.status = '准备同步'
  }
  async train(events: string): Promise<void> {
    const req = this.log
    if (!req.path || Date.now() < this.nextLog) return
    this.nextLog = Date.now() + 10000
    const response = await this.python(events, 'RA_EVENTS ', JSON.stringify(req) + '\n')
    if (!this.connected || this.log !== req) return
    const batch = JSON.parse(response) as Batch
    if (batch.error) {
      this.status = '日志同步失败 · ' + batch.error
      return
    }
    this.trace = this.trace.filter((v: Trace) => !batch.resets.includes(v.run))
    this.trace.forEach((item: Trace) => {
      const cut = batch.purges[item.run]
      if (cut) {
        const start = Math.min(cut['*'] ?? Number.MAX_VALUE, cut[item.name] ?? Number.MAX_VALUE)
        while (item.data.length && item.data[item.data.length-2] >= start) item.data.splice(-2)
      }
    })
    Object.keys(batch.points).forEach((run: string) => {
      const tags = batch.points[run]
      Object.keys(tags).forEach((tag: string) => {
        let index = this.trace.findIndex((t: Trace) => t.run === run && t.name === tag)
        if (index < 0 && this.trace.length < 40) {
          index = this.trace.length
          this.trace.push(new Trace(run, tag))
        }
        if (index < 0) return
        const line = this.trace[index]
        tags[tag].forEach((p: number[]) => {
          while (line.data.length && line.data[line.data.length-2] >= p[0]) line.data.splice(-2)
          if (Number.isFinite(p[2])) line.data.push(p[0],p[2])
        })
        if (line.data.length > 4000) line.data = line.data.slice(-4000)
      })
    })
    this.trace = this.trace.filter((t: Trace) => t.data.length > 0)
    req.state = batch.state
    if (batch.backlog) this.nextLog = 0
    this.status = batch.backlog ? '正在读取历史记录' :
      new Date().toLocaleTimeString() + ' 同步   ·   ' + batch.files + ' 个文件'
  }
}
