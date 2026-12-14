/* Synthetic-only acceptance run against a disposable loopback server. */
const {chromium}=require('playwright'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),url=require('node:url');
(async()=>{
 const base=process.argv[2];
 assert.match(base,/^http:\/\/127\.0\.0\.1:\d+\/$/);
 const browser=await chromium.launch({headless:true,channel:'msedge',args:['--disable-background-networking','--no-first-run']});
 const ctx=await browser.newContext({viewport:{width:1320,height:960},acceptDownloads:true});
 const pg=await ctx.newPage(),failures=[],record={};
 pg.on('pageerror',err=>failures.push(String(err)));
 pg.on('dialog',dialog=>dialog.accept());
 await ctx.route('**/*',route=>{
  const r=route.request().url();
  if(r.startsWith(base)||r.startsWith('file:')||r.startsWith('blob:'))return route.continue();
  failures.push('unexpected remote request');return route.abort();
 });
 const ready=()=>pg.waitForFunction(()=>!document.body.classList.contains("wait"));
 const shots=async name=>pg.screenshot({animations:'disabled',path:'validation/'+name+'.png'});
 const click=async q=>{await pg.click(q);await ready()};
 try{
   await pg.goto(url.pathToFileURL(path.resolve('index.html')).href);
   await ready();assert.equal(await pg.locator('#samples button').count(),11);
   assert.equal(await pg.locator('#tourDots i').count(),5);assert.ok(await pg.isVisible('#guide'));
   await shots("static");await click('#dismiss');await pg.reload();await ready();assert.ok(!await pg.isVisible('#guide'));
   await click('#help');assert.ok(await pg.isVisible('#guide'));await click('#dismiss');
   const initial=pg.url();

   await click('[data-i="1"]');
   assert.match(await pg.innerText('#result'),/8\.308|轮状病毒/);
   await click('[data-i="2"]');assert.match(await pg.innerText('#result'),/HPV/);
   const [sample]=await Promise.all([pg.waitForEvent('download'),click('[data-doc="combined"]')]);
   assert.match(fs.readFileSync(await sample.path(),'utf8'),/模拟数据/);
   await pg.setViewportSize({width:390,height:844});
   assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   assert.equal(pg.url(),initial);assert.match(sample.suggestedFilename(),/HPV.*分析报告/);
   const body=fs.readFileSync(await sample.path(),'utf8');
   for(const id of ['decision','cdc','technical'])assert.ok(body.includes('id="'+id+'"'));
   await click('#openBoard');assert.equal(await pg.locator('[data-row]').count(),20);
   assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   await pg.click('#advanced summary');await pg.selectOption('#by-exposure',{label:'流感疫苗'});
   assert.equal(await pg.locator('[data-row]').count(),7);
   await pg.setViewportSize({width:1320,height:1110});await pg.evaluate(()=>window.scrollTo(0,0));
   await shots("overview");await click('#versions');
   assert.equal(await pg.locator('[data-row]').count(),5);
   assert.equal(await pg.locator('[data-version]').count(),5);await pg.locator('#boardArea').evaluate(el=>el.scrollIntoView());await shots('compare');
   await pg.locator('[data-version]').nth(1).click();assert.match(await pg.innerText('#detail'),/男性/);
   await pg.selectOption('#by-group',{label:'女性'});assert.equal(await pg.locator('[data-row]').count(),1);
   await click('.estimate');assert.match(await pg.innerText('#detail'),/女性/);
   const [report]=await Promise.all([pg.waitForEvent('download'),click('#downloadBoard')]);
   assert.match(report.suggestedFilename(),/流感疫苗.*分析报告/);assert.equal(pg.url(),initial);
   await click('#drill');assert.ok(await pg.isVisible('#result'));assert.match(await pg.innerText('#samples .on'),/女性/);
   assert.match(report.suggestedFilename(),/女性.*调整5项/);assert.match(fs.readFileSync(await report.path(),'utf8'),/女性 · 调整5项/);
   await click('#backToBoard');assert.equal(await pg.locator('[data-row]').count(),1);await click('#clear');await pg.selectOption('#by-adjust',{label:'生理性别'});
   assert.ok(await pg.locator('[data-row]').count()>0);assert.ok(await pg.locator('[data-row]').count()<20);
   await pg.goto(url.pathToFileURL(path.resolve('dashboard.html')).href);await ready();if(await pg.isVisible('#guide'))await click('#dismiss');
   assert.equal(await pg.locator('[data-row]:visible').count(),20);
   record.static='5 steps, persistence, 20 results, 7 flu rows, 5 same endpoint, sex & adjustment filter, drill-down, 390px, one HTML with 3 chapters, no navigation OK';

   await pg.setViewportSize({width:1320,height:960});
   await pg.goto(base);await ready();await click("#dismiss");
   assert.equal(await pg.locator('#ds option').count(),2);
   await pg.fill('#query','带状疱疹疫苗与急性肾损伤');await click('#plan');
   assert.ok(await pg.isDisabled('#submit'));
   await pg.fill('#query','流感疫苗与心脑血管事件');await click('#plan');
   assert.equal(await pg.inputValue('#vx'),'VAX_FLU');
   await pg.fill('#query','改为女性，65至80岁，优先疾控报告');await click('#follow');
   assert.equal(await pg.inputValue('#sex'),'2');assert.equal(await pg.inputValue('#max'),'80');
   await pg.reload();await ready();await click('#resume');
   assert.equal(await pg.inputValue('#min'),'65');assert.match(await pg.innerText('#hint'),/疾控报告/);
   await click('#forget');assert.ok(await pg.isHidden('#memory'));assert.ok(await pg.isDisabled('#submit'));
   record.memory='follow-up, restore across reload and forget verified';
   await pg.fill('#query','流感疫苗与心脑血管事件');await click('#plan');
   assert.ok(await pg.locator('#cov input:checked').count()>0);
   const sexField=pg.locator('#cov input[value="person.gender_source_value"]');
   await pg.selectOption('#sex','1');assert.ok(await sexField.isDisabled());assert.ok(!await sexField.isChecked());
   await pg.selectOption('#sex','ALL');assert.ok(await sexField.isChecked());assert.ok(await sexField.isEnabled());
   await click('#submit');
   assert.match(await pg.innerText('#result'),/待协议审核/);assert.equal(await pg.locator('#approve').count(),0);
   const role=async name=>{await pg.selectOption('#role',name);await ready()};
   await role('reviewer');await click('#approve');
   assert.match(await pg.innerText('#result'),/待结果复核/);
   assert.equal(await pg.locator('[data-doc]').count(),0);
   await click('#openBoard');assert.equal(await pg.locator('[data-row]').count(),0);await click('#openStudy');
   const observer=await ctx.newPage();observer.on('pageerror',err=>failures.push(String(err)));
   await observer.goto(base+'dashboard');await observer.waitForSelector('#figure .empty');
   assert.equal(await observer.locator('[data-row]').count(),0);
   await role('signer');await click('#approve');
   await observer.waitForSelector('[data-row]',{timeout:35000});
   assert.equal(await observer.locator('[data-row]').count(),1);
   assert.match(await observer.innerText('#detail'),/流感疫苗/);record.sync='separate viewer automatically updated after approval';
   await observer.goto(base+'samples/dashboard.html');await observer.waitForSelector('#figure .estimate');
   assert.equal(await observer.locator('[data-row]').count(),20);await observer.close();

   assert.equal(await pg.locator('[data-doc]').count(),1);
   await click('#verify');assert.match(await pg.innerText('#msg'),/重算一致/);
   await pg.evaluate(()=>window.scrollTo(0,0));await shots("local");
   const [dl]=await Promise.all([pg.waitForEvent('download'),click('[data-doc="combined"]')]);
   assert.match(fs.readFileSync(await dl.path(),'utf8'),/统计技术报告/);
   assert.equal(pg.url(),base);await click('#openBoard');assert.equal(await pg.locator('[data-row]').count(),1);
   await click('#drill');assert.equal(await pg.locator('[data-doc]').count(),1);
   await role('analyst');await pg.selectOption('#ds','ds_hpv_nip_pilot');await ready();
   assert.equal(await pg.locator('[data-doc]').count(),0);
   assert.equal(await pg.inputValue('#vx'),'');
   assert.doesNotMatch(await pg.innerText('#result'),/心肌梗死/);
   await pg.selectOption('#ds',{index:0});await ready();
   await pg.fill('#query','女性流感疫苗与心脑血管事件');await click('#plan');assert.ok(await sexField.isDisabled());assert.ok(!await sexField.isChecked());
   await click('#submit');await role('reviewer');await click('#approve');await role('signer');await click('#approve');
   await click('#openBoard');assert.equal(await pg.locator('[data-row]').count(),2);
   await pg.click('#advanced summary');await pg.selectOption('#by-group',{label:'女性'});assert.equal(await pg.locator('[data-row]').count(),1);assert.match(await pg.innerText('#detail'),/5 项/);
   await click('#openStudy');await role('analyst');
   await click('#dailyBox > summary');await pg.check('#dailyCheck');await click('#dailySend');
   await role('reviewer');await click('[data-daily="0"][data-act="yes"]');
   await role('signer');await click('[data-daily="0"][data-act="yes"]');
   const [daily]=await Promise.all([pg.waitForEvent('download'),click('[data-daily="0"][data-act="download"]')]);
   assert.match(fs.readFileSync(await daily.path(),'utf8'),/序贯目标试验模拟/);
   await click('#openBoard');await pg.selectOption('#by-group','');assert.equal(await pg.locator('[data-row]').count(),3);
   await pg.click('[data-row^="'+daily.suggestedFilename().slice(-13,-5)+'"]');
   await click('#drill');assert.ok(await pg.isVisible('#dailyList'));
   record.longitudinal='submit, review, sign and verified report OK';
   record.subgroup='automatic exclusion of constant sex, full second signing, female filter OK';
   assert.deepEqual(failures,[]);
   record.local='unsupported question, draft, review, sign, replay, report, dataset switch OK';
   record.unexpectedRequestsOrPageErrors=failures.length;
   fs.writeFileSync('validation/browser.json',JSON.stringify(record,null,2));console.log(record)
 }catch(err){
    console.error('Page issues',failures,await pg.locator('body').innerText().then(x=>x.slice(0,1000)));throw err
 }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1})
