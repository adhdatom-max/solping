import sqlite3,json,pathlib,datetime,os,sys
root=pathlib.Path(sys.argv[1]).resolve(); dest=pathlib.Path(sys.argv[2]); dest.parent.mkdir(parents=True,exist_ok=True)
def rows(db,q,args=()):
 with sqlite3.connect((root/db).as_uri()+'?mode=ro',uri=True,timeout=10) as c:
  c.row_factory=sqlite3.Row
  return [dict(r) for r in c.execute(q,args)]
def count(db,table): return rows(db,'SELECT count(*) AS n FROM '+table)[0]['n']
pings=rows('pipeline.db','SELECT id,question,detected,delta,window FROM pings ORDER BY detected DESC LIMIT 80')
for p in pings:
 a=rows('phoenix_v4.db','SELECT payload FROM assessments WHERE ping=?',(p['id'],))
 if a:
  v=json.loads(a[0]['payload']); p['interpretation']=v.get('interpretation'); p['assets']=[{k:x.get(k) for k in ('asset','mechanism','countercase','direction')} for x in v.get('assets',[])]
events=rows('fusion_v8.db','SELECT id,title,published,issued,evidence FROM events ORDER BY issued DESC LIMIT 80')
for e in events:
 e['echoes']=rows('fusion_v8.db','SELECT asset,horizon,relation,prob,training_days FROM echoes WHERE event_id=? ORDER BY asset,horizon',(e['id'],))
 e['outcomes']=rows('fusion_v8.db','SELECT asset,horizon,return_pct,brier FROM outcomes WHERE event_id=?',(e['id'],))
data={'generated':datetime.datetime.now(datetime.timezone.utc).isoformat(),'pings':pings,'events':events,'stats':{'pings':count('pipeline.db','pings'),'events':count('fusion_v8.db','events'),'examples':count('learning.db','examples'),'history':count('history_v5.db','cases'),'institutional_outcomes':count('fusion_v8.db','outcomes'),'directional_estimates':rows('fusion_v8.db','SELECT count(*) AS n FROM echoes WHERE prob IS NOT NULL')[0]['n']}}
tmp=dest.with_suffix('.tmp'); tmp.write_text(json.dumps(data,allow_nan=False)); os.replace(tmp,dest)
