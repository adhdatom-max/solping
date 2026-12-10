#!/usr/bin/env python3
"""Read-only market data sidecar; does not modify the frozen database schema."""
import os,json,sqlite3,urllib.request,urllib.parse,math,sys,time
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DB=ROOT/'signal_echo.db'
def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def request(url,headers=None,body=None):
    req=urllib.request.Request(url,headers=headers or {},data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req,timeout=30) as r: return json.load(r)
def cg(path,params=None):
    key=os.environ.get('COINGECKO_API_KEY','')
    if not key: raise RuntimeError('COINGECKO_API_KEY missing')
    return request('https://pro-api.coingecko.com/api/v3'+path+'?'+urllib.parse.urlencode(params or {}),{'x-cg-pro-api-key':key,'User-Agent':'SolPingEcho/0.3'})
def positive(v): return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0
def collect(db=DB,fetch=cg):
    with sqlite3.connect(db,timeout=30) as con:
        ids=[r[0] for r in con.execute('select distinct coingecko_id from registry order by 1')]
        if not ids: raise RuntimeError('Registry empty')
        rows=fetch('/coins/markets',{'vs_currency':'usd','ids':','.join(ids),'per_page':250,'page':1})
        if not isinstance(rows,list): raise ValueError('Unexpected market response')
        ts=now(); seen=set(); data=[]
        for r in rows:
            cid=r.get('id'); p=r.get('current_price'); v=r.get('total_volume')
            if cid not in ids or cid in seen or not positive(p): continue
            seen.add(cid); data.append((cid,ts,p,v if positive(v) else None))
        if not data: raise RuntimeError('No valid prices returned')
        con.executemany("insert into price_snapshots(coingecko_id,ts,kind,price,volume_24h) values (?,?,'bench',?,?)",data)
    print(f'{len(data)}/{len(ids)} registry prices stored; missing: {sorted(set(ids)-seen)}')
    return len(data)
def verify(db=DB,fetch=cg,rpc=request):
    with sqlite3.connect(db) as con: ids=[r[0] for r in con.execute('select distinct coingecko_id from registry order by 1')]
    report=[]
    for cid in ids:
        item={'id':cid,'checked_at':now()}
        try:
            r=fetch('/coins/'+urllib.parse.quote(cid,safe=''),{'localization':'false','tickers':'false','market_data':'false','community_data':'false','developer_data':'false'})
            item['id_verified']=r.get('id')==cid
            mint=(r.get('platforms') or {}).get('solana') or ('So11111111111111111111111111111111111111112' if cid=='solana' else None)
            item['mint']=mint; item['mint_verified']=False
            if mint and item['id_verified']:
                res=rpc('https://api.mainnet-beta.solana.com',{'Content-Type':'application/json'},{'jsonrpc':'2.0','id':1,'method':'getAccountInfo','params':[mint,{'encoding':'jsonParsed'}]})
                value=(res.get('result') or {}).get('value') or {}; parsed=(value.get('data') or {}).get('parsed',{}) if isinstance(value.get('data'),dict) else {}
                item['mint_verified']=parsed.get('type')=='mint' and value.get('owner') in ('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb')
        except Exception as e: item['error']=type(e).__name__
        report.append(item); time.sleep(.3)
    out=Path(db).parent/'registry_verification.json'; tmp=out.with_suffix('.tmp'); tmp.write_text(json.dumps(report,indent=2)); tmp.replace(out)
    print(f'CoinGecko IDs verified: {sum(x.get("id_verified",False) for x in report)}/{len(ids)}; Solana mints verified: {sum(x.get("mint_verified",False) for x in report)}')
    return report
if __name__=='__main__':
    try: verify() if '--verify' in sys.argv else collect()
    except Exception as e: print(f'Market data failed: {type(e).__name__}',file=sys.stderr); sys.exit(1)
