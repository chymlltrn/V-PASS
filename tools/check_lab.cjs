const {chromium}=require("playwright"),assert=require("node:assert/strict"),fs=require("node:fs"),url=require("node:url"),path=require("node:path");
(async()=>{
const base=process.argv[2],failures=[],result={};assert.match(base,/^http:\/\/127\.0\.0\.1:\d+\/$/);
const browser=await chromium.launch({headless:true,channel:"msedge",args:["--disable-background-networking"]});
const ctx=await browser.newContext({viewport:{width:1312,height:960},acceptDownloads:true});
const pg=await ctx.newPage();
pg.on('pageerror',e=>failures.push(e.message));
await ctx.route("**/*",r=>{const s=r.request().url();if(s.startsWith('file:')||s.startsWith('blob:')||s.startsWith(base))return r.continue();failures.push('external request');return r.abort()});
const visit=f=>pg.goto(url.pathToFileURL(path.resolve(f)).href);
const ready=()=>pg.waitForFunction(()=>!busy);
const click=async q=>{await pg.click(q);await ready()};
try{
 await visit("index.html");await pg.click("#dismiss");await pg.click("#lab");await pg.waitForSelector(".cards");assert.equal(await pg.locator(".cards section").count(),9);
 await pg.screenshot({path:"validation/gallery.png"});
 const gallery=pg.url();
 const [saved]=await Promise.all([pg.waitForEvent("download"),pg.locator(".cards section a[download]").first().click()]);
 assert.equal(pg.url(),gallery);assert.match(saved.suggestedFilename(),/分析报告/);
 assert.match(fs.readFileSync(await saved.path(),'utf8'),/统计技术报告/);

 await pg.click('a[href*="检索"]');await pg.waitForSelector(".hit");
 await pg.fill("#q","人时");await pg.click("#go");
 assert.match(await pg.innerText("#body"),/人时/);
 await pg.selectOption("#book","3bc48e692a3c");await pg.fill("#pg","88");await pg.click("#seek");
 assert.match(await pg.locator('#original').getAttribute('href'),/page=88/);
 result.localReader='search and page OK';
 await pg.goto(base);await pg.waitForSelector("#lab");await pg.click("#dismiss");await pg.click("#lab");await pg.waitForSelector("#role");await ready();
 await click('[data-tab="books"]');await pg.waitForSelector("#list button");assert.match(await pg.innerText("#read"),/病例对照/);
 await click('[data-tab="fields"]');await pg.selectOption("#scope","mimic");await click("#search");assert.match(await pg.innerText("#dict"),/subject_id/);
 await click('[data-tab="study"]');await pg.fill("#question","每人年发生率比");await click("#recommend");assert.equal(await pg.inputValue("#design"),"rate");
 await click("#sample");await pg.check("#confirmed");await click("#submit");await pg.waitForSelector("#jobs button");
 const role=async value=>{await pg.selectOption("#role",value);await ready()};
 await role("reviewer");await click("#approve");await role("signer");await click("#approve");await click("#verify");assert.match(await pg.innerText("#notice"),/一致/);
 const [dl]=await Promise.all([pg.waitForEvent("download"),click('[data-download="report"]')]);
 assert.match(fs.readFileSync(await dl.path(),"utf8"),/IRR/);
 await pg.evaluate(()=>window.scrollTo(0,0));await pg.screenshot({path:"validation/lab.png"});
 await pg.goto(base+'dashboard');await pg.waitForSelector('.estimate');await click('.estimate');assert.match(await pg.innerText('#detail'),/IRR/);
 const [download]=await Promise.all([pg.waitForEvent('download'),click('#downloadBoard')]);
 assert.equal(pg.url(),base+'dashboard');assert.match(download.suggestedFilename(),/IRR/);
 await pg.goto(await pg.locator('#drillLab').evaluate(a=>a.href));await pg.waitForSelector('[data-download=report]');
 result.lab='search, PIG, recommend, review, sign, replay, export OK';
 await pg.setViewportSize({width:390,height:840});
 assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 let count=0;
 for(const f of fs.readdirSync('examples/methods').filter(x=>x.endsWith(".html"))){
   await visit('examples/methods/'+f);
   assert.equal(await pg.locator("script").count(),0);
   assert.ok(await pg.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),f);
   assert.match(await pg.innerText('body'),/合成数据/);count++;
 }
 result.reports=count;assert.equal(count,9);
 assert.deepEqual(failures,[]);result.errors=failures;
 fs.writeFileSync("validation/lab_browser.json",JSON.stringify(result,null,2));console.log(result)
} catch(e){console.error(failures,await pg.locator('#notice').count()?await pg.innerText('#notice'):'no notice');throw e}
finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
