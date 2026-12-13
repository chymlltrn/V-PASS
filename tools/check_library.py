"""Check local coverage and field lookups. Save only metadata and fixture results, never page bodies."""
from contextlib import closing
from pathlib import Path
import json,hashlib,sys,collections
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vpass.library.search import BASE,search,status,dictionary,connect,page
from vpass.agent.plan import env,ROUTES,references
from vpass.mcp.server import VPassMCPServer

def verify():
    status_all=status()
    books=status_all['books']
    coverage=json.loads((BASE/'coverage.json').read_text('utf8'))
    tests={}
    with closing(connect(BASE/'books.sqlite')) as c:
        n,chars,short=c.execute('select count(*),sum(length(body)),sum(length(body)<80) from pages').fetchone()
        for row in coverage['books']:
            h=hashlib.sha256()
            for pg,body in c.execute('select page,body from pages where doc=? order by page',(row['doc'],)):
                h.update((str(pg)+'\0'+body+'\0').encode('utf8'))
            assert h.hexdigest()==row['content_sha256']
        assert len(books)==13 and n==5290
    for q in ('人时','混杂','生存分析','病例对照研究','队列研究','重复测量','配对','删失','比例风险','广义估计方程','OR','RR','HR','敏感性分析','糖尿病','随机化'):
        hits=search(q)
        assert hits and any(x['exact'] for x in hits),q
        tests[q]=[h['doc']+':'+str(h['page']) for h in hits[:3]]
    for d in ROUTES:
        refs=references(d)
        assert refs and all(page(b['doc'],b['page'])['sha']==b['sha'] for b in refs)
    for row in status_all['sources']:
        db=row['db']
        key='subject_id' if db in ('mimic','inspire') else 'patientunitstayid' if db=='eicu' else '年龄'
        hits=dictionary(key,db)
        assert hits and all(h['db']==db for h in hits),db
    m=VPassMCPServer().handle_jsonrpc(dict(id=1,method='tools/call',params={'name':'locate_method','arguments':{'query':'人时'}}))
    assert 'snippet' not in str(m) and 'page' in str(m)
    rec=dict(environment=env(),source_files=coverage['files'],unique_sources=len(books),pages=n,characters=chars,under80=short,by_method=dict(sum([collections.Counter(b['mode']) for b in coverage['books']],collections.Counter())),terms=tests,dictionary_sources=status_all['sources'],fields=sum(b['n'] for b in status_all['sources']))
    (ROOT/'validation/library.json').write_text(json.dumps(rec,ensure_ascii=False,indent=2),encoding='utf8')
    print('Index verified',n,chars,short,len(tests),rec['fields'])
if __name__=='__main__':verify()
