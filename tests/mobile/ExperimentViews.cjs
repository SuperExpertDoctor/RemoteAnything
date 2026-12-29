// Opt-in browser smoke check. Use a local Playwright install with Chromium or
// supply a browser channel (for example: node ExperimentViews.cjs msedge).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const html = fs.readFileSync(path.join(__dirname, '../../src/mobile/shared/workbench.html'), 'utf8');

function launch(storage) {
  const offline = !!storage;
  const db = window.database = storage || {};
  window.deliveries = [];
  window.failures = [];
  window.Handset = { postMessage(raw) {
    const {id, kind, action, payload} = JSON.parse(raw);
    const req = JSON.parse(payload);
    const reply = result => queueMicrotask(() => RA.receive(id, JSON.stringify(result), ''));
    if (!id) { window.failures.push(kind + ':' + action); return; }
    if (kind === 'library') {
      if (action === 'read') return reply(db[req.key] || null);
      if (action === 'files') return reply([]);
      if (action === 'write') {
        if (req.value.includes('DO_NOT_STORE')) throw Error('Secret in local data');
        if (window.blocked && req.key === 'index') return reply({error:'本机空间不足'});
        db[req.key] = JSON.parse(req.value);
        return reply(true);
      }
      if (action === 'resources') return reply([[20000,4,9,77,9100],[30000,8,12,93,9800]]);
      if (action === 'export') { window.deliveries.push(req); return reply(true); }
    }
    if (offline) throw Error('Unexpected remote operation from offline mode');
    if (kind === 'events') {
      const later = req.path === 'B';
      const runs = ['s1','s2'], points = {}, rich = [];
      for (let i = 0; i < runs.length; i++) {
        const run = runs[i];
        const point = n => [n, n * 10, (later ? 5 : 0) + i * 2 + n];
        const data = [1,2,3,4,5,6].map(point);
        points[run] = {
          [later ? 'test/acc' : 'eval/accuracy']: data,
          [later ? 'fit/loss' : 'train/loss']: data.map(([n,t,x]) => [n,t,20-x]),
        };
        if (i === 0) points[run]['debug/count'] = [point(1),point(2)];
        rich.push({type:'hparams',tag:'config',run,step:1,
          value:{lr:later ? 0.03 : 0.01,api_key:'DO_NOT_STORE'}});
      }
      return reply({runs, files:2, resets:[], purges:{}, points, rich, state:{}});
    }
    throw Error('Unexpected operation ' + action);
  }};
  RA.start(offline ? 'archive' : 'training','Atlas',offline ? '' : 'A','[]','{}','fixture-id','true','train','192.0.2.10','22');
}

async function smoke(browser) {
  const page = await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:360,height:740}});
  page.setDefaultTimeout(3500);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const by = (name, root=page) => root.getByRole('button',{name,exact:true});
  const click = (name, root) => by(name, root).click();
  const select = (name,value) => page.getByLabel(name,{exact:true}).selectOption(value);
  const modal = page.getByRole('dialog').last();
  async function screen(key) {
    const dimensions = await page.evaluate(() => [
      document.documentElement.scrollWidth <= innerWidth,
      ...[...document.querySelectorAll('.dialog')].map(d => d.scrollWidth <= d.clientWidth+1)
    ]);
    assert.ok(dimensions.every(Boolean), key + ' overflow');
    if (process.env.RA_MOBILE_SHOTS) await page.screenshot({path:path.join(process.env.RA_MOBILE_SHOTS,key+'.png')});
  }
  async function open(storage) {
    await page.goto('about:blank');
    await page.setContent(html);
    await page.evaluate(launch,storage);
  }
  async function archive() {
    await click('归档到本机');
    await click('保存到本机',modal);
    await page.getByPlaceholder('搜索实验、SSH、目录或笔记').waitFor();
  }
  async function save(name) {
    await click('保存视图');
    await modal.getByPlaceholder('视图名称').fill(name);
    await modal.getByPlaceholder('记录结论与待核对事项').fill(name+'的笔记');
    await click('保存',modal);
    await page.getByRole('heading',{name,exact:true}).waitFor();
  }
  async function map(title,left,right) {
    await modal.getByPlaceholder('图表指标名称').fill(title);
    await select('A 的原始指标',left);
    await select('B 的原始指标',right);
  }
  await open(null);
  await click('指标树');
  await click('eval',modal);
  assert.equal(await page.locator('.charts > .card').count(),1);
  await click('查看 s2 的全部指标');
  assert.equal(await page.locator('.charts > .card').count(),3);
  await page.getByRole('checkbox',{name:'叠加 s1'}).check();
  assert.equal(await page.locator('.charts > .card').count(),4);
  await click('仅看共有');
  assert.equal(await page.locator('.charts > .card').count(),3);
  await archive();
  await click('综合看板');
  await page.getByPlaceholder('远程 TensorBoard 日志目录').fill('B');
  await click('读取');
  await archive();
  await screen('library-phone');
  await page.setViewportSize({width:1050,height:678});
  await screen('library-tablet');
  await page.setViewportSize({width:360,height:740});
  await click('数据分析',page.locator('.expActions'));
  await click('＋ 新建视图');
  await map('准确率','eval/accuracy','test/acc');
  await click('添加指标图',modal);
  await map('训练损失','train/loss','fit/loss');
  await screen('map');
  await click('应用指标组',modal);
  assert.equal(await page.locator('.expGraphs .chart').count(),2);
  assert.match(await page.locator('.expRank').first().innerText(),/12 ± 1.4142/);
  await select('统计方式','tail');
  assert.match(await page.locator('.expRank').first().innerText(),/10 ± 1.4142/);
  await save('性能');
  await click('＋ 新建视图');
  await map('调试','debug/count','');
  await click('应用指标组',modal);
  await save('排查');
  assert.equal(await page.locator('.expGraphs .chart').count(),1);
  assert.match(await page.locator('.expLegend').first().innerText(),/未选/);
  await click('性能 · 2');
  await by('导出').waitFor();
  await page.locator('.expSeries').last().click();
  assert.match(await modal.innerText(),/原始 Tag · fit\/loss/);
  await click('关闭',modal);
  for (const [width,height] of [[280,490],[320,550],[390,780],[600,320],[768,900],[1050,840]]) {
    await page.setViewportSize({width,height});
    await screen('analysis-'+width);
    await click('指标组 · 2');
    await screen('aliases-'+width);
    await click('关闭',modal);
  }
  await page.emulateMedia({colorScheme:'dark'});
  await screen('dark');
  for (const name of ['CSV','LaTeX','JSON']) {
    await click('导出');
    await click(name,modal);
    await click('保存文件',modal);
    await modal.waitFor({state:'detached'});
  }
  const [csv,tex,json] = await page.evaluate(() => window.deliveries);
  assert.match(csv.value,/Source Tag/);
  assert.match(tex.value,/\\begin\{tabular\}/);
  const exported = JSON.parse(json.value);
  assert.equal(exported.experiments.length,2);
  const b = exported.experiments.find(e => e.name === 'B');
  assert.deepEqual(b.summary.map(m => m.sourceTag),['test/acc','fit/loss']);
  assert.equal(b.summary[0].delta,5);
  assert.ok(Math.abs(b.summary[0].sd-Math.SQRT2) < 1e-8);
  assert.equal(b.runs.length,2);
  const db = await page.evaluate(() => window.database);
  assert.equal(db.index.views.length,2);
  assert.ok(!JSON.stringify(db).includes('DO_NOT_STORE'));
  assert.deepEqual(await page.evaluate(() => window.failures),[]);
  await open(db);
  await click('已存视图');
  await by('打开视图',modal).last().click();
  await page.getByRole('heading',{name:'性能'}).waitFor();
  assert.equal(await page.locator('.expGraphs .chart').count(),2);
  assert.equal(await page.getByLabel('统计方式').inputValue(),'tail');
  await click('排查 · 1');
  await page.getByRole('heading',{name:'排查'}).waitFor();
  assert.equal(await page.locator('.expGraphs .chart').count(),1);
  assert.match(await page.locator('body').innerText(),/排查的笔记/);
  assert.deepEqual(await page.evaluate(() => window.failures),[]);
  await click('管理视图');
  await by('移除',modal).first().click();
  await click('移除',modal);
  await click('关闭',modal);
  assert.equal(await by('排查 · 1').count(),0);
  await open(null);
  await click('分析',page.locator('.expTabs').locator('..'));
  await click('＋ 新建视图');
  await modal.getByPlaceholder('图表指标名称').fill('训练得分');
  await select('A 的原始指标','eval/accuracy');
  await click('应用指标组',modal);
  await click('保存视图');
  await click('归档到本机',modal);
  await click('保存到本机',modal);
  await modal.getByPlaceholder('视图名称').fill('实时转存');
  await page.evaluate(() => { window.blocked = true; });
  await click('保存',modal);
  await modal.getByRole('alert').waitFor();
  assert.match(await modal.innerText(), /本机空间不足/);
  assert.deepEqual(await page.evaluate(() => window.failures),['report:failed']);
  assert.equal(await page.evaluate(() => window.database.index.views.length),0);
  await page.evaluate(() => { window.blocked = false; });
  await click('保存',modal);
  await page.getByRole('heading',{name:'实时转存'}).waitFor();
  const live = await page.evaluate(() => window.database.index);
  assert.equal(live.views[0].tracks[0].title,'训练得分');
  assert.deepEqual(live.views[0].tracks[0].links,[[live.items[0].id,'eval/accuracy']]);
  assert.equal(live.views[0].base,live.items[0].id);
  const separated = await page.evaluate(() => window.database);
  const archived = separated[live.items[0].file];
  const [,values] = archived.runs[1].lines.find(([tag]) => tag === 'eval/accuracy');
  for (const sample of values) sample[0] += 12;
  await open(separated);
  await page.getByText('train@192.0.2.10:22',{exact:true}).first().waitFor();
  await click('已存视图');
  await click('打开视图',modal);
  await page.getByText('各次运行没有共同覆盖的 Step，仅统计所选位置可用的数据。').waitFor();
  await page.getByText('对齐设置与统计说明').click();
  assert.equal(await by('共同末步').isDisabled(),true);
  assert.ok(!(await page.locator('.expRank').first().innerText()).includes('±'));
  assert.deepEqual(errors,[]);
  console.log('PASS mobile experiment selection, tag mapping, SD, export, compact layout and offline views');
}

(async () => {
  const browser = await chromium.launch({channel:process.argv[2],headless:true});
  try { await smoke(browser); } finally { await browser.close(); }
})().catch(error => { console.error(error);process.exitCode=1; });
