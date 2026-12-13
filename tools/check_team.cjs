/* Local, isolated development site test. Run via tools/check_team.py. */
const {chromium}=require("playwright"),assert=require("node:assert/strict"),crypto=require("node:crypto"),path=require("node:path");
(async()=>{
 const base=process.argv[2],failures=[];
 assert.match(base,/^http:\/\/127\.0\.0\.1:\d+\/$/);
 const browser=await chromium.launch({headless:true,channel:"msedge",args:["--disable-background-networking"]});
 try{
 const ctx=await browser.newContext({viewport:{width:1380,height:950},acceptDownloads:true});
 await ctx.route("**/*",r=>{const s=r.request().url();if(s.startsWith('blob:')||s.startsWith(base))return r.continue();failures.push('external request');return r.abort()});
 const page=await ctx.newPage(); page.setDefaultTimeout(10000);
 page.on('pageerror',e=>failures.push(e.message));
 page.on('dialog',d=>d.accept());
 const snap=n=>process.env.VPASS_SCREENSHOTS?page.screenshot({path:path.join(process.env.VPASS_SCREENSHOTS,"team-"+n+".png")}):null;
 await page.goto(base+'team');await page.waitForSelector('#pin');
 await snap("login");
 await page.fill('#name','user_test');await page.fill('#pin',process.env.VPASS_SETUP);
 await page.fill('#password',crypto.randomBytes(22).toString('hex'));await page.click('#sign');
 await page.waitForSelector('#manage');await page.click('#manage');await page.waitForSelector('#members strong');
 await page.click('#closeAccounts');
 async function upload(k,id,title,name,text){
   await page.selectOption('#kind',k);
   await page.fill('#number',id);await page.fill('#title',title);
   await page.setInputFiles('#uploadFile',{name,mimeType:'text/plain',buffer:Buffer.from(text)});
   await page.check('#ok');await page.click('#publish');
   await page.getByText(id+' v1 已发布。',{exact:true}).waitFor();
 }
 await upload('KB','KB-0001','队列研究的混杂控制（合成示例）','sample.md','混杂控制与队列研究');
 await upload('DD','DD-0001','随访字段示例','sample.csv','variable,label,kind,missing\nfollowup,随访时间,float,99\n');
 const csv='id,x,y\n'+Array.from({length:150},(_,i)=>i+','+i%2+','+(i%3===0?1:0)).join('\n');
 await upload('DS','DS-0001','合成随访队列','sample.csv',csv);
 await page.waitForSelector('#list strong');await page.locator('#list button').first().click();
 await page.waitForSelector('#history code');await page.click('#close');
 await snap("desk");
 await page.locator('#list button').filter({hasText:'编辑'}).first().click();
 await page.fill('#editText','混杂控制与队列研究修订');await page.click('#editForm button.full');
 await page.getByText('KB-0001 v2 已发布。',{exact:true}).waitFor();
 await page.setViewportSize({width:390,height:800});assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));await snap("mobile");
 await page.setViewportSize({width:1380,height:950});
 await page.click('a[href="/lab"]');await page.waitForSelector('#role');
 await page.click('button[data-tab="books"]');await page.fill('#query','混杂控制');await page.click('#search');
 await page.getByText('混杂控制与队列研究修订',{exact:true}).waitFor();
 await page.click('button[data-tab="study"]');await page.click('#teamRefresh');
 await page.selectOption('#teamVersion','0');await page.click('#teamUse');await page.waitForSelector('#mapping');
 assert.match(await page.innerText('#counts'),/150/);
 await page.selectOption('#role','reviewer');await page.waitForSelector('#input',{state:'hidden'});
 await page.goto(base);await page.waitForSelector('#role');
 if(await page.isVisible('#dismiss'))await page.click('#dismiss');
 await page.click('#teamRefresh');await page.selectOption('#teamVersion','0');
 await page.selectOption('#role','signer');await page.waitForSelector('#upload',{state:'hidden'});
 await page.click('a[href="/team#exit"]');await page.waitForSelector('#signin');
 assert.deepEqual(failures,[]);
 console.log("Desktop, phone, login, publishing, KB, versioned data, role switch and logout OK");
 }catch(e){console.error(failures);throw e}finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
