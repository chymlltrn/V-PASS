// Parse the browser entry points without executing the embedded examples.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
for(const file of ['vpass/server/static/index.html','vpass/server/static/lab.html','docs/index.html','docs/dashboard.html','docs/batch.html']){
  const scripts=[...fs.readFileSync(file,'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)];
  assert.ok(scripts.length>0,file);
  new vm.Script(scripts.map(m=>m[1]).join('\n'),{filename:file});
  console.log('Parsed '+file);
}
