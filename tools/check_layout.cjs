const {chromium}=require('playwright'),fs=require('node:fs'),assert=require('node:assert/strict'),path=require('node:path'),url=require('node:url');
(async()=>{
 const dest=process.argv[2]||'validation';fs.mkdirSync(dest,{recursive:true});
 const browser=await chromium.launch({headless:true,channel:'msedge',args:['--disable-background-networking']});
 try{
 const page=await browser.newPage({viewport:{width:1280,height:980}});
 const errors=[],files=[];
 page.on("pageerror",x=>errors.push(x.message));
 await page.route('**/*',r=>{
  if(r.request().url().startsWith('file:')||r.request().url().startsWith('blob:'))return r.continue();
  errors.push("remote");return r.abort()
 });
 const open=async f=>page.goto(url.pathToFileURL(path.resolve(f)).href);
 await open("index.html");
 await page.waitForSelector("#chain");await page.click("#dismiss");
 for(const i of [0,1,2]){
  await page.click('[data-i="'+i+'"]');
  assert.equal(await page.locator('#chain .vp-step').count(),i===0?7:6);
  await page.click('[data-step="3"]');
  assert.equal(await page.locator('#chain .vp-step:visible').count(),1);
  assert.match(await page.locator('#chain').innerText(),i===0?/有效样本量/:/条件二项/);
  await page.click('[data-step="0"]');
  if(i===0){
    await page.click('#jump');await page.waitForFunction(()=>document.getElementById('chain').getBoundingClientRect().top<100);
    await page.screenshot({path:path.join(dest,"steps.png")});
  }
 }
 for(const fn of fs.readdirSync('examples').filter(f=>f.endsWith('.html'))){
  await open(path.join("examples",fn));
  assert.equal(await page.locator('script').count(),0);
  assert.match(await page.locator('body').innerText(),/模拟数据/);
  assert.equal(await page.locator(".vp-step").count()>0,true);
  assert.equal(await page.locator(".chapters a").count(),3);
  for(const id of ["decision","cdc","technical"]){
   await page.click('.chapters a[href="#'+id+'"]');
   assert.equal(await page.locator('h2#'+id).count(),1);
  }
  await page.evaluate(()=>window.scrollTo(0,0));
  if(fn==='VAX_FLU_OUT_MACE_all.html'||fn==='VAX_ROTA_OUT_INTUSS_all.html'){
   await page.screenshot({path:path.join(dest,fn+'.png')});
  }
  await page.pdf({path:path.join(dest,fn+'.pdf'),format:"A4",printBackground:true,preferCSSPageSize:true});
  await page.setViewportSize({width:390,height:840});
  const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
  files.push({file:fn,overflow});
  await page.setViewportSize({width:1280,height:980});
 }
 console.log(files,errors);
 fs.writeFileSync(path.join(dest,"layout.json"),JSON.stringify({files,errors},null,2));
 assert.deepEqual(errors,[]);assert.ok(files.every(f=>f.overflow===0))
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
