import argparse, datetime as dt, json, math, sqlite3, time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
UTC=dt.timezone.utc
ASSETS=['bitcoin','ethereum','solana','chainlink','hyperliquid','pax-gold','tether-gold']
# Seed dates, scheduled statement time 14:00 Eastern; verify against official calendar before use.
DATES=['2025-01-29','2025-03-19','2025-05-07','2025-06-18','2025-07-30','2025-09-17','2025-10-29','2025-12-10','2026-01-28','2026-03-18','2026-04-29','2026-06-17','2026-07-29','2026-09-16','2026-10-28','2026-12-09']
def events():
 from zoneinfo import ZoneInfo
 for d in DATES:
  yield d,int(dt.datetime.fromisoformat(d+'T14:00:00').replace(tzinfo=ZoneInfo('America/New_York')).timestamp())
def point(rows,target,tolerance=3600):
 valid=[(t/1000,v) for t,v in rows if isinstance(t,(int,float)) and isinstance(v,(int,float)) and math.isfinite(t) and math.isfinite(v) and v>0 and target-tolerance<=t/1000<=target]
 return max(valid,default=None)
def measure(rows,t):
 b=point(rows,t-1); pre=point(rows,t-86400)
 out={}
 for h in (1,6,24):
  z=point(rows,t+h*3600)
  if b and z and z[0]>=t and z[0]>b[0]:
   out[h]={'return_pct':100*(z[1]/b[1]-1),'baseline_ts':b[0],'end_ts':z[0],'pre24_pct':100*(b[1]/pre[1]-1) if pre else None}
 return out
def connect():
 c=sqlite3.connect(ROOT/'history_v5.db',timeout=30); c.execute('CREATE TABLE IF NOT EXISTS cases(event TEXT, event_ts INTEGER, asset TEXT, horizon INTEGER, payload TEXT, PRIMARY KEY(event,asset,horizon))'); return c
def run(limit):
 from market_data import cg
 with connect() as c:
  for d,t in list(events())[-limit:]:
   if t+86400>time.time(): continue
   for a in ASSETS:
    if c.execute('SELECT count(*) FROM cases WHERE event=? AND asset=?',(d,a)).fetchone()[0]==3: continue
    try:
     r=cg('/coins/'+a+'/market_chart/range',{'vs_currency':'usd','from':t-90000,'to':t+86400+300}); m=measure(r['prices'],t)
     for h,v in m.items(): c.execute('INSERT OR IGNORE INTO cases VALUES(?,?,?,?,?)',(d,t,a,h,json.dumps(v)))
     c.commit(); print(d,a,'windows',sorted(m),flush=True)
    except Exception as e: print(d,a,'unavailable',type(e).__name__,flush=True)
    time.sleep(.4)
def report():
 import statistics
 with connect() as c:
  for a in ASSETS:
   for h in (1,6,24):
    rows=c.execute('SELECT event,event_ts,payload FROM cases WHERE asset=? AND horizon=?',(a,h)).fetchall(); vals=[json.loads(r[2])['return_pct'] for r in rows]; rel=[]
    for d,t,p in rows:
     b=c.execute('SELECT payload FROM cases WHERE event=? AND asset=? AND horizon=?',(d,'bitcoin',h)).fetchone()
     if b: rel.append(json.loads(p)['return_pct']-json.loads(b[0])['return_pct'])
    if vals: print(a,h,'h', 'n=',len(vals),'median=',round(statistics.median(vals),3),'positive=',sum(v>0 for v in vals),'median_vs_btc=',round(statistics.median(rel),3) if rel else None)
def test():
 t=200000; rows=[((t-3600)*1000,100),((t+3600)*1000,110),((t+21600)*1000,90),((t+86400)*1000,120)]; m=measure(rows,t); assert len(m)==3 and abs(m[1]['return_pct']-10)<1e-8; assert not measure([(t*1000,100)],t); assert not point([((t+1)*1000,100)],t); print('PASS timestamp and return tests')
if __name__=='__main__':
 p=argparse.ArgumentParser(); p.add_argument('--self-test',action='store_true'); p.add_argument('--report',action='store_true'); p.add_argument('--limit',type=int,default=16,choices=range(1,17)); a=p.parse_args(); test() if a.self_test else report() if a.report else run(a.limit)
