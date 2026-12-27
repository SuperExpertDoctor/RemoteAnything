// Exercise exactly the N-API operations used by the ArkTS client against an
// ephemeral, loopback-only SSH server. Nothing is installed on the host.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const http = require('node:http')
const [modulePath, port, fingerprint, root] = process.argv.slice(2)
const native = require(modulePath)
const call = (op, ...args) => native.call('test', op, args)

async function main() {
  assert.equal(native.idle(5, 1024, 5, 1024), true)
  assert.deepEqual(native.rates([1,2,1,3,7], [2,4,2,9,17]), [50,6,10])
  assert.deepEqual(native.curve([0,10,1,5], 100, .5), [0,10,1,7.5])
  const target = ['127.0.0.1', port]
  const auth = ['loopback', process.env.TEST_SECRET, '']
  assert.equal(await call('fingerprint', ...target), fingerprint)
  await assert.rejects(call('login', ...target, 'different', ...auth), /主机密钥/)
  // One endpoint, two lifetimes. Late cleanup must not close the newer session.
  await native.call('old', 'login', [...target, fingerprint, ...auth])
  await call('login', ...target, fingerprint, ...auth)
  try {
    await native.call('old', 'close', [])
    await assert.rejects(native.call('old', 'exec', ['echo-test', 'ping']), /请先连接/)
    assert.equal(await call('exec', 'echo-test', 'ping'), 'pong')
    const file = root + '/local'
    const data = Buffer.from([0,1,2,3,255])
    fs.writeFileSync(file, data)
    async function transfer(op, mode) {
      const fd = fs.openSync(file, mode)
      try { await call(op, 'remote', String(fd)) }
      finally { fs.closeSync(fd) }
    }
    await transfer('upload', 'r')
    await assert.rejects(transfer('upload', 'r'), /覆盖/)
    await transfer('download', 'w')
    assert.deepEqual(fs.readFileSync(file),data)
    let shell = await call('shell', 'hello')
    for (let i = 0; i < 30 && shell.length < 5; ++i) {
      await new Promise(resolve => setTimeout(resolve, 20))
      shell += await call('shell', '')
    }
    assert.equal(shell, 'hello')
    const local = await call('start', 'service-test', '6006')
    const response = await new Promise((resolve,reject) => {
      const req = http.get('http://127.0.0.1:' + local + '/', res => {
        let text = ''
        res.on('data', chunk => { text += chunk })
        res.on('end', () => resolve(text))
      })
      req.setTimeout(8000, () => req.destroy(new Error('forward timeout')))
      req.on('error', reject)
    })
    assert.equal(response,'ok')
    await call('stop')
    await call('start','board-v2','0','0','v2')
    for(let i=0;i<40 && await call('boardState')==='starting';i++)
      await new Promise(resolve=>setTimeout(resolve,40))
    assert.equal(await call('boardState'),'ready 6006')
    await call('stop','finish')
    assert.equal(await call('boardState'),'no')
  } finally { await call('close') }
}
main().catch(err => { console.error(err); process.exitCode=1 })
