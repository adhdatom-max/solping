import json, time, math, csv, bisect, os
from datetime import datetime, timezone
from pathlib import Path
from market_data import cg, request
T=int(datetime(2026,12,9,19,tzinfo=timezone.utc).timestamp()); start=T-86400; end=min(int(time.time()),T+86400)
slug='fed-decision-in-december-20260729232808632'
assets=['bitcoin','ethereum','solana','chainlink','hyperliquid','pax-gold']
out=Path('replay-fed-20261209'); out.mkdir(exist_ok=True)
def save(name,data):
 p=out/name; tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(data,indent=2)); tmp.replace(p)
def arr(v): return json.loads(v) if isinstance(v,str) else v
def get(url): return request(url,{'User-Agent':'SolPingEcho/0.4'})
def series(rows,scale=1,prob=False):
 d={}
 for t,v in rows:
  t=float(t)/scale; v=float(v)
  if math.isfinite(t) and math.isfinite(v) and start<=t<=end and (0<=v<=1 if prob else v>0): d[t]=v
 return sorted(d.items())
def at(s,t,tolerance=4500):
 i=bisect.bisect_right(s,(t,float('inf')))-1
 return s[i] if i>=0 and t-s[i][0]<=tolerance else None
errors={}; probs={}; prices={}
try:
 e=get('https://gamma-api.polymarket.com/events/slug/'+slug); save('event.json',e)
 for m in e['markets']:
  label=m.get('groupItemTitle') or m['question']
  try:
   outcomes=arr(m['outcomes']); token=arr(m['clobTokenIds'])[next(i for i,x in enumerate(outcomes) if x.lower()=='yes')]
   h=get(f'https://clob.polymarket.com/prices-history?market={token}&startTs={start}&endTs={end}&fidelity=15'); save('poly-'+str(m['id'])+'.json',h)
   probs[label]=series([(x['t'],x['p']) for x in h['history']],prob=True)
   if not probs[label]: raise ValueError('empty history')
  except Exception as ex: errors[label]=str(ex)
except Exception as ex: errors['polymarket']=str(ex)
for a in assets:
 try:
  r=cg('/coins/'+a+'/market_chart/range',{'vs_currency':'usd','from':start,'to':end}); save(a+'.json',r); prices[a]=series(r['prices'],1000)
  if not prices[a]: raise ValueError('empty history')
 except Exception as ex: errors[a]=str(ex)
 time.sleep(.3)
def iso(t): return datetime.fromtimestamp(t,timezone.utc).isoformat()
with (out/'timeline.csv').open('w') as f:
 w=csv.writer(f); w.writerow(['source','series','timestamp_utc','value']);
 for source,group in [('Polymarket',probs),('CoinGecko',prices)]:
  for label,s in group.items():
   for t,v in s:w.writerow([source,label,iso(t),v])
results=[]
for hours in [1,6,24]:
 if T+hours*3600>end: continue
 returns={}
 for a,s in prices.items():
  b=at(s,T-1); z=at(s,T+hours*3600)
  if b and z and z[0]>=T: returns[a]={'return_pct':100*(z[1]/b[1]-1),'baseline_utc':iso(b[0]),'end_utc':iso(z[0])}
 for a,r in returns.items(): r['vs_btc_pp']=r['return_pct']-returns['bitcoin']['return_pct'] if 'bitcoin' in returns else None
 results.append({'hours':hours,'assets':returns})
save('summary.json',{'event_utc':iso(T),'probability_points':{k:len(v) for k,v in probs.items()},'price_points':{k:len(v) for k,v in prices.items()},'returns':results,'errors':errors,'note':'Retrospective association only; prices sampled at or before targets, max age 75 minutes. No causal inference.'})
print((out/'summary.json').read_text()); print('Saved',out.resolve())
