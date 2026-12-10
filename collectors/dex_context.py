import json,sqlite3,tempfile,argparse
from pathlib import Path
from datetime import datetime,timezone
from market_data import cg
ROOT=Path(__file__).resolve().parent

def now(): return datetime.now(timezone.utc).isoformat()
def collect(group,db=ROOT/'market_context.db',fetch=cg,registry=ROOT/'registry_verification.json'):
    jobs=[]
    if group=='dex':
        jobs=[('solana_trending_pools','/onchain/networks/solana/trending_pools',{'page':1}),('solana_new_pools','/onchain/networks/solana/new_pools',{'page':1})]
        for r in json.loads(registry.read_text()):
            if r.get('mint_verified') and r.get('mint'):
                jobs.append(('solana_pools:'+r['id'],'/onchain/networks/solana/tokens/'+r['mint']+'/pools',{'page':1}))
    else:
        jobs=[('ohlc:'+cid,'/coins/'+cid+'/ohlc',{'vs_currency':'usd','days':1}) for cid in ('bitcoin','ethereum','solana','pax-gold','tether-gold','chainlink','hyperliquid')]
    failures=0
    with sqlite3.connect(db,timeout=30) as c:
        c.execute('CREATE TABLE IF NOT EXISTS context_snapshots (id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL, requested_at TEXT NOT NULL, received_at TEXT NOT NULL, payload TEXT NOT NULL)')
        c.execute('CREATE TABLE IF NOT EXISTS context_errors (id INTEGER PRIMARY KEY, endpoint TEXT, ts TEXT, error TEXT)')
        for name,path,params in jobs:
            start=now()
            try:
                data=fetch(path,params)
                if group=='dex':
                    if not isinstance(data,dict) or not isinstance(data.get('data'),list): raise ValueError('invalid pool response')
                elif not isinstance(data,list) or not data or any(not isinstance(x,list) or len(x)!=5 for x in data): raise ValueError('invalid candles')
                c.execute('INSERT INTO context_snapshots(endpoint,requested_at,received_at,payload) VALUES(?,?,?,?)',(name,start,now(),json.dumps(data,allow_nan=False))); c.commit(); print(name,'stored',flush=True)
            except Exception as e:
                failures+=1; err=type(e).__name__+(' '+str(e.code) if hasattr(e,'code') else '')
                c.execute('INSERT INTO context_errors(endpoint,ts,error) VALUES(?,?,?)',(name,start,err)); c.commit(); print(name,err,flush=True)
    return failures

def test():
    with tempfile.TemporaryDirectory() as d:
        p=Path(d); reg=p/'reg.json'; reg.write_text(json.dumps([{'id':'solana','mint':'abc','mint_verified':True},{'id':'skip','mint_verified':False}]))
        db=p/'test.db'; assert collect('dex',db,lambda *a:{'data':[]},reg)==0
        assert collect('ohlc',db,lambda *a:[[1,2,3,1,2]],reg)==0
        assert collect('dex',db,lambda *a:None,reg)==3
        with sqlite3.connect(db) as c:
            assert c.execute('select count(*) from context_snapshots').fetchone()[0]==10
            assert c.execute('select count(*) from context_errors').fetchone()[0]==3
    print('PASS mocked DEX, OHLC and failure isolation')
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('group',choices=['dex','ohlc'],nargs='?',default='dex'); p.add_argument('--self-test',action='store_true'); a=p.parse_args()
    if a.self_test: test()
    else: raise SystemExit(bool(collect(a.group)))
