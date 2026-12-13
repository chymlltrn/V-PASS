const {chromium}=require("playwright"),fs=require("node:fs"),assert=require("node:assert/strict"),url=require("node:url"),path=require("node:path");
(async()=>{
const browser=await chromium.launch({channel:"msedge",headless:true,args:["--disable-background-networking"]});
try{
const issues=[],cases=[];
for(const width of [1440,390]){
 const ctx=await browser.newContext({viewport:{width,height:width>600?1090:844},acceptDownloads:true});
 const pg=await ctx.newPage();
 pg.setDefaultTimeout(5500);pg.on("pageerror",e=>issues.push(e.message));
 await pg.route('**/*',r=>r.request().url().startsWith('file:')||r.request().url().startsWith('blob:')?r.continue():r.abort());
 const snap=async name=>pg.screenshot({path:'validation/'+name+'.png',animations:'disabled'});
 const check=async n=>{
  const info=await pg.evaluate(()=>{
   const a=anchor.getBoundingClientRect(),b=$('light').getBoundingClientRect(),c=$('tip').getBoundingClientRect();
   const overlap=(p,q)=>Math.max(0,Math.min(p.right,q.right)-Math.max(p.left,q.left))*Math.max(0,Math.min(p.bottom,q.bottom)-Math.max(p.top,q.top));
   return {ok:overlap(a,b)>0.84*Math.min(a.width*a.height,b.width*b.height)&&overlap(b,c)===0&&c.left>=0&&c.top>=0&&c.bottom<=innerHeight&&c.right<=innerWidth&&b.bottom<=innerHeight,step:$('stepCount').textContent,target:anchor.id||anchor.tagName,hole:b,tip:c}
  });if(!info.ok)console.log(info);assert.ok(info.ok);assert.match(info.step,new RegExp('^'+n+' / '));
 };
 for(const f of ["index","dashboard","batch"]){
  await pg.goto(url.pathToFileURL(path.resolve(f+'.html')).href);
  await pg.waitForFunction(()=>!busy);
  if(!await pg.isVisible('#guide'))await pg.click('#help');
  await pg.waitForTimeout(200);await check(1);
  if(width===1440&&f==='index')await snap('static');
  await pg.click('#next');await check(2);await pg.click('#prev');await check(1);
  for(let i=2;i<=5;i++){
    await pg.click('#next');await check(i);
    if(width===390&&i===3&&f==='index')await snap('tour_mobile');
  }
  await pg.keyboard.press('Enter');assert.ok(!await pg.isVisible('#guide'));
  await pg.click('#help');await pg.keyboard.press('Escape');assert.ok(!await pg.isVisible('#guide'));
  await pg.reload();await pg.waitForFunction(()=>!busy);assert.ok(!await pg.isVisible('#guide'));
  assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  cases.push(f+' '+width);
  if(f==='dashboard'){
    if(width===1440)await snap('matrix');
    assert.equal(await pg.locator('[data-pair]').count(),7);
    await pg.click('#heat .multi');assert.equal(await pg.locator('[data-version]').count(),5);
    await pg.click('#vLine [data-value="轮状病毒疫苗"]');
    assert.equal(await pg.locator('.estimate').count(),2);
    await pg.click('#oLine [data-value="肠套叠编码"]');assert.equal(await pg.locator('.estimate').count(),1);
    assert.match(await pg.innerText('#detail'),/Holm/);
  }
  if(f==='batch'){
    assert.equal(await pg.locator('#preview td').count(),21);
    if(width===1440)await snap('batch');
    await pg.click('[data-key="VAX_HBV"]');assert.equal(await pg.locator('#preview td').count(),14);
    await pg.fill('#pairText','流感疫苗、轮状病毒疫苗 × 肠套叠、惊厥');await pg.click('#readPairs');
    assert.equal(await pg.locator('#preview td').count(),4);
    await pg.fill('#pairText','流感疫苗 × 全部疾病');await pg.click('#readPairs');assert.equal(await pg.locator('#preview td').count(),7);
    await pg.fill('#pairText','流感疫苗 × 未收录项');await pg.click('#readPairs');assert.ok(await pg.isDisabled('#submitBatch'));
    await pg.click('#close');await pg.click('#autoPlan');await pg.click('#submitBatch');
    assert.equal(await pg.locator('#batchRows .BLOCKED').count(),16);assert.equal(await pg.locator('#batchRows .SIGNED').count(),5);
    assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if(width===1440)await snap('batch_review');
    await pg.locator('[data-inspect]').first().click();assert.ok(await pg.isVisible('#result'));
  }
 }
 await ctx.close()
}
assert.deepEqual(issues,[]);fs.writeFileSync('validation/tour.json',JSON.stringify({cases,issues,steps:30},null,2));console.log(cases)
}finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
