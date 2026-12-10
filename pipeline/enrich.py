#!/usr/bin/env python3
"""enrich.py [--dry-run] <source dir> <data.json>   (sol-ping-showcase-kit-v1.2; Python 3.9+, stdlib only)

Runs inside the sol-ping-publish job AFTER Andrew's export.py and BEFORE the inspection. It adds ONE key,
"provenance", to the data.json export.py just wrote: where every number comes from (CoinGecko endpoint TYPE,
fetch time, row counts), the Solana tokens with their mints and top pools, the live pipeline counts, one
worked example traced end to end, the shadow-mode notice, and the "Inside Phoenix" question cards.

Rules it keeps:
  * databases opened read-only (sqlite URI mode=ro, the same way export.py opens them); no writes in the source
  * no network at all: no CoinGecko calls, no new collectors - only rows that already exist
  * endpoint TYPE only (e.g. "coins/markets"): never a base URL, query parameters or keys
  * links only to public pages: www.coingecko.com, www.geckoterminal.com, solscan.io
  * anything inferred is labelled "inferred"; a missing field is said to be missing, never filled in
  * the export is replaced atomically, and only if everything worked (exit 0). On any error it leaves
    data.json exactly as export.py wrote it and exits non-zero (the job then publishes it without provenance).

v1.2 (presentation only, nothing is collected): each question card gets a category from fixed keyword rules
(brain.classify_category); the provenance gets the category counts, the "lessons" block, the forecasts line, the
Solana summary and a one-line lessons state. Baseline prices and assets that already sit in the databases are
surfaced on the cards; where they are truly absent the card says so honestly.

  enrich.py --diagnose <source dir>     read-only report of what the databases hold (assets, baselines, forecasts)
"""
import csv
import datetime
import json
import os
import re
import sqlite3
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brain  # noqa: E402

KIT = 'sol-ping-showcase-kit-v1.2'
MAX_PROVENANCE = 1500 * 1024
B58 = re.compile(r'^[1-9A-HJ-NP-Za-km-z]{32,44}$')
B58_ANY = re.compile(r'[1-9A-HJ-NP-Za-km-z]{32,44}')
ATTRIBUTION = {'text': 'Data: CoinGecko', 'url': 'https://www.coingecko.com'}
# CoinGecko symbols for ids the engine is known to use (evidence: OHLC list + registry tokens). Used ONLY to
# label an id that already exists in the databases; never to add an asset.
STATIC_SYMBOL = {'bitcoin': 'BTC', 'ethereum': 'ETH', 'solana': 'SOL', 'pax-gold': 'PAXG', 'tether-gold': 'XAUT',
                 'chainlink': 'LINK', 'hyperliquid': 'HYPE', 'jupiter-exchange-solana': 'JUP',
                 'jito-governance-token': 'JTO', 'render-token': 'RENDER', 'nosana': 'NOS', 'tether': 'USDT',
                 'usd-coin': 'USDC', 'ondo-finance': 'ONDO'}
TIME_COLS = ('received_at', 'fetched_at', 'requested_at', 'ts', 'end_ts', 'detected', 'issued', 'created_at',
             'created', 'updated_at', 'inserted_at', 'time', 'timestamp', 'published', 'date', 'at')
PING_COLS = ('ping', 'ping_id')
EVENT_COLS = ('event_id', 'event')
EVIDENCE_TEXT = {'discovery_unverified': 'Found by Phoenix news discovery, not yet confirmed by a second source'}
# Feeds in market_context/context_snapshots, classified by the endpoint label the engine stores.
FEEDS = [
    ('prices', 'Prices (registry coins)', ['coins/markets'], 'market_data.py:21'),
    ('global', 'Global market', ['global'], 'market_context.py:6'),
    ('derivatives', 'Derivatives', ['derivatives'], 'market_context.py:6'),
    ('categories', 'Categories / sectors', ['coins/categories'], 'market_context.py:6'),
    ('trending', 'Trending search', ['search/trending'], 'market_context.py:6'),
    ('ohlc', 'OHLC candles (1 day)', ['coins/{id}/ohlc'], 'dex_context.py:16'),
    ('solana_pools', 'Solana DEX pools', ['onchain/networks/solana/tokens/{mint}/pools',
                                          'onchain/networks/solana/trending_pools',
                                          'onchain/networks/solana/new_pools'], 'dex_context.py:11,14'),
    ('history', 'Event-window history', ['coins/{id}/market_chart/range'], 'history_v5.py:33, replay_fed.py:36'),
]


# ------------------------------------------------------------------ time
def to_epoch(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).strip()
        if not s:
            return None
        try:
            x = float(s)
        except ValueError:
            s = s.replace(' ', 'T', 1) if re.match(r'^\d{4}-\d{2}-\d{2} \d', s) else s
            if s.endswith('Z') or s.endswith('z'):
                s = s[:-1] + '+00:00'
            m = re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?)(\.\d+)?(.*)$', s)
            if m:
                frac = (m.group(2) or '')[:7].ljust(7, '0') if m.group(2) else ''
                s = m.group(1) + frac + m.group(3)
            try:
                d = datetime.datetime.fromisoformat(s)
            except ValueError:
                try:
                    d = datetime.datetime.strptime(s[:10], '%Y-%m-%d')
                except ValueError:
                    return None
            if d.tzinfo is None:
                d = d.replace(tzinfo=datetime.timezone.utc)
            return d.timestamp()
    if x > 1e14:
        x = x / 1e6
    elif x > 1e11:
        x = x / 1e3
    if x < 1e9 or x > 4e9:
        return None
    return x


def iso(v):
    e = v if isinstance(v, float) and v > 1e9 else to_epoch(v)
    if e is None:
        return None
    return datetime.datetime.fromtimestamp(e, datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ------------------------------------------------------------------ read-only database access
class Src(object):
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.cons = {}

    def con(self, db):
        if db not in self.cons:
            p = os.path.join(self.root, db)
            if not os.path.isfile(p):
                self.cons[db] = None
            else:
                from pathlib import Path
                c = sqlite3.connect(Path(p).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
                c.row_factory = sqlite3.Row
                c.execute('PRAGMA query_only=ON')
                self.cons[db] = c
        return self.cons[db]

    def close(self):
        for c in self.cons.values():
            if c is not None:
                c.close()

    def tables(self, db):
        c = self.con(db)
        if c is None:
            return set()
        return set(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'"))

    def cols(self, db, t):
        if t not in self.tables(db):
            return []
        return [r[1] for r in self.con(db).execute('PRAGMA table_info("%s")' % t.replace('"', '""'))]

    def rows(self, db, q, args=()):
        c = self.con(db)
        if c is None:
            return []
        return [dict(r) for r in c.execute(q, args)]

    def count(self, db, t):
        if t not in self.tables(db):
            return None
        return self.con(db).execute('SELECT count(*) FROM "%s"' % t).fetchone()[0]

    def time_col(self, db, t):
        cs = self.cols(db, t)
        for k in TIME_COLS:
            if k in cs:
                return k
        return None

    def newest(self, db, t, col=None):
        col = col or self.time_col(db, t)
        if not col or col not in self.cols(db, t):
            return None
        vals = [r[0] for r in self.con(db).execute('SELECT "%s" FROM "%s" WHERE "%s" IS NOT NULL ORDER BY rowid DESC LIMIT 500' % (col, t, col))]
        es = [e for e in (to_epoch(v) for v in vals) if e is not None]
        mx = self.con(db).execute('SELECT max("%s") FROM "%s"' % (col, t)).fetchone()[0]
        e2 = to_epoch(mx)
        if e2 is not None:
            es.append(e2)
        return iso(max(es)) if es else None

    def table_info(self, db, t, col=None):
        return {'table': '%s/%s' % (db[:-3] if db.endswith('.db') else db, t), 'rows': self.count(db, t),
                'last': self.newest(db, t, col)}


def tname(db, t):
    return '%s/%s' % (db[:-3] if db.endswith('.db') else db, t)


def link_col(cols, wanted):
    for k in wanted:
        if k in cols:
            return k
    return None


# ------------------------------------------------------------------ context snapshots
def classify(label):
    l = (label or '').lower()
    if l.startswith('solana_pools'):
        return 'solana_pools', 'token_pools'
    if l.startswith('solana_trending_pools'):
        return 'solana_pools', 'trending_pools'
    if l.startswith('solana_new_pools'):
        return 'solana_pools', 'new_pools'
    if 'ohlc' in l:
        return 'ohlc', None
    if 'deriv' in l:
        return 'derivatives', None
    if 'categor' in l:
        return 'categories', None
    if 'trending' in l:
        return 'trending', None
    if 'global' in l:
        return 'global', None
    return 'other', None


def load_json(v):
    if v is None:
        return None
    if isinstance(v, bytes):
        try:
            v = v.decode('utf-8')
        except UnicodeDecodeError:
            return None
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        return None


def fnum(v):
    try:
        x = float(v)
        return x if x == x and abs(x) != float('inf') else None
    except (TypeError, ValueError):
        return None


def parse_pools(payload):
    """GeckoTerminal-style JSON:API pools (shape inferred; parsed defensively). Returns a list of dicts."""
    d = load_json(payload) if not isinstance(payload, (dict, list)) else payload
    if isinstance(d, dict):
        d = d.get('data', d.get('pools'))
    if not isinstance(d, list):
        return []
    out = []
    for it in d:
        if not isinstance(it, dict):
            continue
        a = it.get('attributes') if isinstance(it.get('attributes'), dict) else it
        addr = a.get('address') or ''
        if not addr and isinstance(it.get('id'), str) and it['id'].startswith('solana_'):
            addr = it['id'][7:]
        if not B58.match(str(addr)):
            continue
        rel = it.get('relationships') if isinstance(it.get('relationships'), dict) else {}

        def rid(k):
            x = rel.get(k)
            x = x.get('data') if isinstance(x, dict) else None
            v = x.get('id') if isinstance(x, dict) else None
            return v if isinstance(v, str) else None
        base, quote, dex = rid('base_token'), rid('quote_token'), rid('dex')
        vol = a.get('volume_usd')
        name = a.get('name')
        out.append({
            'address': addr,
            'name': brain.clip(name, 60) if isinstance(name, str) else None,
            'dex': brain.clip(dex, 40) if dex else None,
            'base_mint': base[7:] if base and base.startswith('solana_') else None,
            'quote_mint': quote[7:] if quote and quote.startswith('solana_') else None,
            'reserve_usd': fnum(a.get('reserve_in_usd')),
            'volume_24h_usd': fnum(vol.get('h24')) if isinstance(vol, dict) else None,
            'price_usd': fnum(a.get('base_token_price_usd')),
        })
    return out


def pool_view(p, fetched_at, endpoint_type):
    return {'address': p['address'], 'name': p['name'], 'dex': p['dex'],
            'reserve_usd': None if p['reserve_usd'] is None else round(p['reserve_usd'], 2),
            'volume_24h_usd': None if p['volume_24h_usd'] is None else round(p['volume_24h_usd'], 2),
            'base_price_usd': p['price_usd'], 'fetched_at': fetched_at, 'endpoint_type': endpoint_type,
            'links': {'geckoterminal': 'https://www.geckoterminal.com/solana/pools/' + p['address'],
                      'solscan': 'https://solscan.io/account/' + p['address']}}


def context(src):
    db, t = 'market_context.db', 'context_snapshots'
    out = {'groups': {}, 'token_pools': {}, 'trending_pools': [], 'new_pools': [], 'rows': src.count(db, t),
           'errors': src.count(db, 'context_errors'), 'last': None}
    cols = src.cols(db, t)
    if 'endpoint' not in cols:
        return out
    tcol = 'received_at' if 'received_at' in cols else ('requested_at' if 'requested_at' in cols else None)
    sel = 'endpoint, count(*) AS n' + (', max(%s) AS last' % tcol if tcol else '')
    lasts = []
    for r in src.rows(db, 'SELECT %s FROM context_snapshots GROUP BY endpoint' % sel):
        g, sub = classify(r['endpoint'])
        e = to_epoch(r.get('last')) if tcol else None
        G = out['groups'].setdefault(g, {'rows': 0, 'last': None, 'labels': 0})
        G['rows'] += r['n']
        G['labels'] += 1
        if e is not None:
            lasts.append(e)
            if G['last'] is None or e > to_epoch(G['last']):
                G['last'] = iso(e)
        if sub:
            S = out['groups'].setdefault('solana_pools:' + sub, {'rows': 0, 'last': None, 'labels': 0})
            S['rows'] += r['n']
            S['labels'] += 1
            if e is not None and (S['last'] is None or e > to_epoch(S['last'])):
                S['last'] = iso(e)
    out['last'] = iso(max(lasts)) if lasts else None
    if 'payload' in cols:
        # newest row per endpoint (SQLite returns the bare columns of the max() row; rowid when no time column)
        latest = src.rows(db, "SELECT endpoint, payload, max(%s) AS t FROM context_snapshots WHERE endpoint LIKE 'solana%%' GROUP BY endpoint"
                          % (tcol or 'rowid'))
        if not tcol:
            for r in latest:
                r['t'] = None
        for r in latest:
            g, sub = classify(r['endpoint'])
            when = iso(r.get('t'))
            pools = parse_pools(r['payload'])
            if sub == 'token_pools':
                key = r['endpoint'].split(':', 1)[1] if ':' in r['endpoint'] else ''
                out['token_pools'][key] = {'pools': pools, 'fetched_at': when}
            elif sub in ('trending_pools', 'new_pools'):
                ep = 'onchain/networks/solana/' + sub
                top = sorted(pools, key=lambda p: -(p['volume_24h_usd'] or 0))[:5]
                out[sub] = [pool_view(p, when, ep) for p in top]
    return out


# ------------------------------------------------------------------ tokens
def seed_symbols(root):
    """registry_seed.csv (format inferred): columns found by name, case-insensitive."""
    out = {}
    p = os.path.join(root, 'registry_seed.csv')
    if not os.path.isfile(p):
        return out
    try:
        with open(p, newline='', encoding='utf-8', errors='replace') as f:
            rd = csv.DictReader(f)
            fields = dict((k.lower().strip(), k) for k in (rd.fieldnames or []))
            sk = fields.get('symbol') or fields.get('ticker')
            ik = fields.get('coingecko_id') or fields.get('id') or fields.get('cg_id')
            mk = fields.get('solana_mint') or fields.get('mint')
            if not sk:
                return out
            for row in rd:
                sym = (row.get(sk) or '').strip().upper()
                if not re.match(r'^[A-Z0-9.$-]{1,12}$', sym):
                    continue
                for k in (ik, mk):
                    if k and (row.get(k) or '').strip():
                        out[(row.get(k) or '').strip()] = sym
    except (OSError, csv.Error):
        pass
    return out


def verification(root):
    """registry_verification.json (format inferred): every base58 string in it counts as a verified mint;
    dicts that carry a symbol next to a mint/id also give a label."""
    p = os.path.join(root, 'registry_verification.json')
    if not os.path.isfile(p):
        return None, {}
    try:
        d = json.load(open(p, encoding='utf-8'))
    except (OSError, ValueError):
        return None, {}
    mints, syms = set(), {}

    def walk(x, key=None):
        if isinstance(x, dict):
            sym = x.get('symbol') or x.get('ticker')
            for k, v in x.items():
                if isinstance(k, str) and B58.match(k):
                    mints.add(k)
                walk(v, k)
            if isinstance(sym, str) and re.match(r'^[A-Za-z0-9.$-]{1,12}$', sym):
                for k in ('mint', 'solana_mint', 'address', 'coingecko_id', 'id'):
                    v = x.get(k)
                    if isinstance(v, str) and v:
                        syms[v] = sym.upper()
        elif isinstance(x, list):
            for v in x:
                walk(v, key)
        elif isinstance(x, str):
            for m in B58_ANY.findall(x):
                if B58.match(m) and len(m) >= 32:
                    mints.add(m)
    walk(d)
    return mints, syms


def pool_choice(pools, mint):
    """(pool shown, pool the v1.1 rule would have shown). v1.1 took the highest-liquidity pool in which the mint appeared on
    EITHER side, so for a mint such as wrapped SOL, other tokens' X/SOL pools (e.g. MONERO/SOL) could win and then got attached
    to every registry entry sharing that mint. v1.2 shows a pool only when the linked mint is the BASE token of that pool
    (the token's own market), highest reserve first; otherwise no pool is shown. Liquidity figures are shown as stored."""
    either = [p for p in pools if mint in (p['base_mint'], p['quote_mint'])]
    own = [p for p in pools if p['base_mint'] == mint]
    key = lambda p: -(p['reserve_usd'] or 0)
    return (sorted(own, key=key)[0] if own else None), (sorted(either, key=key)[0] if either else None)


def tokens(src, ctx, prices):
    reg_cols = src.cols('signal_echo.db', 'registry')
    if 'solana_mint' not in reg_cols or 'coingecko_id' not in reg_cols:
        return [], {}
    extra = [c for c in ('theme', 'relation') if c in reg_cols]
    regs = src.rows('signal_echo.db', 'SELECT coingecko_id, solana_mint%s FROM registry' % ''.join(', ' + c for c in extra))
    seeds = seed_symbols(src.root)
    vmints, vsyms = verification(src.root)
    out = []
    for r in regs:
        mint = (r.get('solana_mint') or '').strip()
        cid = (r.get('coingecko_id') or '').strip()
        if not B58.match(mint) or not re.match(r'^[a-z0-9-]{1,80}$', cid):
            continue
        tp = ctx['token_pools'].get(cid) or ctx['token_pools'].get(mint)
        pools = (tp or {}).get('pools') or []
        top, _any = pool_choice(pools, mint)
        sym, ssrc = None, None
        for cand, where in ((seeds.get(mint) or seeds.get(cid), 'registry_seed.csv'),
                            (vsyms.get(mint) or vsyms.get(cid), 'registry_verification.json')):
            if cand:
                sym, ssrc = cand, where
                break
        if not sym and top and top['name'] and ' / ' in top['name']:
            sym, ssrc = top['name'].split(' / ')[0].strip().upper()[:12], 'top pool name (GeckoTerminal payload)'
        if not sym and cid in STATIC_SYMBOL:
            sym, ssrc = STATIC_SYMBOL[cid], 'CoinGecko symbol for this id (kit label table)'
        pr = prices.get(cid)
        out.append({
            'coingecko_id': cid, 'symbol': sym, 'symbol_source': ssrc or 'not recorded', 'mint': mint,
            'theme': brain.clip(r.get('theme'), 40) if r.get('theme') else None,
            'verified': None if vmints is None else (mint in vmints),
            'links': {'coingecko': 'https://www.coingecko.com/en/coins/' + cid,
                      'geckoterminal': 'https://www.geckoterminal.com/solana/tokens/' + mint,
                      'solscan': 'https://solscan.io/token/' + mint},
            'price': ({'usd': pr['price'], 'fetched_at': pr['at'], 'endpoint_type': 'coins/markets'} if pr else None),
            'top_pool': (pool_view(top, tp.get('fetched_at'), 'onchain/networks/solana/tokens/{mint}/pools') if top else None),
            'top_pool_note': (None if top else ('no pool payload stored for this token yet' if not tp else 'no stored pool has this token as its base token, so none is shown')),
            'pool_rule': 'highest reserve_in_usd among stored pools where this mint is the base token (liquidity shown as stored, not checked)',
        })
    out.sort(key=lambda x: (x['symbol'] or x['coingecko_id']))
    sym = dict((t['coingecko_id'], t['symbol']) for t in out if t['symbol'])
    return out, sym


# ------------------------------------------------------------------ prices
def price_data(src):
    db, t = 'signal_echo.db', 'price_snapshots'
    cs = src.cols(db, t)
    latest, series = {}, {}
    if not {'coingecko_id', 'ts', 'price'} <= set(cs):
        return latest, series
    for r in src.rows(db, 'SELECT coingecko_id, ts, price FROM price_snapshots'):
        e = to_epoch(r['ts'])
        p = fnum(r['price'])
        if e is None or p is None:
            continue
        series.setdefault(r['coingecko_id'], []).append((e, p))
    for k, v in series.items():
        v.sort()
        latest[k] = {'price': v[-1][1], 'at': iso(v[-1][0])}
    return latest, series


def nearest(series, e, tol=7200):
    if not series or e is None:
        return None
    best = min(series, key=lambda x: abs(x[0] - e))
    return best if abs(best[0] - e) <= tol else None


# ------------------------------------------------------------------ main build
class Ctx(object):
    pass


def resolver(known_ids, symmap):
    sym2id = {}
    for cid, s in list(STATIC_SYMBOL.items()) + list(symmap.items()):
        if cid in known_ids and s:
            sym2id[s.upper()] = cid

    def resolve(a):
        s = str(a or '').strip()
        if not s:
            return None
        if s.lower() in known_ids:
            return s.lower()
        return sym2id.get(s.upper())

    def label(a):
        cid = resolve(a)
        if cid:
            return symmap.get(cid) or STATIC_SYMBOL.get(cid) or cid
        return brain.clip(str(a), 24)
    return resolve, label


# The price rows are stored by the collector's market_data step; their columns (coingecko_id, ts, price, volume_24h) match the
# /coins/markets call (inferred, not read from the collector's code here). This is the name the page shows for those rows.
CG_PRICE_SOURCE = 'CoinGecko Pro /coins/markets (stored price snapshot)'


def coin_source(cid, latest):
    pr = latest.get(cid)
    return {'type': 'coingecko', 'endpoint_type': CG_PRICE_SOURCE, 'url': 'https://www.coingecko.com/en/coins/' + cid,
            'fetched_at': pr['at'] if pr else None}


def pool_source(tok):
    tp = tok.get('top_pool') if tok else None
    if not tp:
        return None
    return {'type': 'geckoterminal_pool', 'pool': '%s (%s)' % (tp['name'] or 'pool', tp['address'][:6] + '\u2026'),
            'url': tp['links']['geckoterminal'], 'fetched_at': tp['fetched_at']}


def rows_for(src, db, t, colnames, key, extra_where=''):
    cs = src.cols(db, t)
    k = link_col(cs, colnames)
    if not k:
        return None, cs
    return src.rows(db, 'SELECT * FROM "%s" WHERE "%s"=? %s LIMIT 400' % (t, k, extra_where), (key,)), cs


def has_pred(row, cs):
    for c in cs:
        lc = c.lower()
        if ('prob' in lc or 'direction' in lc or lc in ('p_up', 'forecast', 'prediction')) and row.get(c) not in (None, ''):
            return True
    return False



# ------------------------------------------------------------------ v1.2 helpers (presentation only, read-only)
PRED_WORDS = ('prob', 'direction')
PRED_NAMES = ('p_up', 'forecast', 'prediction')
PRICE_COLS = ('baseline_price', 'price', 'px', 'close', 'baseline')


def q(c):
    return '"%s"' % c.replace('"', '""')


def pred_cols(cs):
    return [c for c in cs if any(w in c.lower() for w in PRED_WORDS) or c.lower() in PRED_NAMES]


def asset_hints(parts):
    """Assets that other rows name for this question (an 'asset' column in links / forecasts / baselines rows)."""
    out, tabs = [], []
    for tab, rows in parts:
        for r in rows or []:
            a = r.get('asset')
            if a and a not in out:
                out.append(a)
                if tab not in tabs:
                    tabs.append(tab)
    return out, tabs


def recorded_baseline_lines(bl_rows, label):
    lines = []
    for r in bl_rows or []:
        pc = link_col([c for c in r], PRICE_COLS)
        v = fnum(r.get(pc)) if pc else None
        if r.get('asset') and v is not None and v > 0:
            lines.append('Baseline price recorded for %s: $%s (fusion_v8/baselines)' % (label(r['asset']), fmt_price(v)))
    return lines[:3]


REASON_COLS = ('reason', 'why', 'keyword', 'keywords', 'rationale', 'mechanism', 'relation', 'theme')


def recorded_reasons(rows, resolve, table, source_word):
    """{coingecko id: reason} from rows that carry an asset and a reason-like column (echoes.relation, links.reason ...).
    These are Phoenix's own recorded words; nothing is composed here."""
    out = {}
    for r in rows or []:
        cid = resolve(r.get('asset'))
        col = next((c for c in REASON_COLS if c in r and r.get(c) not in (None, '')), None)
        if cid and col and cid not in out:
            out[cid] = '%s (%s.%s): %s' % (source_word, table, col, brain.clip(str(r[col]).replace('_', ' '), 160))
    return out


def move_24h(points):
    """(pct or None, note). Latest stored snapshot against the stored snapshot nearest 24h earlier (within 3h). Stored rows only."""
    if len(points) < 2:
        return None, 'not enough stored snapshots for a 24h change'
    e1, p1 = points[-1]
    target = e1 - 86400
    best = min(points[:-1], key=lambda x: abs(x[0] - target))
    if abs(best[0] - target) > 10800 or best[1] <= 0:
        return None, 'stored snapshots do not reach back 24 hours yet'
    return round((p1 / best[1] - 1) * 100, 4), 'computed by showcase from stored snapshots at %s and %s' % (
        brain.uk_stamp(best[0]), brain.uk_stamp(e1))


def asset_entry(cid, why, series, latest, tok_by_id, label, event_epoch):
    """One linked asset: why / market context / measured echo / lesson. Prices come ONLY from stored snapshots; nothing is
    fetched. The 24h change is market context and is never used as the echo (the echo needs an event-time baseline)."""
    pts = series.get(cid) or []
    market = None
    if pts:
        pct, note = move_24h(pts)
        market = {'price_usd': pts[-1][1], 'at': iso(pts[-1][0]), 'change_24h_pct': pct, 'change_24h_note': note}
    base = brain.pick_baseline(pts, event_epoch)
    bobj = None
    echo = {'state': 'unavailable', 'change_pct': None, 'text': brain.ECHO_UNAVAILABLE, 'baseline': None,
            'latest_at': iso(pts[-1][0]) if pts else None, 'label': brain.ECHO_LABEL}
    if base:
        bobj = {'at': iso(base[0]), 'price_usd': base[1], 'relation': brain.rel_event_text(base[0], event_epoch),
                'text': brain.baseline_label(base[0], event_epoch), 'derived_by': 'showcase'}
        echo['baseline'] = bobj
        if pts and pts[-1][0] - base[0] >= 60 and base[1] > 0:
            pct = round((pts[-1][1] / base[1] - 1) * 100, 4)
            hm = brain.uk_stamp(pts[-1][0])
            zone = ''
            echo.update({'state': 'measured', 'change_pct': pct,
                         'text': '%+.2f%% from the %s ($%s) to the latest stored snapshot at %s%s (derived by showcase; not Phoenix\'s scored outcome)'
                                 % (pct, bobj['text'], fmt_price(base[1]), hm, zone)})
    tok = tok_by_id.get(cid)
    sol = None
    if tok:
        tp = tok.get('top_pool')
        sol = {'mint': tok['mint'], 'solscan': tok['links']['solscan'],
               'pool': ({'name': tp['name'] or 'pool', 'dex': tp['dex'], 'reserve_usd': tp['reserve_usd'], 'volume_24h_usd': tp['volume_24h_usd'],
                         'fetched_at': tp['fetched_at'], 'url': tp['links']['geckoterminal']} if tp else None),
               'pool_note': ('Pool context is the stored GeckoTerminal payload for this mint (highest-liquidity pool where it is the base token); '
                             'liquidity is shown as stored, not checked' if tp else (tok.get('top_pool_note') or 'no pool stored'))}
    return {'id': cid, 'symbol': brain.clip(label(cid), 24), 'url': 'https://www.coingecko.com/en/coins/' + cid, 'why': why,
            'market': market, 'echo': echo, 'lesson': brain.LESSON_PENDING, 'solana': sol}


def build_assets(text, tier, slug, phoenix_ids, reasons, tracked, series, latest, tok_by_id, label, event_epoch):
    """Linked assets for a card = ids Phoenix's own rows name (with Phoenix's recorded reason when it stored one, else the
    rule-map reason) + ids from the fixed rule map (always labelled rule-map) + tracked ids the title names. Max 5."""
    rmap = dict(brain.rule_map_assets(text, tier, slug))
    named = dict((cid, w) for cid, w in brain.tracked_match(text, tracked, slug))
    order, why = [], {}
    for cid in phoenix_ids:
        if cid not in order:
            order.append(cid)
            if cid in reasons:
                why[cid] = {'source': 'phoenix', 'text': reasons[cid]}
    for cid in list(named) + list(rmap):
        if cid not in order:
            order.append(cid)
    out = []
    for cid in order[:brain.MAX_LINKED]:
        if cid not in why:
            if cid in rmap:
                why[cid] = {'source': 'rule-map', 'text': rmap[cid]}
            elif cid in named:
                why[cid] = {'source': 'rule-map', 'text': 'The title names %s, a CoinGecko id tracked in the registry.' % brain.clip(named[cid], 40)}
            else:
                why[cid] = {'source': 'none', 'text': 'Phoenix linked this asset but no reason is recorded'}
        out.append(asset_entry(cid, why[cid], series, latest, tok_by_id, label, event_epoch))
    return out


def honest_notes(no_assets, no_baseline):
    if no_assets and no_baseline:
        what = 'Assets and baseline prices are not recorded for this question.'
        need = 'them'
    elif no_assets:
        what = 'Assets are not recorded for this question.'
        need = 'them'
    elif no_baseline:
        what = 'No CoinGecko snapshot exists near the event time, so there is no baseline price.'
        need = 'one'
    else:
        return []
    return ['%s Forward scoring needs %s; that arrives in phase 2.' % (what, need)]


def apply_derived_baseline(alist, base, ev, tables):
    """Item 2: where the card has no baseline of its own but stored CoinGecko snapshots exist around the event time, show the
    nearest one (rule: newest snapshot AT OR BEFORE the event within 2 hours, else one up to 10 minutes AFTER, labelled so),
    flagged "derived by showcase". Returns the (possibly replaced) baseline."""
    lines = []
    for a in alist:
        b = a['echo'].get('baseline')
        if b and len(lines) < 3:
            lines.append((a['symbol'], b))
    if lines:
        for sym, b in lines:
            ev.append('Baseline price (derived by showcase): %s $%s, %s' % (sym, fmt_price(b['price_usd']), b['text']))
        if 'signal_echo/price_snapshots' not in tables:
            tables.append('signal_echo/price_snapshots')
        if base['kind'] == 'not_recorded':
            base = {'kind': 'derived', 'text': 'Derived by showcase: ' + '; '.join('%s \u2192 %s' % (sym, b['text']) for sym, b in lines)}
    return base


def finish_card(card, tier, basis, alist, base):
    card['category'] = tier
    card['category_basis'] = basis
    no_assets = (not alist) and tier != 'control'
    no_base = base['kind'] == 'not_recorded' and tier != 'control'
    notes = honest_notes(no_assets, no_base)
    if notes:
        card['notes'] = notes
    card['assets'] = alist[:brain.MAX_LINKED]
    return card


def tracked_names(src, latest, tokmap, label):
    """{lower-case name or symbol: coingecko id} for every id the databases already track (registry, price snapshots,
    Solana token rows). Real ids only; nothing is added from outside."""
    ids = set(latest) | set(t['coingecko_id'] for t in tokmap)
    ids |= set(r['coingecko_id'] for r in src.rows('signal_echo.db', 'SELECT coingecko_id FROM registry') if r.get('coingecko_id')) \
        if 'coingecko_id' in src.cols('signal_echo.db', 'registry') else set()
    out = {}
    for cid in sorted(ids):
        out[cid.replace('-', ' ')] = cid
        sym = label(cid)
        if sym and sym != cid and len(sym) >= 3:
            out.setdefault(sym.lower(), cid)
    return out


def forecast_facts(src, stats):
    """The two counts behind the forecasts line, both computed from the databases:
       records = rows in learning/forecasts; records_with_direction = of those, rows with a probability/direction value;
       echoes = rows in fusion_v8/echoes; directional_estimates = echoes with a probability (what export.py reports)."""
    out = {'records': src.count('learning.db', 'forecasts'), 'records_with_direction': None,
           'echoes': src.count('fusion_v8.db', 'echoes'), 'directional_estimates': None,
           'export_value': (stats or {}).get('directional_estimates')}
    cs = src.cols('learning.db', 'forecasts')
    if out['records'] is not None:
        pcs = pred_cols(cs)
        out['records_with_direction'] = 0 if not pcs else src.rows(
            'learning.db', 'SELECT count(*) AS n FROM forecasts WHERE ' + ' OR '.join("(%s IS NOT NULL AND %s <> '')" % (q(c), q(c)) for c in pcs))[0]['n']
    if out['echoes'] is not None:
        out['directional_estimates'] = src.rows('fusion_v8.db', 'SELECT count(*) AS n FROM echoes WHERE prob IS NOT NULL')[0]['n'] \
            if 'prob' in src.cols('fusion_v8.db', 'echoes') else 0
    elif isinstance(out['export_value'], int):
        out['directional_estimates'] = out['export_value']
    out['line'] = brain.forecast_line(out)
    return out


def build_cards(src, now, latest, series, tokmap, resolve, label):
    live = []
    tracked = tracked_names(src, latest, tokmap, label)
    tok_by_id = dict((t['coingecko_id'], t) for t in tokmap)
    obs_cols = src.cols('pipeline.db', 'observations')
    links_cols = src.cols('fusion_v8.db', 'links')
    fc_cols = src.cols('learning.db', 'forecasts')
    ex_cols = src.cols('learning.db', 'examples')
    as_cols = src.cols('phoenix_v4.db', 'assessments')
    ping_cols = src.cols('pipeline.db', 'pings')

    def common_sources(assets_ids):
        s = []
        for cid in assets_ids[:4]:
            s.append(coin_source(cid, latest))
            ps = pool_source(tok_by_id.get(cid))
            if ps:
                s.append(ps)
        return s

    engine_hours = []
    if 'horizon' in obs_cols:
        engine_hours = sorted(set(int(fnum(r['h'])) for r in src.rows('pipeline.db', 'SELECT DISTINCT horizon AS h FROM observations')
                                  if fnum(r['h']) is not None and fnum(r['h']) > 0))[:6]
    # ---- pings
    if {'id'} <= set(ping_cols):
        pc = [c for c in ('id', 'question', 'detected', 'delta', 'window', 'slug') if c in ping_cols]
        order = 'detected' if 'detected' in ping_cols else 'rowid'
        for p in src.rows('pipeline.db', 'SELECT %s FROM pings ORDER BY %s DESC LIMIT 12' % (', '.join('"%s"' % c for c in pc), order)):
            pid = p['id']
            tables = ['pipeline/pings']
            start = to_epoch(p.get('detected'))
            times = [start] if start else []
            obs = []
            if 'ping' in obs_cols:
                obs = src.rows('pipeline.db', 'SELECT * FROM observations WHERE ping=? LIMIT 400', (pid,))
                if obs:
                    tables.append('pipeline/observations')
            for o in obs:
                e = to_epoch(o.get('end_ts'))
                if e:
                    times.append(e)
            ass = []
            if 'ping' in as_cols and 'payload' in as_cols:
                for a in src.rows('phoenix_v4.db', 'SELECT payload FROM assessments WHERE ping=?', (pid,)):
                    v = load_json(a['payload'])
                    if isinstance(v, dict):
                        ass.append(v)
                if ass:
                    tables.append('phoenix_v4/assessments')
            lk, _ = rows_for(src, 'fusion_v8.db', 'links', PING_COLS, pid)
            if lk:
                tables.append('fusion_v8/links')
            fc, fcs = rows_for(src, 'learning.db', 'forecasts', PING_COLS, pid)
            fcp = [r for r in (fc or []) if has_pred(r, fcs)]
            if fcp:
                tables.append('learning/forecasts')
            ex, _ = rows_for(src, 'learning.db', 'examples', PING_COLS, pid)
            if ex:
                tables.append('learning/examples')
            a_assets = []
            a_dir = []
            for v in ass:
                for x in v.get('assets') or []:
                    if isinstance(x, dict) and x.get('asset'):
                        a_assets.append(x['asset'])
                        if x.get('direction') not in (None, ''):
                            a_dir.append('%s %s' % (label(x['asset']), brain.clip(x['direction'], 20)))
            raw_assets = [o.get('asset') for o in obs if o.get('asset')] + a_assets
            hint_tabs = []
            if not raw_assets:      # v1.2: other rows may still name the assets (an "asset" column in links / forecasts)
                raw_assets, hint_tabs = asset_hints([('learning/forecasts', fc), ('fusion_v8/links', lk)])
            names, ids = [], []
            for a in raw_assets:
                n = label(a)
                if n not in names:
                    names.append(n)
                cid = resolve(a)
                if cid and cid not in ids and cid != 'bitcoin':
                    ids.append(cid)
            own_hours = sorted(set(int(fnum(o['horizon'])) for o in obs if fnum(o.get('horizon')) is not None))
            hours = sorted(set(own_hours) | set(engine_hours))
            has_btc = any(o.get('vs_btc_pp') is not None for o in obs)
            measured = [o for o in obs if o.get('return_pct') is not None]
            stage_rows = {
                'curiosity': 'ping #%s logged (pipeline/pings)' % pid,
                'investigation': ('%d observation row(s) collecting (pipeline/observations)' % len(obs)) if obs else None,
                'hypothesis': ('%d link row(s) (fusion_v8/links)' % len(lk)) if lk else None,
                'prediction': ('assessment with a direction: %s (phoenix_v4/assessments)' % ', '.join(a_dir[:3])) if a_dir
                              else (('%d forecast row(s) with a probability (learning/forecasts)' % len(fcp)) if fcp else None),
                'outcome': ('%d measured return(s) (pipeline/observations)' % len(measured)) if measured else None,
                'lesson': ('%d learning example(s) (learning/examples)' % len(ex)) if ex else None,
            }
            stage, reached, srows = brain.stages_from_rows(stage_rows)
            ans = brain.answer_from_measures(
                [{'horizon': o.get('horizon'), 'return_pct': fnum(o.get('return_pct')), 'vs_btc_pp': fnum(o.get('vs_btc_pp'))}
                 for o in obs if fnum(o.get('horizon')) is not None], now, start, hours)
            # the measured line names the asset when the best measure is for one asset
            best = []
            if ans['state'] == 'measured':
                best = [o for o in measured if fnum(o.get('horizon')) == ans['horizon_h'] and fnum(o.get('return_pct')) == ans['return_pct']]
                if best and best[0].get('asset'):
                    ans['text'] = '%s %s' % (label(best[0]['asset']), ans['text'][0].lower() + ans['text'][1:])
            who = label(best[0]['asset']) if ans['state'] == 'measured' and best and best[0].get('asset') else None
            ev = []
            if p.get('delta') is not None and p.get('window') is not None and fnum(p.get('delta')) is not None:
                ev.append('Polymarket odds moved %+.2f percentage points in %s minutes' % (fnum(p['delta']) * 100, p['window']))
            else:
                ev.append('Odds move size or window not recorded')
            for v in ass[:1]:
                if v.get('interpretation'):
                    ev.append('Phoenix reading: ' + brain.clip(v['interpretation'], 200))
            if obs:
                ev.append('%d observation row(s) so far, at %s' % (len(obs), brain.hz_text(own_hours) or 'unrecorded horizons'))
            if engine_hours and set(hours) != set(own_hours):
                ev.append('Windows still to come use the horizons found in pipeline/observations (%s)' % brain.hz_text(engine_hours))
            srcs = [{'type': 'polymarket', 'endpoint_type': 'Polymarket contract snapshots (not CoinGecko)', 'url': None,
                     'fetched_at': iso(start)}]
            if ass:
                srcs.append({'type': 'phoenix', 'endpoint_type': 'Phoenix assessment', 'url': None, 'fetched_at': None})
            srcs += common_sources(ids)
            for t_ in hint_tabs:
                if t_ not in tables:
                    tables.append(t_)
            if hint_tabs:
                ev.append('Assets named by ' + ', '.join(hint_tabs))
            tier, basis = brain.classify_category(p.get('question'), p.get('slug'), tracked)
            reasons = {}
            for v in ass:
                for x in v.get('assets') or []:
                    c_ = resolve(x.get('asset')) if isinstance(x, dict) and x.get('mechanism') else None
                    if c_ and c_ not in reasons:
                        reasons[c_] = 'Phoenix assessment (phoenix_v4/assessments): ' + brain.clip(x['mechanism'], 200)
            for c_, t_ in recorded_reasons(lk, resolve, 'fusion_v8/links', 'Phoenix link').items():
                reasons.setdefault(c_, t_)
            alist = build_assets(p.get('question'), tier, p.get('slug'), ids, reasons, tracked, series, latest, tok_by_id, label, start)
            base = apply_derived_baseline(alist, brain.baseline_for(obs), ev, tables)
            _card = ({
                'id': 'live-ping-%s' % re.sub(r'[^A-Za-z0-9_-]', '', str(pid))[:40], 'schema_version': brain.SCHEMA_VERSION,
                'live': True, 'kind': 'ping',
                'question': brain.ping_question(p.get('question'), names, hours, has_btc),
                'stage': stage, 'reached': reached, 'stage_rows': srows,
                'status': brain.status_line(stage, reached, ans, who), 'sources': srcs[:12], 'evidence': ev[:10],
                'baseline': base, 'horizon': {'hours': hours, 'start': iso(start)},
                'answer': ans, 'source_tables': tables, 'updated_at': iso(max(times)) if times else None,
            })
            live.append(finish_card(_card, tier, basis, alist, base))

    # ---- institutional events
    ev_cols = src.cols('fusion_v8.db', 'events')
    if 'id' in ev_cols:
        ec = [c for c in ('id', 'title', 'published', 'issued', 'evidence', 'slug') if c in ev_cols]
        order = 'issued' if 'issued' in ev_cols else 'rowid'
        bl_cols = src.cols('fusion_v8.db', 'baselines')
        for e in src.rows('fusion_v8.db', 'SELECT %s FROM events ORDER BY %s DESC LIMIT 12' % (', '.join('"%s"' % c for c in ec), order)):
            eid = e['id']
            tables = ['fusion_v8/events']
            start = to_epoch(e.get('issued'))
            times = [x for x in (start, to_epoch(e.get('published'))) if x]
            echoes, ech_cols = rows_for(src, 'fusion_v8.db', 'echoes', EVENT_COLS, eid)
            echoes = echoes or []
            if echoes:
                tables.append('fusion_v8/echoes')
            outs, _ = rows_for(src, 'fusion_v8.db', 'outcomes', EVENT_COLS, eid)
            outs = outs or []
            if outs:
                tables.append('fusion_v8/outcomes')
            lk, _ = rows_for(src, 'fusion_v8.db', 'links', EVENT_COLS, eid)
            if lk:
                tables.append('fusion_v8/links')
            bl, _ = rows_for(src, 'fusion_v8.db', 'baselines', EVENT_COLS, eid)
            if bl:
                tables.append('fusion_v8/baselines')
            fc, fcs = rows_for(src, 'learning.db', 'forecasts', EVENT_COLS, eid)
            fcp = [r for r in (fc or []) if has_pred(r, fcs)]
            if fcp:
                tables.append('learning/forecasts')
            ex, _ = rows_for(src, 'learning.db', 'examples', EVENT_COLS, eid)
            if ex:
                tables.append('learning/examples')
            probs = [r for r in echoes if r.get('prob') is not None]
            names, ids = [], []
            hint_rows = echoes + outs
            hint_tabs = []
            if not any(r.get('asset') for r in hint_rows):     # v1.2: other rows may still name the assets
                h_assets, hint_tabs = asset_hints([('fusion_v8/links', lk), ('learning/forecasts', fc), ('fusion_v8/baselines', bl)])
                hint_rows = [{'asset': a_} for a_ in h_assets]
            for r in hint_rows:
                a = r.get('asset')
                if not a:
                    continue
                n = label(a)
                if n not in names:
                    names.append(n)
                cid = resolve(a)
                if cid and cid not in ids:
                    ids.append(cid)
            hours = sorted(set(int(fnum(r['horizon'])) for r in echoes + outs if fnum(r.get('horizon')) is not None))
            measured = [r for r in outs if r.get('return_pct') is not None]
            stage_rows = {
                'curiosity': 'event #%s logged (fusion_v8/events)' % eid,
                'investigation': None,  # events have no observation rows in the evidence; never claimed
                'hypothesis': ('%d echo row(s)%s (fusion_v8/echoes%s)' % (len(echoes), (' and %d link row(s)' % len(lk)) if lk else '', ', links' if lk else '')) if (echoes or lk) else None,
                'prediction': ('%d echo row(s) with a probability (fusion_v8/echoes)' % len(probs)) if probs
                              else (('%d forecast row(s) with a probability (learning/forecasts)' % len(fcp)) if fcp else None),
                'outcome': ('%d measured return(s) (fusion_v8/outcomes)' % len(measured)) if measured else None,
                'lesson': ('%d learning example(s) (learning/examples)' % len(ex)) if ex else None,
            }
            stage, reached, srows = brain.stages_from_rows(stage_rows)
            ans = brain.answer_from_measures(
                [{'horizon': r.get('horizon'), 'return_pct': fnum(r.get('return_pct')), 'vs_btc_pp': None} for r in outs],
                now, start, hours)
            best = []
            if ans['state'] == 'measured':
                best = [r for r in measured if fnum(r.get('horizon')) == ans['horizon_h'] and round(fnum(r.get('return_pct')), 4) == ans['return_pct']]
                if best and best[0].get('asset'):
                    ans['text'] = '%s %s' % (label(best[0]['asset']), ans['text'][0].lower() + ans['text'][1:])
            who = label(best[0]['asset']) if ans['state'] == 'measured' and best and best[0].get('asset') else None
            evl = e.get('evidence')
            evd = []
            if evl:
                evd.append('Evidence: ' + EVIDENCE_TEXT.get(evl, brain.clip(str(evl).replace('_', ' '), 160)))
            else:
                evd.append('Evidence label not recorded')
            rels = sorted(set(brain.clip(r['relation'], 40) for r in echoes if r.get('relation')))
            if rels:
                evd.append('Echo relations: ' + ', '.join(rels[:4]))
            if echoes and not probs:
                evd.append('No directional estimate on any echo (shadow mode)')
            if bl:
                evd.append('%d baseline row(s) recorded (fusion_v8/baselines)' % len(bl))
            srcs = [{'type': 'news', 'endpoint_type': 'Institutional news discovery (not CoinGecko)', 'url': None,
                     'fetched_at': iso(e.get('published'))}]
            if echoes:
                srcs.append({'type': 'fusion', 'endpoint_type': 'Fusion echo rows', 'url': None, 'fetched_at': iso(start)})
            srcs += common_sources([i for i in ids if i != 'bitcoin'] or ids)
            if bl:
                base = {'kind': 'recorded', 'text': 'Baseline rows recorded (fusion_v8/baselines); how they are compared is not recorded in the export'}
            else:
                base = {'kind': 'not_recorded', 'text': 'Baseline not recorded'}
            for t_ in hint_tabs:
                if t_ not in tables:
                    tables.append(t_)
            if hint_tabs:
                evd.append('Assets named by ' + ', '.join(hint_tabs))
            evd.extend(recorded_baseline_lines(bl, label))
            tier, basis = brain.classify_category(e.get('title'), e.get('slug'), tracked)
            reasons = recorded_reasons(echoes, resolve, 'fusion_v8/echoes', 'Phoenix echo relation')
            for c_, t_ in recorded_reasons(lk, resolve, 'fusion_v8/links', 'Phoenix link').items():
                reasons[c_] = t_
            alist = build_assets(e.get('title'), tier, e.get('slug'), ids, reasons, tracked, series, latest, tok_by_id, label, start)
            base = apply_derived_baseline(alist, base, evd, tables)
            _card = ({
                'id': 'live-event-%s' % re.sub(r'[^A-Za-z0-9_-]', '', str(eid))[:40], 'schema_version': brain.SCHEMA_VERSION,
                'live': True, 'kind': 'event',
                'question': brain.event_question(e.get('title'), names, hours, False),
                'stage': stage, 'reached': reached, 'stage_rows': srows,
                'status': brain.status_line(stage, reached, ans, who), 'sources': srcs[:12], 'evidence': evd[:10],
                'baseline': base, 'horizon': {'hours': hours, 'start': iso(start)},
                'answer': ans, 'source_tables': tables, 'updated_at': iso(max(times)) if times else None,
            })
            live.append(finish_card(_card, tier, basis, alist, base))
    live.sort(key=lambda c: c['updated_at'] or '', reverse=True)
    return live[:24]


def illustrative():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'illustrative.json')
    d = json.load(open(p, encoding='utf-8'))
    return d['cards']


def worked_example(src, latest, series, resolve, label):
    """One ping traced end to end. Picks the newest ping that has a measured observation whose asset has
    stored price snapshots at both ends of its window."""
    oc = src.cols('pipeline.db', 'observations')
    if not {'ping', 'asset', 'horizon', 'return_pct'} <= set(oc):
        return None
    pings = src.rows('pipeline.db', 'SELECT id, question, detected, delta, "window" FROM pings ORDER BY detected DESC LIMIT 60') \
        if {'id', 'question', 'detected', 'delta', 'window'} <= set(src.cols('pipeline.db', 'pings')) else []
    for need_mech in (True, False):
        r = _worked(src, pings, latest, series, resolve, label, need_mech)
        if r:
            return r
    return None


def _worked(src, pings, latest, series, resolve, label, need_mech):
    for p in pings:
        obs = src.rows('pipeline.db', 'SELECT * FROM observations WHERE ping=? AND return_pct IS NOT NULL ORDER BY horizon DESC', (p['id'],))
        for o in obs:
            cid = resolve(o.get('asset'))
            if not cid or cid not in series:
                continue
            b0, b1 = to_epoch(o.get('baseline_ts')), to_epoch(o.get('end_ts'))
            s0, s1 = nearest(series[cid], b0), nearest(series[cid], b1)
            if not s0 or not s1:
                continue
            btc0 = nearest(series.get('bitcoin'), b0)
            btc1 = nearest(series.get('bitcoin'), b1)
            ass = src.rows('phoenix_v4.db', 'SELECT payload FROM assessments WHERE ping=? LIMIT 1', (p['id'],)) \
                if 'ping' in src.cols('phoenix_v4.db', 'assessments') else []
            v = load_json(ass[0]['payload']) if ass else None
            mech = None
            if isinstance(v, dict):
                for x in v.get('assets') or []:
                    if isinstance(x, dict) and resolve(x.get('asset')) == cid:
                        mech = x
            if need_mech and not mech:
                continue
            cg = 'https://www.coingecko.com/en/coins/' + cid
            sym = label(o.get('asset'))
            steps = [
                {'step': 'Ping', 'text': 'Polymarket odds moved on \u201c%s\u201d' % brain.clip(p.get('question'), 140),
                 'value': ('%+.2f pp in %s min' % (fnum(p['delta']) * 100, p['window'])) if fnum(p.get('delta')) is not None else 'not recorded',
                 'source': {'type': 'polymarket', 'endpoint_type': 'Polymarket contract snapshots (not CoinGecko)', 'url': None, 'fetched_at': iso(p.get('detected'))},
                 'table': 'pipeline/pings'},
                {'step': 'Phoenix', 'text': ('Phoenix linked it to %s: %s' % (sym, brain.clip(mech.get('mechanism'), 160))) if mech and mech.get('mechanism') else 'No Phoenix assessment row names this asset',
                 'value': ('direction: %s' % mech.get('direction')) if mech and mech.get('direction') else 'direction not recorded',
                 'source': {'type': 'phoenix', 'endpoint_type': 'Phoenix assessment', 'url': None, 'fetched_at': None},
                 'table': 'phoenix_v4/assessments'},
                {'step': 'Start price', 'text': '%s price at the start of the window (snapshot nearest baseline_ts %s)' % (sym, iso(b0) or 'not recorded'),
                 'value': '$%s' % fmt_price(s0[1]),
                 'source': {'type': 'coingecko', 'endpoint_type': 'coins/markets', 'url': cg, 'fetched_at': iso(s0[0])},
                 'table': 'signal_echo/price_snapshots'},
                {'step': 'End price', 'text': '%s price at the end of the %sh window (snapshot nearest end_ts %s)' % (sym, o.get('horizon'), iso(b1) or 'not recorded'),
                 'value': '$%s' % fmt_price(s1[1]),
                 'source': {'type': 'coingecko', 'endpoint_type': 'coins/markets', 'url': cg, 'fetched_at': iso(s1[0])},
                 'table': 'signal_echo/price_snapshots'},
                {'step': 'Outcome', 'text': 'Engine-recorded %sh return for %s (observation row, window end %s)' % (o.get('horizon'), sym, iso(b1) or 'not recorded'),
                 'value': ('%+.2f%%' % fnum(o['return_pct'])) + ((', %+.2f pp vs BTC' % fnum(o['vs_btc_pp'])) if fnum(o.get('vs_btc_pp')) is not None else ', BTC comparison not recorded'),
                 'source': {'type': 'phoenix', 'endpoint_type': 'Phoenix observation row (computed from CoinGecko prices)', 'url': cg, 'fetched_at': None},
                 'table': 'pipeline/observations'},
            ]
            recomputed = (s1[1] / s0[1] - 1) * 100 if s0[1] else None
            check = {'text': 'Recomputed by the kit from the two stored snapshots above (inferred check: the engine may use slightly different price points)',
                     'value': None if recomputed is None else round(recomputed, 4)}
            if btc0 and btc1 and btc0[1]:
                check['btc_value'] = round((btc1[1] / btc0[1] - 1) * 100, 4)
                check['btc_source'] = {'type': 'coingecko', 'endpoint_type': 'coins/markets', 'url': 'https://www.coingecko.com/en/coins/bitcoin', 'fetched_at': iso(btc1[0])}
            return {'ping_id': p['id'], 'asset': sym, 'coingecko_id': cid, 'horizon_h': fnum(o.get('horizon')),
                    'steps': steps, 'check': check,
                    'note': 'Observation returns are matched to CoinGecko price snapshots by asset and time (inferred link: the evidence lists both tables, not the code that joins them).'}
    return None


def fmt_price(v):
    if v >= 100:
        return '%.2f' % v
    if v >= 1:
        return '%.4f' % v
    return '%.6g' % v


def build(root, doc, now=None):
    now = now or time.time()
    src = Src(root)
    try:
        latest, series = price_data(src)
        ctx = context(src)
        toks, symmap = tokens(src, ctx, latest)
        known = set(latest)
        if 'coingecko_id' in src.cols('signal_echo.db', 'registry'):
            known |= set(r['coingecko_id'] for r in src.rows('signal_echo.db', 'SELECT coingecko_id FROM registry') if r['coingecko_id'])
        resolve, label = resolver(known, symmap)
        g = ctx['groups']
        feeds = []
        for key, lab, eps, ref in FEEDS:
            if key == 'prices':
                ti = src.table_info('signal_echo.db', 'price_snapshots', 'ts')
                feeds.append({'key': key, 'label': lab, 'endpoint_types': eps, 'code_ref': ref, 'table': ti['table'],
                              'rows': ti['rows'], 'last_fetch': ti['last'], 'coins': len(series),
                              'basis': 'inferred: price_snapshots (coingecko_id, ts, price, volume_24h) matches the /coins/markets call in market_data.py'})
            elif key == 'history':
                ti = src.table_info('history_v5.db', 'cases')
                feeds.append({'key': key, 'label': lab, 'endpoint_types': eps, 'code_ref': ref, 'table': ti['table'],
                              'rows': ti['rows'], 'last_fetch': ti['last'],
                              'basis': 'inferred: history cases are built from /coins/{id}/market_chart/range (history_v5.py)'})
            else:
                G = g.get(key, {})
                f = {'key': key, 'label': lab, 'endpoint_types': eps, 'code_ref': ref, 'table': 'market_context/context_snapshots',
                     'rows': G.get('rows', 0), 'last_fetch': G.get('last'),
                     'basis': 'evidence: payloads stored in context_snapshots; grouped by the stored endpoint label'}
                if key == 'solana_pools':
                    f['parts'] = dict((k, {'rows': g.get('solana_pools:' + k, {}).get('rows', 0), 'last_fetch': g.get('solana_pools:' + k, {}).get('last')})
                                      for k in ('token_pools', 'trending_pools', 'new_pools'))
                feeds.append(f)
        if g.get('other'):
            feeds.append({'key': 'other', 'label': 'Other stored context', 'endpoint_types': [], 'code_ref': None,
                          'table': 'market_context/context_snapshots', 'rows': g['other']['rows'], 'last_fetch': g['other']['last'],
                          'basis': 'endpoint label not matched to a known CoinGecko endpoint type'})

        def ti(db, t, col=None):
            return src.table_info(db, t, col)
        obs_h = {}
        if {'horizon'} <= set(src.cols('pipeline.db', 'observations')):
            ecol = 'end_ts' if 'end_ts' in src.cols('pipeline.db', 'observations') else None
            for r in src.rows('pipeline.db', 'SELECT horizon, count(*) AS n%s FROM observations GROUP BY horizon' % (', max(end_ts) AS last' if ecol else '')):
                if fnum(r['horizon']) is None:
                    continue
                obs_h[str(int(fnum(r['horizon'])))] = {'rows': r['n'], 'last': iso(r.get('last'))}
        scores = src.count('learning.db', 'scores')
        stats = doc.get('stats') or {}
        pipeline = {
            'inputs': {'coingecko_prices': ti('signal_echo.db', 'price_snapshots', 'ts'),
                       'coingecko_context': {'table': 'market_context/context_snapshots', 'rows': ctx['rows'], 'last': ctx['last'], 'errors': ctx['errors']},
                       'polymarket': ti('signal_echo.db', 'contract_snapshots'),
                       'news': ti('institutional.db', 'news'), 'world': ti('world_intel.db', 'events')},
            'phoenix': {'assessments': ti('phoenix_v4.db', 'assessments')},
            'signals': {'pings': ti('pipeline.db', 'pings', 'detected'), 'events': ti('fusion_v8.db', 'events', 'issued'),
                        'echoes': ti('fusion_v8.db', 'echoes'), 'links': ti('fusion_v8.db', 'links')},
            'outcomes': {'observations': ti('pipeline.db', 'observations', 'end_ts'), 'by_horizon': obs_h,
                         'institutional_outcomes': ti('fusion_v8.db', 'outcomes'), 'history_cases': ti('history_v5.db', 'cases')},
            'learning': {'examples': ti('learning.db', 'examples'), 'forecasts': ti('learning.db', 'forecasts'), 'scores': ti('learning.db', 'scores')},
        }
        cards = build_cards(src, now, latest, series, toks, resolve, label)
        ill = illustrative()
        prov = {
            'schema_version': 1,
            'generated_by': KIT,
            'generated_at': iso(now),
            'attribution': ATTRIBUTION,
            'coingecko': {'plan': 'CoinGecko Pro API (paid plan; key kept on the server, never published)',
                          'how': 'Endpoint TYPES only. No base URL, query parameters or keys are published.'},
            'feeds': feeds,
            'solana': {'network': 'solana', 'tokens': toks, 'mints': None,
                       'trending_pools': ctx['trending_pools'], 'new_pools': ctx['new_pools']},
            'pipeline': pipeline,
            'shadow': {
                'directional_estimates': stats.get('directional_estimates'),
                'scores': scores,
                'forecasts': pipeline['learning']['forecasts']['rows'],
                'condition': 'forward scoring disabled pending issuance-aligned prices',
                'condition_source': 'Phoenix V6 code, quoted in the 10 Dec evidence run',
                'text': 'Scoring starts when forward scoring is switched on with issuance-aligned prices (prices taken at the moment each estimate is issued). Until then nothing is scored.',
            },
            'worked_example': worked_example(src, latest, series, resolve, label),
            'brain': {'schema_version': brain.SCHEMA_VERSION, 'title': 'Inside Phoenix', 'live': cards, 'illustrative': ill},
            'categories': brain.category_block(cards),
            'category_order': brain.CATEGORY_IDS,
            'categories_note': {'control': brain.CONTROL_NOTE, 'fallback': brain.FALLBACK_BASIS,
                                'how': 'Fixed keyword rules on the market title; same title, same category. Display only: what Phoenix collects is unchanged.'},
            'lessons': brain.lessons_block(scores),
            'forecasts': forecast_facts(src, stats),
        }
        st = brain.solana_stats(prov['solana'])
        prov['solana']['mints'] = brain.solana_token_count(prov['solana'])     # kept from v1.1: the number of registry entries
        prov['solana'].update(st)
        return prov
    finally:
        src.close()


def diagnose(root):
    """Read-only report (databases opened mode=ro, nothing written): are assets and baseline prices really missing, or do
    they exist and the exporter just does not surface them?"""
    src = Src(root)
    try:
        print('== data check (read-only; every database opened with mode=ro, nothing written, nothing fetched) ==')

        def cols(db, t):
            cs = src.cols(db, t)
            print('   %s: %s' % (tname(db, t), ('%d rows; columns: %s' % (src.count(db, t), ', '.join(cs))) if cs else 'table not found'))
            return cs
        print('ASSETS')
        pc = cols('pipeline.db', 'pings')
        oc = cols('pipeline.db', 'observations')
        ac = cols('phoenix_v4.db', 'assessments')
        fc = cols('learning.db', 'forecasts')
        lc = cols('fusion_v8.db', 'links')
        ec = cols('fusion_v8.db', 'echoes')
        bc = cols('fusion_v8.db', 'baselines')
        cols('fusion_v8.db', 'events')
        cols('fusion_v8.db', 'outcomes')
        pc2 = cols('signal_echo.db', 'price_snapshots')
        recent = [r['id'] for r in src.rows('pipeline.db', 'SELECT id FROM pings ORDER BY %s DESC LIMIT 400' % ('detected' if 'detected' in pc else 'rowid'))] if 'id' in pc else []
        with_obs = set(r['p'] for r in src.rows('pipeline.db', 'SELECT DISTINCT ping AS p FROM observations')) if 'ping' in oc else set()
        with_ass = set(r['p'] for r in src.rows('phoenix_v4.db', 'SELECT DISTINCT ping AS p FROM assessments')) if 'ping' in ac else set()
        pk = link_col(fc, PING_COLS)
        with_fc = set(r['p'] for r in src.rows('learning.db', 'SELECT DISTINCT "%s" AS p FROM forecasts' % pk)) if pk and 'asset' in fc else set()
        lk = link_col(lc, PING_COLS)
        with_lk = set(r['p'] for r in src.rows('fusion_v8.db', 'SELECT DISTINCT "%s" AS p FROM links' % lk)) if lk and 'asset' in lc else set()
        none = [i for i in recent if i not in with_obs and i not in with_ass and i not in with_fc and i not in with_lk]
        print('   newest %d pings: %d have observation rows (asset named), %d have a Phoenix assessment, %d have an asset in learning/forecasts, %d in fusion_v8/links; %d have NO asset source anywhere'
              % (len(recent), len([i for i in recent if i in with_obs]), len([i for i in recent if i in with_ass]),
                 len([i for i in recent if i in with_fc]), len([i for i in recent if i in with_lk]), len(none)))
        print('   observation rows with an asset: %s of %s' % (src.rows('pipeline.db', 'SELECT count(*) AS n FROM observations WHERE asset IS NOT NULL AND asset <> ""')[0]['n'] if 'asset' in oc else 'n/a (no asset column)',
                                                              src.count('pipeline.db', 'observations')))
        print('BASELINE PRICES')
        latest, series = price_data(src)
        obs_b = src.rows('pipeline.db', 'SELECT asset, baseline_ts FROM observations WHERE baseline_ts IS NOT NULL ORDER BY rowid DESC LIMIT 300') if {'asset', 'baseline_ts'} <= set(oc) else []
        known = set(latest)
        resolve, _label = resolver(known, {})
        hit = 0
        for r in obs_b:
            cid = resolve(r['asset'])
            if cid and nearest(series.get(cid), to_epoch(r['baseline_ts'])):
                hit += 1
        print('   observation rows carry baseline_ts (a TIME, not a price): %d of the newest %d also have a stored CoinGecko snapshot (signal_echo/price_snapshots, within 2h) = a baseline PRICE that exists but v1.1 did not show'
              % (hit, len(obs_b)))
        pcs = [c for c in bc if c.lower() in PRICE_COLS]
        print('   fusion_v8/baselines: %s' % ('has price-like column(s): ' + ', '.join(pcs) if pcs else 'no price-like column (%s)' % (', '.join(bc) or 'table not found')))
        print('FORECASTS')
        pcs = pred_cols(fc)
        print('   learning/forecasts direction/probability columns: %s; asset column: %s; ping link: %s'
              % (', '.join(pcs) or 'none', 'yes' if 'asset' in fc else 'no', pk or 'none'))
        f = forecast_facts(src, {})
        print('   %s' % f['line'])
        print('REASONS (is a per-asset reason or keyword stored?)')
        for db, t in (('fusion_v8.db', 'links'), ('fusion_v8.db', 'echoes')):
            cs = src.cols(db, t)
            rc = [c for c in cs if c in REASON_COLS]
            print('   %s: asset column %s; reason-like columns: %s' % (tname(db, t), 'yes' if 'asset' in cs else 'no', ', '.join(rc) or 'none'))
        print('SOLANA POOLS (v1.1 rule = highest liquidity on either side; v1.2 = this mint must be the base token)')
        ctx = context(src)
        changed = 0
        for r in src.rows('signal_echo.db', 'SELECT coingecko_id, solana_mint FROM registry') if {'coingecko_id', 'solana_mint'} <= set(src.cols('signal_echo.db', 'registry')) else []:
            mint = (r.get('solana_mint') or '').strip()
            cid = (r.get('coingecko_id') or '').strip()
            if not B58.match(mint):
                continue
            tp = ctx['token_pools'].get(cid) or ctx['token_pools'].get(mint)
            new, old_ = pool_choice((tp or {}).get('pools') or [], mint)
            nm = lambda p: (p['name'] if p else 'none')
            if nm(new) != nm(old_):
                changed += 1
                print('   %s: v1.1 would show "%s", v1.2 shows "%s"' % (cid, nm(old_), nm(new)))
        print('   %d registry entr%s would show a different pool now' % (changed, 'y' if changed == 1 else 'ies'))
        print('VERDICT')
        print('   assets: %s' % ('every newest ping has an asset source' if not none else '%d of the newest %d pings have no asset anywhere: that is genuinely not recorded (cards say so and point to phase 2)' % (len(none), len(recent))))
        print('   baseline price: %s' % ('exists in price_snapshots for %d of %d baselines: the cards now show it' % (hit, len(obs_b)) if hit else 'no stored snapshot near any baseline_ts: not recorded (cards say so and point to phase 2)'))
        return 0
    finally:
        src.close()


def main(argv):
    dry = False
    if argv and argv[0] == '--diagnose':
        if len(argv) != 2:
            print('usage: enrich.py --diagnose <source dir>')
            return 2
        return diagnose(argv[1])
    if argv and argv[0] == '--dry-run':
        dry = True
        argv = argv[1:]
    if len(argv) != 2:
        print('usage: enrich.py [--dry-run] <source dir> <data.json>')
        return 2
    root, out = argv
    try:
        raw = open(out, 'rb').read()
        doc = json.loads(raw.decode('utf-8'))
        if not isinstance(doc, dict) or 'stats' not in doc:
            raise ValueError('not an export')
    except Exception as e:  # noqa: BLE001
        print('FAIL: enrich: cannot read the export (%s)' % type(e).__name__)
        return 3
    doc.pop('provenance', None)
    try:
        prov = build(root, doc)
    except Exception as e:  # noqa: BLE001
        print('FAIL: enrich: could not build provenance (%s: %s) - export left as it was' % (type(e).__name__, brain.clip(str(e), 120)))
        return 4
    pj = json.dumps(prov, allow_nan=False, separators=(',', ':'))
    probs = brain.validate_brain(prov['brain'])
    if probs:
        print('FAIL: enrich: question cards do not match the schema: ' + '; '.join(probs[:5]))
        return 5
    if len(pj) > MAX_PROVENANCE:
        print('FAIL: enrich: provenance is %d bytes (cap %d) - export left as it was' % (len(pj), MAX_PROVENANCE))
        return 5
    s = prov['solana']
    print('-> provenance: %d bytes; %d feeds; %d Solana tokens (%d with a top pool); %d live question cards, %d illustrative; worked example: %s'
          % (len(pj), len(prov['feeds']), s['mints'], sum(1 for t in s['tokens'] if t['top_pool']), len(prov['brain']['live']),
             len(prov['brain']['illustrative']), 'yes' if prov['worked_example'] else 'none found'))
    print('-> solana: %s' % s['summary'])
    print('-> categories: ' + ', '.join('%s %d' % (c['label'], c['count']) for c in prov['categories']))
    print('-> forecasts: ' + prov['forecasts']['line'])
    if dry:
        print('PASS: enrich dry run (nothing written)')
        return 0
    doc['provenance'] = prov
    tmp = os.path.join(os.path.dirname(os.path.abspath(out)), '.data.enrich.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(doc, allow_nan=False))
    os.chmod(tmp, os.stat(out).st_mode & 0o777)
    os.replace(tmp, out)
    print('PASS: provenance merged into data.json')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
