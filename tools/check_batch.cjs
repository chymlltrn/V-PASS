const {chromium}=require("playwright"),fs=require("node:fs"),assert=require("node:assert/strict");
(async()=>{
const base=process.argv[2],errors=[];assert.match(base,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch({headless:true,channel:'msedge',args:['--disable-background-networking']});
const ctx=await browser.newContext({viewport:{width:1440,height:1000},acceptDownloads:true});
const pg=await ctx.newPage();pg.setDefaultTimeout(15000);
pg.on('pageerror',err=>errors.push(err.message));
pg.on('dialog',d=>d.accept());
await pg.route('**/*',r=>r.request().url().startsWith(base)||r.request().url().startsWith('blob:')?r.continue():r.abort());
const ready=()=>pg.waitForFunction(()=>!busy,null,{timeout:60000});
const click=async sel=>{await pg.click(sel);await ready()};
const role=async value=>{await pg.selectOption('#role',value);await ready()};
try{
 await pg.goto(base+'batch#v=VAX_FLU%2CVAX_ROTA&o=OUT_MACE%2COUT_INTUSS');
 await ready();await click('#dismiss');
 assert.equal(await pg.locator('#preview td').count(),4);
 await click('#autoPlan');assert.equal(await pg.locator('#preview td').count(),21);
 await pg.fill('#pairText','流感疫苗、轮状病毒疫苗 × 心脑血管、肠套叠');await click('#readPairs');
 assert.equal(await pg.locator('#preview td').count(),4);
 await click('#submitBatch');assert.equal(await pg.locator('#batchRows .PROTOCOL_REVIEW').count(),4);
 await role('reviewer');await click('[data-gate=approve]');
 await pg.waitForFunction(()=>document.querySelectorAll('#batchRows .RESULT_REVIEW').length===2,null,{timeout:70000});
 assert.equal(await pg.locator('#batchRows .BLOCKED').count(),2);
 await click('#openBoard');assert.equal(await pg.locator('[data-row]').count(),0);
 await click('#openBatch');await role('signer');await click('[data-gate=sign]');
 assert.equal(await pg.locator('#batchRows .SIGNED').count(),2);
 await pg.screenshot({path:'validation/batch_live.png',animations:'disabled'});
 await click('#batchBoard');assert.equal(await pg.locator('[data-pair]').count(),2);
 assert.equal(await pg.locator('#heat .absent').count(),2);
 await pg.locator('[data-pair]').first().click();assert.match(await pg.innerText('#detail'),/Holm/);
 const [dl]=await Promise.all([pg.waitForEvent('download'),click('#downloadBoard')]);
 const body=fs.readFileSync(await dl.path(),'utf8');assert.match(body,/预设 4 项主检验，其中 2 项可估计/);
 await click('#drill');await click('#verify');assert.match(await pg.innerText('#msg'),/重算一致/);
 assert.deepEqual(errors,[]);
 const checks={scope:'temporary synthetic data',planned:4,blocked:2,signed:2,report:'Holm + replay OK',errors};
 fs.writeFileSync('validation/batch_browser.json',JSON.stringify(checks,null,2));console.log(checks)
}catch(err){console.error(errors,(await pg.locator('body').innerText()).slice(0,1300));throw err}
finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1})
