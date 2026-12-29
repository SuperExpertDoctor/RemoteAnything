// End-to-end checks against the same bundled workbench on mobile and tablet.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const html=fs.readFileSync(path.join(__dirname,'../../src/mobile/shared/workbench.html'),'utf8');
function launch(storage){
  const local=!!storage;
  const records=window.records=storage||{};
  window.calls=[];window.notices=[];window.tick=0;window.empty=false;
  const pid={pid:31582,start:1073,uid:501,boot:'launch',name:'python3',writer:true};
  window.Handset={postMessage(raw){
    const {id,kind,action,payload,label}=JSON.parse(raw),req=JSON.parse(payload);
    const reply=obj=>queueMicrotask(()=>RA.receive(id,JSON.stringify(obj),''));
    if(!id){window.notices.push(label);return}
    if(kind==='library'){
      if(action==='read')return reply(records[req.key]||null);
      if(action==='write'){records[req.key]=JSON.parse(req.value);return reply(true)}
      if(action==='files'||action==='resources')return reply([]);
      if(action==='delete')return reply(true);
    }
    window.calls.push(action);
    if(local)throw Error('unexpected SSH request');
    if(kind==='events'){
      const points={};
      if(!window.empty)for(const [r,offset] of [['seed_42',0],['seed_17',.1]]){
        const xs=Array.from({length:84},(_,i)=>[i*20+12000,1735488000+i*6,.78*Math.exp(-i/32)+.02*Math.cos(i/2)+offset+.18]);
        points[r]={'train/loss':xs,'eval/success_rate':xs.map(([s,t,v])=>[s,t,1-v])};
      }
      return reply({runs:['seed_42','seed_17'],files:2,points,rich:[],state:{},resets:window.empty?['seed_17']:[],purges:{}});
    }
    if(kind==='artifacts'){
      if(action==='processes')return reply({rows:req.run==='seed_17'?[]:[pid]});
      if(action==='browse')return reply({path:'/data/GeoOPSD',rows:[['events.out.tfevents.abc',false,24576],['train.log',false,4096],['config.json',false,342]]});
      if(action==='observe'){
        const i=++window.tick;
        return reply({time:1735488430+i*6,sample:{hz:100,monotonic:i*6,
          rows:req.items.map(p=>window.gone?{pid:p.pid,state:'replaced'}:{...p,state:'alive',ticks:i*872,rss:10000+110*i+300*Math.sin(i),gpu:{4:[46899,49152]}})},
          log:req.log?{cursor:{pos:i},text:'[INFO] Step '+(13400+20*i)+'   loss='+(2/(i+1)).toFixed(4)+'\n  lr=0.0003  ·  训练中\n'}:null,
          config:req.config?{fields:{batch_size:32,seed:42,optimizer:'AdamW',api_key:'DO_NOT_SAVE',learning_rate:i>4?.0003:.001}}:null});
      }
    }
    throw Error('unexpected request '+kind+' '+action);
  }};
  RA.start(local?'archive':'training','Atlas',local?'':'/data/GeoOPSD/tf-logs','[]','{}','device','true','train','192.0.2.10','22');
}
async function check(browser){
  const page=await browser.newPage({viewport:{width:390,height:844},isMobile:true,hasTouch:true});
  page.setDefaultTimeout(4000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const button=(name,root=page)=>root.getByRole('button',{name,exact:true});
  const click=(name,root)=>button(name,root).click();
  const popup=page.getByRole('dialog').last();
  const open=async db=>{await page.goto('about:blank');await page.setContent(html);await page.evaluate(launch,db)};
  const screen=async(name)=>{
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.waitForTimeout(95);
    const dims=await page.evaluate(()=>[document.documentElement,...document.querySelectorAll('.dialog,.expTabs,.watchBar')].map(e=>[e.scrollWidth,e.clientWidth]));
    assert.ok(dims.every(([a,b])=>a<=b+1),name+': '+JSON.stringify(dims));
    if(process.env.RA_MOBILE_SHOTS)await page.screenshot({path:path.join(process.env.RA_MOBILE_SHOTS,name+'.png')});
  };
  await open(null);
  await page.getByText('当前已选 2 次运行').waitFor();
  await click('训练监控');
  await page.getByText('监控中',{exact:true}).waitFor();
  await screen('phone-metric');
  await click('监控配置');
  await click('选择日志',popup);
  await popup.getByRole('button',{name:/train.log/}).click();
  await click('选择配置',popup);
  await popup.getByRole('button',{name:/config.json/}).click();
  await popup.getByLabel('持续超限（秒）').fill('5');
  await screen('phone-config');
  await click('应用监控配置',popup);
  for(let i=0;i<8;i++)await click('刷新监控');
  await click('日志');await page.getByText(/训练中/).first().waitFor();
  await screen('phone-log');
  await click('暂停跟随');
  const frozen=await page.locator('.watchText').textContent();
  await click('刷新监控');
  assert.equal(await page.locator('.watchText').textContent(),frozen);
  await click('恢复跟随');
  await click('健康 1');
  await page.getByText('GPU 4 显存超限',{exact:true}).click();
  await click('标记已复核',popup);
  await click('版本 v2');await popup.getByText('learning_rate').waitFor();await click('关闭',popup);
  assert.equal(await page.evaluate(()=>notices.filter(t=>t.includes('显存超限')).length),1);
  await page.setViewportSize({width:1120,height:810});
  await screen('tablet-watch');
  await page.setViewportSize({width:360,height:760});
  await click('资源');await screen('phone-resource');
  await click('归档本次运行');
  await click('保存到本机',popup);
  await page.getByText('本次运行已归档').waitFor();
  const snapshot=await page.evaluate(()=>records);
  assert.doesNotMatch(JSON.stringify(snapshot),/训练中|DO_NOT_SAVE/);
  await click('归档本次运行');
  await popup.getByPlaceholder('实验名称').fill('GeoOPSD 训练记录');
  await popup.getByText(/保存已读日志尾部/).click();
  await click('保存到本机',popup);await click('保存片段',popup);
  await page.waitForFunction(()=>records.index.items.length===2);
  const store=await page.evaluate(()=>records);
  assert.match(JSON.stringify(store),/训练中/);
  await page.getByLabel('选择运行').selectOption('seed_17');
  await page.getByText(/关联写入事件/).waitFor();
  await click('日志');await page.getByText(/选定 .log/).waitFor();
  await page.evaluate(()=>{RA.active(false);window.empty=true;RA.active(true)});
  await click('刷新监控');await click('指标');
  await page.getByText(/等待第一个标量/).waitFor();
  await page.getByLabel('选择运行').selectOption('seed_42');
  await page.evaluate(()=>window.gone=true);
  await click('刷新监控');await click('刷新监控');
  await click('健康 1');await page.getByText('关联进程已退出',{exact:true}).waitFor();
  await open(store);
  await button('复查看板').first().click();
  await click('运行回放');await click('日志');await page.getByText(/训练中/).first().waitFor();
  await screen('phone-offline');
  assert.deepEqual(await page.evaluate(()=>calls),[]);
  assert.deepEqual(errors,[]);
  await page.close();
  console.log('PASS mobile run selection, log cursor, process and exit, versions, alerts, private and offline archives');
}
(async()=>{
  const browser=await chromium.launch({channel:process.argv[2],headless:true});
  try{await check(browser)}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});