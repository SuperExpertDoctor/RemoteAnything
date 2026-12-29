import { common } from '@kit.AbilityKit'
import { picker, fileIo as fs } from '@kit.CoreFileKit'
import { util } from '@kit.ArkTS'

class Request {
  key: string = ''
  name: string = ''
  value: string = ''
  size: number = 0
  offset: number = 0
  chunk: string = ''
}

class Header {
  version: number = 0
  revision: number = 0
}

class Chunk {
  chunk: string = ''
  error: string = ''
}

// Use private opaque file IDs. Only the system picker can supply a destination
// outside the app. The index is published last, after all chunks are on disk.
export class ExperimentFiles {
  private root: string
  private ctx: common.UIAbilityContext
  private limit: number = 1048576
  private failure: string = '本机实验库操作失败，请检查剩余空间并重新打开'

  constructor(context: common.UIAbilityContext) {
    this.ctx = context
    this.root = context.filesDir + '/experiments-v1'
  }
  private async list(): Promise<Array<Array<string|number>>> {
    const names = await fs.listFile(this.root)
    const result: Array<Array<string|number>> = []
    for (let i=0; i<names.length; i++) {
      if (/^[rw][a-f0-9]{24}$/.test(names[i])) {
        result.push([names[i],(await fs.stat(this.root+'/'+names[i])).size])
      }
    }
    return result
  }
  private async save(path: string, content: string): Promise<void> {
    const text = new util.TextEncoder().encodeInto(content)
    if (text.byteLength > this.limit) throw new Error(this.failure)
    const file = await fs.open(path,fs.OpenMode.WRITE_ONLY | fs.OpenMode.CREATE | fs.OpenMode.TRUNC)
    try {
      if (await fs.write(file.fd,text.buffer) !== text.byteLength) throw new Error(this.failure)
      await fs.fsync(file.fd)
    } finally { await fs.close(file) }
  }
  private async output(req: Request): Promise<void> {
    if (!req.name || !/^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,179}$/.test(req.name)) throw new Error(this.failure)
    if (req.key && !/^w[a-f0-9]{24}$/.test(req.key)) throw new Error(this.failure)
    const doc = new picker.DocumentViewPicker(this.ctx)
    const targets = await doc.save({newFileNames:[req.name]})
    if (!targets.length) throw new Error('cancel')
    if (!req.key) {
      await this.save(targets[0],req.value)
      return
    }
    const source = this.root+'/'+req.key
    if ((await fs.stat(source)).size!==req.size) throw new Error(this.failure)
    const file = await fs.open(targets[0],fs.OpenMode.WRITE_ONLY | fs.OpenMode.TRUNC)
    try { await fs.copyFile(source,file.fd) } finally { await fs.close(file) }
  }
  private async weight(req: Request, path: string, exists: boolean): Promise<string> {
    if (!/^w[a-f0-9]{24}$/.test(req.key) || !Number.isInteger(req.size) || !Number.isInteger(req.offset) ||
        req.size<=0 || req.size>512*this.limit || req.offset<0 || req.offset>=req.size) throw new Error(this.failure)
    const bytes = await new util.Base64Helper().decode(req.chunk)
    if (bytes.byteLength!==Math.min(this.limit,req.size-req.offset)) throw new Error(this.failure)
    if (req.offset===0) {
      const files = await this.list()
      let total = req.size
      files.forEach((item: Array<string|number>)=>{ total += Number(item[1]) })
      if (exists || files.length>=192 || total>1024*this.limit) throw new Error(this.failure)
    } else if (!exists || (await fs.stat(path)).size!==req.offset) throw new Error(this.failure)
    const file = await fs.open(path,fs.OpenMode.WRITE_ONLY | fs.OpenMode.CREATE | fs.OpenMode.APPEND)
    try {
      if (await fs.write(file.fd,bytes.buffer)!==bytes.byteLength) throw new Error(this.failure)
      if (req.offset+bytes.byteLength===req.size) await fs.fsync(file.fd)
    } finally { await fs.close(file) }
    return String((await fs.stat(path)).size)
  }
  async execute(action: string, payload: string, part: string = ''): Promise<string> {
    const req = JSON.parse(payload) as Request
    if (!fs.accessSync(this.root)) await fs.mkdir(this.root,true)
    if (action==='files') return JSON.stringify(await this.list())
    if (action==='export') { await this.output(req); return 'true' }
    const index = req.key==='index'
    if (!index && !/^[rw][a-f0-9]{24}$/.test(req.key)) throw new Error(this.failure)
    const path = this.root+'/'+req.key
    const exists = fs.accessSync(path)
    if (action==='delete' && !index) {
      if (exists) await fs.unlink(path)
      return 'true'
    }
    if (action==='weight') {
      if (!part) throw new Error(this.failure)
      const response = JSON.parse(part) as Chunk
      if (response.error) return part
      req.chunk = response.chunk
      return await this.weight(req,path,exists)
    }
    const max = index ? 262144 : this.limit
    if (!index && !req.key.startsWith('r') || exists && (await fs.stat(path)).size>max) throw new Error(this.failure)
    if (action==='read') {
      if (index && !exists) return 'null'
      return await fs.readText(path)
    }
    if (action!=='write' || !req.value || req.value.length>max) throw new Error(this.failure)
    const next = JSON.parse(req.value) as Header
    if (next.version!==1) throw new Error(this.failure)
    if (index) {
      const revision = exists ? (JSON.parse(await fs.readText(path)) as Header).revision : 0
      if (next.revision!==revision+1) throw new Error(this.failure)
    } else {
      const files = await this.list()
      let total = new util.TextEncoder().encodeInto(req.value).byteLength
      files.forEach((item: Array<string|number>)=>{ total += Number(item[1]) })
      if (exists || files.length>=192 || total>1024*this.limit) throw new Error(this.failure)
    }
    const temp = this.root+'/pending'
    await this.save(temp,req.value)
    if ((await fs.stat(temp)).size>max) throw new Error(this.failure)
    await fs.rename(temp,path)
    return 'true'
  }
}
