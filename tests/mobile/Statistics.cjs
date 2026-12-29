// Offline mobile statistics regression test. Run with node Statistics.cjs chrome.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const html = fs.readFileSync(path.join(__dirname, '../../src/mobile/shared/workbench.html'), 'utf8');

function launch(){
  const db=window.db={index:{version:1,revision:1,items:[],views:[]}};
  window.files=[];window.errors=[];
  for(let i=0;i<3;i++){
    const model=['MAPPO','HAPPO','LatentSkills'][i],file='r'+String(i).repeat(24);
    const item={id:'g'+i,file,name:model,runs:[],metrics:2,weights:[],bytes:20000,
      host:'Atlas '+(i+1),path:'/experiments/'+model,ssh:'train@192.0.2.'+(i+1),note:'',saved:1699990000000};
    db.index.items.push(item);
    const runs=[];
    for(const task of ['3m','8m','2s3z','3s5z','5v5','10v10'])
      for(const lr of ['1e-4','3e-4'])
        for(const seed of [17,42]){
          const name=[task,lr,seed].join('_');
          const params={model,task,lr,seed,benchmark:task.includes('v')?'SMACv2':'SMAC',env:task.includes('s')?'Protoss':'Terran'};
          const base=(i*2+task.length*3+(lr==='1e-4'?1:0)+seed%3);
          const line=Array.from({length:11},(_,j)=>[20000*j,Math.round(10000*(.82-.41*Math.exp(-j/2)+base/200+.015*Math.sin(j+base)))/10000]);
          if(name==='3m_1e-4_17'&&!i)line.splice(6,5,...[.88417,.91048,.88857,.90589,.89085].map((v,j)=>[(6+j)*20000,v]));
          const lines=[['eval/win_rate',line],['train/loss',[[1,0],[2,2],[3,4]]]];
          if(i===2&&name==='8m_3e-4_17')lines.shift();
          runs.push({name,lines,params:Object.entries(params)});item.runs.push(name);
        }
    db[file]={version:1,runs,resources:[],configs:[],sampled:i===2};
  }
  window.Handset={postMessage(raw){
    const {id,kind,action,payload}=JSON.parse(raw);
    const arg=JSON.parse(payload);
    const reply=value=>queueMicrotask(()=>RA.receive(id,JSON.stringify(value),''));
    if(kind!=='library'||!id){window.errors.push(kind+' '+action);return}
    if(action==='read')return reply(db[arg.key]);
    if(action==='write'){db[arg.key]=JSON.parse(arg.value);return reply(true)}
    if(action==='export'){window.files.push(arg);return reply(true)}
    window.errors.push(action);
  }};
  RA.start('archive','Atlas','','[]','{}','fixture','true','train','192.0.2.1','22');
}
async function run(browser){
  const page=await browser.newPage({isMobile:true,hasTouch:true,viewport:{width:389,height:788}});
  page.setDefaultTimeout(4000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const modal=page.getByRole('dialog').last();
  const by=(name,ctx=page)=>ctx.getByRole('button',{name,exact:true});
  const tap=(name,ctx=page)=>by(name,ctx).tap();
  const input=(name)=>modal.getByLabel(name,{exact:true});
  const shot=async key=>{
    const ok=await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth&&[...document.querySelectorAll('.dialog')].every(x=>x.scrollWidth<=x.clientWidth+1));
    assert.equal(ok,true,key+' overflow');
    if(process.env.RA_MOBILE_SHOTS)await page.screenshot({path:path.join(process.env.RA_MOBILE_SHOTS,key+'.png')});
  };
  await page.setContent(html);
  await page.evaluate(launch);
  for(const m of ['MAPPO','HAPPO','LatentSkills'])await page.getByLabel('选择实验 '+m).check();
  await tap('指标统计');
  const cell=page.locator('.pivotCell').first();
  await cell.waitFor();
  assert.equal(await page.locator('.pivotCell').count(),36);
  assert.equal(await page.locator('.pivotCell.missing').count(),1);
  await page.getByText(/仅使用.*采样/).waitFor();
  await tap('曲线统计');
  await input('取值范围').selectOption('step');
  await input('起始 Step').fill('120000');
  await input('结束 Step').fill('200000');
  await input('显示单位').selectOption('100');
  await input('小数位').selectOption('2');
  await shot('phone-config');
  await tap('应用',modal);
  assert.match(await cell.innerText(),/89.60/);
  assert.match(await cell.innerText(),/1.32/);
  await shot('phone');
  await cell.tap();
  await modal.getByText(/3m_1e-4_17/).first().waitFor();
  await modal.getByText(/5 \/ 11/).waitFor();
  await shot('phone-trace');
  await tap('关闭',modal);
  await tap('保存方案');
  await input('表格名称').fill('模型表现对比');
  await tap('保存',modal);
  await page.waitForFunction(()=>window.db.index.tables?.length===1);
  await tap('字段布局');
  await tap('随机种子',modal);
  await input('字段位置').selectOption('');
  await tap('应用',modal);
  await tap('完成',modal);
  await page.locator('.pivotCell.conflict').first().tap();
  await by('使用这条曲线',modal).first().tap();
  assert.equal(await page.locator('.pivotCell.pinned').count(),1);
  await tap('撤销');
  await tap('撤销');
  assert.equal(await page.locator('.pivotCell.conflict').count(),0);
  await tap('表格方案');
  await tap('打开',modal);
  await page.setViewportSize({width:1112,height:760});
  await page.evaluate(()=>window.scrollTo(0,0));
  await shot('tablet');
  await tap('导出');
  await tap('统计明细',modal);
  await tap('保存文件',modal);
  const [file]=await page.evaluate(()=>window.files);
  assert.match(file.name,/\.csv$/);
  assert.match(file.value,/3m_1e-4_17/);
  assert.match(file.value,/89\.599/);
  assert.match(file.value,/missing/);
  await tap('曲线统计');
  await tap('复制区间',modal);
  await input('起始 Step').fill('0');
  await input('结束 Step').fill('100000');
  await tap('应用',modal);
  assert.equal(await page.locator('.pivotCell').count(),72);
  await tap('交换行列');
  assert.equal(await page.locator('.pivotCell').count(),72);
  await page.setViewportSize({width:316,height:402});
  await shot('compact');
  assert.ok((await cell.boundingBox()).y<350,'a small landscape window should still show data');
  await tap('展开工具');
  await tap('收起工具');
  await tap('字段布局');
  await shot('mobile-fields');
  await tap('完成',modal);
  await page.emulateMedia({colorScheme:'dark'});
  await page.setViewportSize({width:420,height:845});
  await shot('phone-dark');
  await tap('实验库');
  await tap('指标统计');
  await tap('表格方案');
  await tap('打开',modal);
  await cell.waitFor();
  await tap('曲线统计');
  await input('取值范围').selectOption('last');
  await input('末尾点数').fill('1');
  await tap('应用',modal);
  assert.match(await cell.innerText(),/89\.08|89\.09/);
  assert.match(await cell.innerText(),/—/);
  await tap('字段布局');
  await tap('编辑运行维度',modal);
  await input('字段名称').fill('Module');
  await input('制表取值').fill('Enabled');
  await modal.getByRole('checkbox').first().check();
  await tap('应用',modal);
  await tap('Module',modal);
  await tap('应用',modal);
  await tap('完成',modal);
  assert.match(await page.locator('.pivotSide').first().textContent(),/Module/);
  await tap('表格方案');
  await tap('打开',modal);
  await tap('导出');
  await tap('原始曲线',modal);
  await tap('保存文件',modal);
  assert.match((await page.evaluate(()=>window.files.at(-1))).value,/^\uFEFF"archive_id"/);
  await cell.waitFor();
  assert.deepEqual(await page.evaluate(()=>window.errors),[]);
  assert.deepEqual(errors,[]);
  console.log('PASS mobile pivot: filtering, provenance, pin, undo, multi-range, save, reload, CSV, responsive layout');
}
(async()=>{
  const browser=await chromium.launch({channel:process.argv[2],headless:true});
  try{await run(browser)}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
