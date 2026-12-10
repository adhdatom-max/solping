import argparse,json,sqlite3,math,tempfile
from pathlib import Path
from datetime import datetime,timezone
from market_data import cg
ROOT=Path(__file__).resolve().parent
ENDPOINTS={'global':('/global',{}),'categories':('/coins/categories',{}),'derivatives':('/derivatives',{}),'trending':('/search/trending',{})}
def collect(group,db=ROOT/'market_context.db',fetch=cg):
    names={'fast':['global'],'positioning':['derivatives'],'hourly':['categories','trending'],'all':list(ENDPOINTS)}[group]
    with sqlite3.connect(db,timeout=30) as con:
        con.execute('CREATE TABLE IF NOT EXISTS context_snapshots (id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL, requested_at TEXT NOT NULL, received_at TEXT NOT NULL, payload TEXT NOT NULL)')
        con.execute('CREATE TABLE IF NOT EXISTS context_errors (id INTEGER PRIMARY KEY, endpoint TEXT, ts TEXT, error TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS context_lookup ON context_snapshots(endpoint,received_at)')
        failures=0
        for name in names:
            start=datetime.now(timezone.utc).isoformat()
            try:
                path,params=ENDPOINTS[name]; data=fetch(path,params)
                if name in ('categories','derivatives'):
                    if not isinstance(data,list) or not data: raise ValueError('empty or invalid list')
                elif not isinstance(data,dict) or not isinstance(data.get('data' if name=='global' else 'coins'),dict if name=='global' else list): raise ValueError('invalid object')
                con.execute('INSERT INTO context_snapshots(endpoint,requested_at,received_at,payload) VALUES(?,?,?,?)',(name,start,datetime.now(timezone.utc).isoformat(),json.dumps(data,allow_nan=False))); con.commit()
                print(name,'stored',flush=True)
            except Exception as e:
                failures+=1; code=type(e).__name__+(' '+str(e.code) if hasattr(e,'code') else '')
                con.execute('INSERT INTO context_errors(endpoint,ts,error) VALUES(?,?,?)',(name,start,code)); con.commit(); print(name,code,flush=True)
    return failures

def test():
    with tempfile.TemporaryDirectory() as d:
        db=Path(d)/'test.db'
        def fake(path,params):
            if path=='/global': return {'data':{'market_cap_percentage':{'btc':55}}}
            if path=='/search/trending': return {'coins':[]}
            return [{'id':'example'}]
        assert collect('all',db,fake)==0
        assert collect('all',db,lambda *a:None)==4
        with sqlite3.connect(db) as c:
            assert c.execute('select count(*) from context_snapshots').fetchone()[0]==4
            assert c.execute('select count(*) from context_errors').fetchone()[0]==4
    print('PASS mocked collection and failure isolation')
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('group',choices=['fast','positioning','hourly','all'],nargs='?',default='all'); p.add_argument('--self-test',action='store_true'); a=p.parse_args()
    if a.self_test: test()
    else: raise SystemExit(1 if collect(a.group) else 0)
