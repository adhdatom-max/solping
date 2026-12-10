#!/usr/bin/env python3
"""brain.py - "Inside Phoenix" question cards (sol-ping-showcase-kit-v1.2; Python 3.9+, standard library only).

Pure functions, no database access, no network: enrich.py reads the rows (read-only) and hands them in.
Every question is a fixed TEMPLATE filled from existing engine rows. Nothing here asks a model, calls
CoinGecko or guesses a value: when a row lacks a field, the wording says so ("baseline not recorded").

Card shape (schema_version 1) - the same shape a future persistent hypothesis engine can write:
  id             "live-ping-<n>" | "live-event-<n>" | "example-<slug>"
  schema_version 1
  live           true = built from real engine rows; false = ILLUSTRATIVE example (static file)
  kind           "ping" | "event" | "example"
  question       plain-English question (templated)
  stage          highest lifecycle stage that has a real row (live) | null (example)
  reached        list of stages that have a real row, in lifecycle order ([] for examples)
  stage_rows     {stage: "which rows prove it"} for every reached stage ({} for examples)
  status         plain-English status line
  sources        [{type, endpoint_type | pool, url|null, fetched_at|null}]
  evidence       [plain-English lines]
  baseline       {kind: "btc"|"own_prior"|"recorded"|"not_recorded"|"example", text}
  horizon        {hours: [int...], start: ISO-8601 UTC|null}   (client counts down from start)
  answer         {state: "measured"|"watching"|"unmeasured"|"not_recorded"|"example", text,
                  horizon_h|null, return_pct|null, vs_btc_pp|null}
  source_tables  ["db/table", ...] (no file names)  ([] for examples)
  updated_at     ISO-8601 UTC of the newest row used | null (examples)
Optional keys (v1.2, presentation only; the card is valid with or without them, live cards always carry category):
  category       one of CATEGORY_IDS - chosen by fixed keyword rules on the market title (classify_category), never a model
  category_basis plain-English reason: the keyword that matched, or "no keyword matched"
  notes          [short honest notes], e.g. "assets not recorded ... arrives in phase 2"
  coingecko      [{id, symbol, url, via}] tracked CoinGecko ids this question maps to (real mapping only):
                 via "named in the title" (the title names a tracked asset) or "engine row" (Phoenix's own rows name it)
"""
import re

SCHEMA_VERSION = 1
STAGES = ['curiosity', 'investigation', 'hypothesis', 'prediction', 'outcome', 'lesson']
STAGE_LABEL = {'curiosity': 'Curiosity', 'investigation': 'Investigation', 'hypothesis': 'Hypothesis',
               'prediction': 'Prediction', 'outcome': 'Outcome', 'lesson': 'Lesson'}
CARD_KEYS = ['id', 'schema_version', 'live', 'kind', 'question', 'stage', 'reached', 'stage_rows', 'status',
             'sources', 'evidence', 'baseline', 'horizon', 'answer', 'source_tables', 'updated_at']
OPTIONAL_CARD_KEYS = ['category', 'category_basis', 'notes', 'assets']
ANSWER_STATES = ('measured', 'watching', 'unmeasured', 'not_recorded', 'example')
BASELINE_KINDS = ('btc', 'own_prior', 'recorded', 'derived', 'not_recorded', 'example')
SOURCE_TYPES = ('coingecko', 'geckoterminal_pool', 'polymarket', 'phoenix', 'fusion', 'news')
URL_OK = re.compile(r'^https://(www\.coingecko\.com|www\.geckoterminal\.com|solscan\.io)/[A-Za-z0-9/_.\-]*$')
WHY_SOURCES = ('phoenix', 'rule-map', 'none')
LESSON_PENDING = 'pending until scored'
ISO = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
ISO_ANY = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}')
ID_OK = re.compile(r'^(live-(ping|event)-[A-Za-z0-9_-]{1,40}|example-[a-z0-9-]{1,40})$')
TABLE_OK = re.compile(r'^[a-z0-9_]+/[a-z0-9_]+$')
MAX_Q = 160


def clip(s, n=MAX_Q):
    s = ' '.join(str(s).split())
    return s if len(s) <= n else s[:n - 1].rstrip() + '\u2026'


def fmt_pct(v):
    return '%+.2f%%' % v


def fmt_pp(v):
    return '%+.2f pp' % v


def join_names(names):
    names = [n for n in names if n]
    if not names:
        return ''
    if len(names) == 1:
        return names[0]
    if len(names) > 4:
        return ', '.join(names[:4]) + ' and %d more' % (len(names) - 4)
    return ', '.join(names[:-1]) + ' and ' + names[-1]


def hz_text(hours):
    hours = sorted(set(int(h) for h in hours if h is not None))
    if not hours:
        return None
    return join_names(['%dh' % h for h in hours]).replace(' and ', ' / ').replace(', ', ' / ')


# ---------------------------------------------------------------- stages
def stages_from_rows(rows):
    """rows: dict of stage -> description string (or None/'' when no row exists).
    A stage is reached ONLY if its own row exists. Returns (stage, reached, stage_rows)."""
    reached = [s for s in STAGES if rows.get(s)]
    stage_rows = dict((s, rows[s]) for s in reached)
    return (reached[-1] if reached else None), reached, stage_rows


def status_line(stage, reached, answer, asset=None):
    if answer and answer.get('state') == 'measured':
        who = (asset + ' ') if asset else ''
        if answer.get('vs_btc_pp') is not None:
            s = 'Measured: %s%s vs BTC at %dh' % (who, fmt_pp(answer['vs_btc_pp']), answer['horizon_h'])
        else:
            s = 'Measured: %s%s at %dh (no BTC baseline recorded)' % (who, fmt_pct(answer['return_pct']), answer['horizon_h'])
        if 'lesson' in reached:
            s += '; learning example stored'
        return s
    if not reached:
        return 'No engine row yet'
    if 'prediction' in reached:
        return 'Prediction recorded; waiting for a measured outcome'
    if 'hypothesis' in reached:
        return 'Hypothesis recorded; awaiting sufficient evidence'
    if 'investigation' in reached:
        return 'Monitoring market behaviour'
    return 'Awaiting sufficient evidence'


# ---------------------------------------------------------------- answers
def answer_from_measures(measures, now_epoch, start_epoch, hours):
    """measures: list of {horizon, return_pct, vs_btc_pp} rows (any may be None).
    Picks the longest horizon that has a measured return. Never invents a number."""
    got = [m for m in measures if m.get('return_pct') is not None and m.get('horizon') is not None]
    if got:
        m = sorted(got, key=lambda x: (int(x['horizon']), x.get('vs_btc_pp') is not None))[-1]
        h = int(m['horizon'])
        if m.get('vs_btc_pp') is not None:
            text = 'Measured at %dh: %s, %s vs BTC' % (h, fmt_pct(m['return_pct']), fmt_pp(m['vs_btc_pp']))
        else:
            text = 'Measured at %dh: %s (BTC comparison not recorded)' % (h, fmt_pct(m['return_pct']))
        return {'state': 'measured', 'text': text, 'horizon_h': h, 'return_pct': round(float(m['return_pct']), 4),
                'vs_btc_pp': None if m.get('vs_btc_pp') is None else round(float(m['vs_btc_pp']), 4)}
    if start_epoch is None or not hours:
        return {'state': 'not_recorded', 'text': 'No measurement recorded yet (start time or horizon not recorded)',
                'horizon_h': None, 'return_pct': None, 'vs_btc_pp': None}
    open_h = [h for h in hours if start_epoch + h * 3600 > now_epoch]
    if open_h:
        return {'state': 'watching', 'text': 'Watching: the %dh window is still open' % max(open_h),
                'horizon_h': max(open_h), 'return_pct': None, 'vs_btc_pp': None}
    return {'state': 'unmeasured', 'text': 'Window closed; no measured return recorded',
            'horizon_h': max(hours), 'return_pct': None, 'vs_btc_pp': None}


# ---------------------------------------------------------------- templates
def ping_question(q, assets, hours, has_btc):
    subject = ('the Polymarket move on \u201c%s\u201d' % clip(q, 110)) if q else 'this Polymarket move (question text not recorded)'
    if assets:
        tgt = join_names(["%s's price" % a for a in assets[:3]]) + (' (and %d more)' % (len(assets) - 3) if len(assets) > 3 else '')
    else:
        tgt = 'any tracked coin (assets not recorded)'
    vs = ' more than BTC' if has_btc else ''
    h = hz_text(hours)
    when = (' within %s' % h) if h else ' (horizon not recorded)'
    return clip('Is %s echoing in %s%s%s?' % (subject, tgt, vs, when), 240)


def event_question(title, assets, hours, has_btc):
    subject = ('\u201c%s\u201d' % clip(title, 110)) if title else 'this institutional event (title not recorded)'
    tgt = join_names(assets[:3]) + (' (and %d more)' % (len(assets) - 3) if len(assets) > 3 else '') if assets else 'any tracked coin (assets not recorded)'
    vs = ' more than BTC' if has_btc else ''
    h = hz_text(hours)
    when = (' within %s' % h) if h else ' (horizon not recorded)'
    return clip('Does %s move %s%s%s?' % (subject, tgt, vs, when), 240)


def baseline_for(measures, baseline_note=None):
    if any(m.get('vs_btc_pp') is not None for m in measures):
        return {'kind': 'btc', 'text': 'BTC over the same window (vs_btc_pp in the observation rows)'}
    if any(m.get('baseline_ts') for m in measures):
        return {'kind': 'own_prior', 'text': "The asset's own price at the start of the window (baseline_ts)"}
    return {'kind': 'not_recorded', 'text': baseline_note or 'Baseline not recorded'}


# ---------------------------------------------------------------- validation
def _str_or_none(v):
    return v is None or isinstance(v, str)


def validate_asset(x):
    """One 'Which assets could this affect, and why?' entry (v1.2). Four rows on the page: why / market context /
    measured echo / lesson. The echo is never filled from the 24h market change."""
    p = []
    keys = ['echo', 'id', 'lesson', 'market', 'solana', 'symbol', 'url', 'why']
    if not isinstance(x, dict) or sorted(x) != keys:
        return ['keys']
    if not isinstance(x['id'], str) or not re.match(r'^[a-z0-9-]{1,80}$', x['id']):
        p.append('id')
    elif x['url'] != 'https://www.coingecko.com/en/coins/' + x['id']:
        p.append('url')
    if not isinstance(x['symbol'], str):
        p.append('symbol')
    w = x['why']
    if not isinstance(w, dict) or sorted(w) != ['source', 'text'] or w['source'] not in WHY_SOURCES or not isinstance(w['text'], str) or not w['text']:
        p.append('why')
    m = x['market']
    if m is not None:
        if not isinstance(m, dict) or sorted(m) != ['at', 'change_24h_note', 'change_24h_pct', 'price_usd'] \
                or not isinstance(m['price_usd'], (int, float)) or not (isinstance(m['at'], str) and ISO.match(m['at'])) \
                or not (m['change_24h_pct'] is None or isinstance(m['change_24h_pct'], (int, float))) or not isinstance(m['change_24h_note'], str):
            p.append('market')
    e = x['echo']
    if not isinstance(e, dict) or sorted(e) != ['baseline', 'change_pct', 'label', 'latest_at', 'state', 'text'] \
            or e['state'] not in ('measured', 'unavailable') or not isinstance(e['text'], str) or e['label'] != ECHO_LABEL:
        p.append('echo')
    else:
        if e['state'] == 'measured' and (not isinstance(e['change_pct'], (int, float)) or not isinstance(e['baseline'], dict)):
            p.append('echo measured without a value')
        if e['state'] == 'unavailable' and (e['change_pct'] is not None or e['text'] != ECHO_UNAVAILABLE):
            p.append('echo unavailable but filled')
        if isinstance(e['baseline'], dict) and (sorted(e['baseline']) != ['at', 'derived_by', 'price_usd', 'relation', 'text']
                                                or e['baseline']['derived_by'] != 'showcase'):
            p.append('echo baseline')
        if m is not None and e['change_pct'] is not None and m['change_24h_pct'] is not None and e['state'] != 'measured':
            p.append('24h change used as echo')
    if x['lesson'] != LESSON_PENDING:
        p.append('lesson')
    sol = x['solana']
    if sol is not None:
        if not isinstance(sol, dict) or sorted(sol) != ['mint', 'pool', 'pool_note', 'solscan'] or not isinstance(sol['mint'], str) \
                or not (isinstance(sol['solscan'], str) and URL_OK.match(sol['solscan'])):
            p.append('solana')
        elif sol['pool'] is not None and (not isinstance(sol['pool'], dict) or sorted(sol['pool']) != ['dex', 'fetched_at', 'name', 'reserve_usd', 'url', 'volume_24h_usd']
                                          or not (isinstance(sol['pool'].get('url'), str) and URL_OK.match(sol['pool']['url']))):
            p.append('solana pool')
    return p


ECHO_LABEL = 'Measured Echo'
ECHO_UNAVAILABLE = 'window open / no baseline'

# ------------------------------------------------------------------ UK time + nearest-snapshot baseline (v1.2)
AFTER_TOLERANCE_S = 600        # a snapshot up to 10 minutes AFTER the event time may be used (always labelled "after")
BEFORE_WINDOW_S = 7200         # preferred: the newest snapshot AT OR BEFORE the event time, no more than 2 hours earlier


def _last_sunday(year, month):
    import datetime as _d
    d = _d.date(year, month, 31)
    while d.weekday() != 6:
        d -= _d.timedelta(days=1)
    return d


def uk_clock(epoch):
    """('20:32', 'GMT' | 'BST') for a UTC epoch, UK rules (BST from the last Sunday of March 01:00 UTC to the last Sunday of
    October 01:00 UTC). Pure arithmetic, no time-zone database needed."""
    import datetime as _d
    u = _d.datetime.fromtimestamp(epoch, _d.timezone.utc)
    start = _d.datetime.combine(_last_sunday(u.year, 3), _d.time(1, 0), _d.timezone.utc)
    end = _d.datetime.combine(_last_sunday(u.year, 10), _d.time(1, 0), _d.timezone.utc)
    bst = start <= u < end
    t = u + _d.timedelta(hours=1 if bst else 0)
    return t.strftime('%H:%M'), ('BST' if bst else 'GMT')


def uk_stamp(epoch):
    """'10 Dec 20:32 GMT' (UK time) for a UTC epoch."""
    import datetime as _d
    hm, zone = uk_clock(epoch)
    u = _d.datetime.fromtimestamp(epoch + (3600 if zone == 'BST' else 0), _d.timezone.utc)
    return '%d %s %s %s' % (u.day, u.strftime('%b'), hm, zone)


def rel_event_text(snap_epoch, event_epoch):
    d = int(round(snap_epoch - event_epoch))
    if abs(d) < 30:
        return 'at event time'
    n = abs(d) // 60
    amount = ('%d min' % n) if n < 120 else ('%dh %02dm' % (n // 60, n % 60))
    return '%s %s event' % (amount, 'after' if d > 0 else 'before')


def pick_baseline(points, event_epoch):
    """points = [(epoch, price)] sorted. Rule: the newest snapshot at or before the event time and at most 2 hours earlier;
    only if there is none, the nearest snapshot up to 10 minutes after the event (labelled "after"). None otherwise."""
    if event_epoch is None or not points:
        return None
    before = [x for x in points if event_epoch - BEFORE_WINDOW_S <= x[0] <= event_epoch]
    if before:
        return before[-1]
    after = [x for x in points if event_epoch < x[0] <= event_epoch + AFTER_TOLERANCE_S]
    return after[0] if after else None


def baseline_label(snap_epoch, event_epoch):
    hm, zone = uk_clock(snap_epoch)
    return 'nearest CoinGecko snapshot %s %s, %s' % (hm, zone, rel_event_text(snap_epoch, event_epoch))


def validate_card(c):
    """Returns a list of problems (empty = valid)."""
    p = []
    if not isinstance(c, dict):
        return ['card is not an object']
    if not (set(CARD_KEYS) <= set(c) <= set(CARD_KEYS) | set(OPTIONAL_CARD_KEYS)):
        p.append('keys %s != schema' % sorted(set(c) ^ set(CARD_KEYS)))
        return p
    if 'category' in c and c['category'] not in CATEGORY_IDS:
        p.append('category %r' % (c['category'],))
    if 'category_basis' in c and (not isinstance(c['category_basis'], str) or len(c['category_basis']) > 160):
        p.append('category_basis')
    if 'assets' in c:
        al = c['assets']
        if not isinstance(al, list) or len(al) > MAX_LINKED:
            p.append('assets')
        else:
            for x in al:
                for y in validate_asset(x):
                    p.append('asset: ' + y)
    if 'notes' in c and (not isinstance(c['notes'], list) or len(c['notes']) > 4
                         or any(not isinstance(n, str) or not n or len(n) > 240 for n in c['notes'])):
        p.append('notes')
    if c['schema_version'] != SCHEMA_VERSION:
        p.append('schema_version')
    if not isinstance(c['id'], str) or not ID_OK.match(c['id']):
        p.append('id %r' % c['id'])
    if not isinstance(c['live'], bool):
        p.append('live not bool')
    if c['kind'] not in ('ping', 'event', 'example'):
        p.append('kind')
    if not isinstance(c['question'], str) or not c['question'].strip() or len(c['question']) > 240:
        p.append('question')
    if not isinstance(c['status'], str) or not c['status']:
        p.append('status')
    if not isinstance(c['reached'], list) or any(s not in STAGES for s in c['reached']) \
            or c['reached'] != [s for s in STAGES if s in c['reached']]:
        p.append('reached')
    if not isinstance(c['stage_rows'], dict) or sorted(c['stage_rows']) != sorted(c['reached'] or []) \
            or any(not isinstance(v, str) or not v for v in c['stage_rows'].values()):
        p.append('stage_rows')
    if not isinstance(c['evidence'], list) or any(not isinstance(e, str) for e in c['evidence']) or len(c['evidence']) > 10:
        p.append('evidence')
    b = c['baseline']
    if not isinstance(b, dict) or sorted(b) != ['kind', 'text'] or b.get('kind') not in BASELINE_KINDS or not isinstance(b.get('text'), str):
        p.append('baseline')
    hz = c['horizon']
    if not isinstance(hz, dict) or sorted(hz) != ['hours', 'start'] or not isinstance(hz.get('hours'), list) \
            or any(not isinstance(h, int) or isinstance(h, bool) or h <= 0 for h in hz.get('hours') or []) \
            or not (hz.get('start') is None or (isinstance(hz.get('start'), str) and ISO.match(hz['start']))):
        p.append('horizon')
    a = c['answer']
    if not isinstance(a, dict) or sorted(a) != ['horizon_h', 'return_pct', 'state', 'text', 'vs_btc_pp'] \
            or a.get('state') not in ANSWER_STATES or not isinstance(a.get('text'), str):
        p.append('answer')
    else:
        for k in ('return_pct', 'vs_btc_pp'):
            if a[k] is not None and not isinstance(a[k], (int, float)):
                p.append('answer.' + k)
        if a['state'] == 'measured' and a['return_pct'] is None:
            p.append('answer measured without a value')
        if a['state'] != 'measured' and (a['return_pct'] is not None or a['vs_btc_pp'] is not None):
            p.append('answer has a value but is not measured')
    if not isinstance(c['sources'], list) or len(c['sources']) > 12:
        p.append('sources')
    else:
        for s in c['sources']:
            if not isinstance(s, dict) or s.get('type') not in SOURCE_TYPES:
                p.append('source type'); continue
            keys = set(s)
            if not (keys == {'type', 'endpoint_type', 'url', 'fetched_at'} or keys == {'type', 'pool', 'url', 'fetched_at'}):
                p.append('source keys %s' % sorted(keys)); continue
            if s['url'] is not None and not (isinstance(s['url'], str) and URL_OK.match(s['url'])):
                p.append('source url %r' % s['url'])
            if not (s['fetched_at'] is None or (isinstance(s['fetched_at'], str) and ISO.match(s['fetched_at']))):
                p.append('source fetched_at')
            v = s.get('endpoint_type', s.get('pool'))
            if not isinstance(v, str) or not v or '?' in v or '://' in v or 'api' in v.lower().split('/')[0:1]:
                p.append('source endpoint/pool %r' % v)
    if not isinstance(c['source_tables'], list) or any(not isinstance(t, str) or not TABLE_OK.match(t) for t in c['source_tables']):
        p.append('source_tables')
    if not _str_or_none(c['updated_at']) or (c['updated_at'] is not None and not ISO.match(c['updated_at'])):
        p.append('updated_at')
    if c['live'] is True:
        if 'category' not in c:
            p.append('live card without a category')
        if c['kind'] == 'example' or not c['id'].startswith('live-'):
            p.append('live card with example id/kind')
        if not c['reached'] or c['stage'] != c['reached'][-1]:
            p.append('live stage must be the highest reached stage')
        if not c['source_tables']:
            p.append('live card without source tables')
        if c['answer']['state'] == 'example' or c['baseline']['kind'] == 'example':
            p.append('live card with example answer/baseline')
    elif c['live'] is False:
        if any(k in c for k in OPTIONAL_CARD_KEYS):
            p.append('example card has a category or notes')
        if c['kind'] != 'example' or not c['id'].startswith('example-'):
            p.append('example card with live id/kind')
        if c['stage'] is not None or c['reached'] or c['stage_rows']:
            p.append('example card has a stage')
        if c['source_tables'] or c['updated_at'] is not None:
            p.append('example card has live tables/time')
        if c['horizon']['start'] is not None or c['horizon']['hours']:
            p.append('example card has a clock')
        if c['answer']['state'] != 'example' or c['answer']['horizon_h'] is not None:
            p.append('example card has a live answer')
        if c['baseline']['kind'] != 'example':
            p.append('example card baseline kind')
        if any(s['fetched_at'] is not None for s in c['sources'] if isinstance(s, dict) and 'fetched_at' in s):
            p.append('example card has a fetch time')
        blob = ' '.join([c['question'], c['status'], c['answer']['text'], c['baseline']['text']] + list(c['evidence']))
        if ISO_ANY.search(blob) or re.search(r'[+-]?\d+(\.\d+)?\s*(%|pp\b)', blob):
            p.append('example card text carries a time or a number that looks measured')
    return p


def validate_brain(brain):
    """brain = {schema_version, title, live: [...], illustrative: [...]} -> problems."""
    p = []
    if not isinstance(brain, dict) or sorted(brain) != ['illustrative', 'live', 'schema_version', 'title']:
        return ['brain block keys']
    if brain['schema_version'] != SCHEMA_VERSION:
        p.append('brain schema_version')
    ids = set()
    for group, want in (('live', True), ('illustrative', False)):
        if not isinstance(brain[group], list):
            p.append(group + ' not a list'); continue
        for i, c in enumerate(brain[group]):
            for x in validate_card(c):
                p.append('%s[%d]: %s' % (group, i, x))
            if isinstance(c, dict):
                if c.get('live') is not want:
                    p.append('%s[%d]: live=%r in the %s group (never mixed)' % (group, i, c.get('live'), group))
                if c.get('id') in ids:
                    p.append('%s[%d]: duplicate id' % (group, i))
                ids.add(c.get('id'))
    return p


# ------------------------------------------------------------------ relevance tiers (v1.2, display only)
# Fixed keyword rules on the market title (and slug when the row has one), plus the ids the databases already track.
# No model, no guessing: same title + same tracked ids = same tier. Tiers are ordered by relevance to CoinGecko data.
CATEGORIES = [
    # id, label, one-line description. DISPLAY ORDER; Control is always last.
    ('direct', '1 Direct', 'BTC, SOL, token launches, ETFs and other named CoinGecko assets'),
    ('economic', '2 Economic', 'Fed, inflation, recession, rates and the wider market'),
    ('political', '3 Political', 'Elections, regulation, sanctions and trade'),
    ('cultural', '4 Cultural', 'Viral memes, celebrities and memecoins'),
    ('discovery', '5 Discovery', 'Tech, energy and unexpected events'),
    ('control', '6 Control', 'Unrelated sport'),
]
CATEGORY_IDS = [c[0] for c in CATEGORIES]
CONTROL_NOTE = ('Control group: a statistical comparison or coincidence check only. Unrelated sport is kept here on purpose, so we can '
                'test how often an apparent crypto "echo" is just chance. Nothing here is expected to move crypto.')
FALLBACK_BASIS = 'no keyword matched, so it goes to Discovery (unexpected events)'
# Short tickers that are also everyday words are never matched from the symbol list (the id name and the keyword rules still work).
SYMBOL_STOPLIST = ('one', 'now', 'near', 'link', 'sun', 'gas', 'pay', 'win', 'top', 'dog', 'cat', 'sign', 'open', 'move',
                   'sand', 'time', 'ton', 'fun', 'can', 'for', 'the', 'ai', 'ape', 'arc', 'bet', 'big', 'cost', 'id', 'mask')


def _kw(*words):
    return re.compile(r'(?<![a-z0-9])(?:' + '|'.join(words) + r')(?![a-z0-9])')


SPORT_RX = _kw(
    r'nba', r'nfl', r'mlb', r'nhl', r'mls', r'fifa', r'uefa', r'ufc', r'wwe', r'atp', r'wta', r'f1', r'nascar', r'epl',
    r'la liga', r'serie a', r'bundesliga', r'ligue 1', r'premier league', r'champions league', r'europa league',
    r'world cup', r'super bowl', r'stanley cup', r'world series', r'olympics?', r'wimbledon', r'grand slam',
    r'formula 1', r'grand prix', r'football', r'soccer', r'basketball', r'baseball', r'hockey', r'tennis', r'golf',
    r'cricket', r'rugby', r'boxing', r'playoffs?', r'touchdown', r'mvp', r'ballon d.or', r'a?fc')
# A fixture-looking title with no other keyword at all (e.g. "Will Sunderland win on 12 Dec?") is also sport.
FIXTURE_RX = _kw(r'vs\.?', r'win on', r'beat', r'draw', r'relegat(?:ed|ion)', r'promot(?:ed|ion)', r'cup', r'league', r'finals?', r'season', r'match')
# Evaluated in THIS order after the sport check. (tier, regex)
TIER_RULES = [
    ('direct', _kw(
        r'bitcoin', r'btc', r'ethereum', r'ether', r'eth', r'solana', r'sol', r'crypto', r'cryptocurrency', r'blockchain',
        r'stablecoins?', r'usdc', r'usdt', r'tether', r'defi', r'dex', r'nfts?', r'tokens?', r'token launch(?:es)?',
        r'airdrops?', r'etfs?', r'coinbase', r'binance', r'kraken', r'okx', r'bybit', r'bitget', r'gemini',
        r'jupiter', r'raydium', r'pump\.?fun', r'bonk', r'jito', r'pyth', r'chainlink', r'xrp', r'ripple', r'dogecoin', r'doge',
        r'shib(?:a inu)?', r'pepe', r'wif', r'cardano', r'bnb', r'polygon', r'avalanche', r'hyperliquid', r'ondo', r'buidl',
        r'tokeni[sz]ed', r'microstrategy', r'bitcoin reserve', r'mining', r'halving', r'mainnet', r'validators?', r'depeg',
        r'liquidity', r'tvl')),
    ('cultural', _kw(r'memecoins?', r'meme ?coins?', r'memes?', r'viral')),
    ('economic', _kw(
        r'fed', r'fomc', r'federal reserve', r'powell', r'rates?', r'rate cuts?', r'rate hikes?', r'interest rates?',
        r'inflation', r'cpi', r'ppi', r'pce', r'gdp', r'recession', r'unemployment', r'jobs report', r'jobless',
        r'payrolls?', r'nfp', r'employment', r'labou?r market', r'ecb', r'boe', r'boj', r'bank of england', r'bank of japan',
        r'central bank', r'monetary', r'yields?', r'dollar index', r'dxy', r'oil', r'crude', r'brent', r'gold', r'silver',
        r'commodit(?:y|ies)', r's&p', r'nasdaq', r'dow', r'stocks?', r'equities', r'vix', r'retail sales', r'housing',
        r'mortgage', r'debt ceiling', r'deficit', r'bonds?')),
    ('political', _kw(
        r'elections?', r'elected', r'votes?', r'ballot', r'referendum', r'president(?:ial)?', r'prime minister', r'parliament',
        r'congress', r'senate', r'governor', r'mayor', r'primary', r'nominee', r'nomination', r'impeach(?:ed|ment)?',
        r'coup', r'war', r'ceasefire', r'cease-fire', r'invasion', r'invade', r'troops', r'military', r'missiles?',
        r'nuclear', r'sanctions?', r'treaty', r'nato', r'ukraine', r'russia', r'putin', r'zelensky', r'israel', r'gaza',
        r'hamas', r'hezbollah', r'iran', r'china', r'taiwan', r'north korea', r'venezuela', r'trump', r'biden', r'harris',
        r'vance', r'xi jinping', r'netanyahu', r'macron', r'starmer', r'tariffs?', r'trade war', r'trade deal', r'embargo',
        r'shutdown', r'executive order', r'supreme court', r'pardon', r'resign(?:s|ation)?', r'conflict', r'hostages?',
        r'terror(?:ist|ism)?', r'government', r'white house', r'kremlin', r'sec', r'cftc', r'doj', r'regulat(?:ion|ory|ors?|ed)',
        r'legislation', r'bill', r'law', r'ban', r'lawsuit', r'sues?', r'settlement', r'compliance', r'licen[sc]e')),
    ('cultural', _kw(
        r'oscars?', r'grammys?', r'emmys?', r'golden globes?', r'box office', r'billboard', r'album', r'movie', r'film',
        r'netflix', r'spotify', r'taylor swift', r'eurovision', r'reality show', r'tv show', r'celebrity', r'kardashian',
        r'kanye', r'mrbeast', r'tiktok', r'youtube', r'influencer', r'elon musk')),
    ('discovery', _kw(
        r'ai', r'openai', r'chatgpt', r'nvidia', r'spacex', r'tesla', r'apple', r'google', r'microsoft', r'robot(?:s|ics)?',
        r'quantum', r'chips?', r'semiconductors?', r'energy', r'power grid', r'blackouts?', r'data cent(?:er|re)s?',
        r'hurricanes?', r'typhoons?', r'earthquakes?', r'tsunamis?', r'volcano(?:es)?', r'wildfires?', r'floods?', r'storms?',
        r'droughts?', r'heat ?waves?', r'climate', r'weather', r'disasters?', r'outage', r'launch', r'asteroid', r'alien')),
]


def _norm(text, slug=None):
    return ' '.join(('%s %s' % (text or '', (slug or '').replace('-', ' ').replace('_', ' '))).lower().split())


def tracked_match(text, tracked, slug=None):
    """tracked = {lower-case name or symbol: coingecko id}, built by the enricher from the registry, price snapshots and
    token rows (real ids only). Returns [(id, matched word)]; [] if none. Whole words only."""
    t = _norm(text, slug)
    found = []
    for name in sorted(tracked or {}, key=lambda n: (-len(n), n)):
        if len(name) < 3 or name in SYMBOL_STOPLIST:
            continue
        if re.search(r'(?<![a-z0-9])' + re.escape(name) + r'(?![a-z0-9])', t):
            cid = tracked[name]
            if cid not in [f[0] for f in found]:
                found.append((cid, name))
    return found


def classify_category(text, slug=None, tracked=None):
    """(tier id, plain-English basis). Deterministic: same text and same tracked ids in, same tier out.
    Order: sport (unless a tracked fan token is named -> Direct), Direct keywords, Direct by tracked id, memecoin words
    (Cultural), Economic, Political, Cultural, Discovery; anything else goes to Discovery (unexpected events)."""
    t = _norm(text, slug)
    hit = tracked_match(text, tracked, slug)
    m = SPORT_RX.search(t)
    if m:
        if hit:
            return 'direct', 'sports club with a tracked CoinGecko id \u201c%s\u201d' % clip(hit[0][1], 40)
        return 'control', 'sport keyword \u201c%s\u201d, no tracked CoinGecko id named' % clip(m.group(0), 40)
    for cid, rx in TIER_RULES:
        m = rx.search(t)
        if m:
            return cid, 'keyword \u201c%s\u201d' % clip(m.group(0), 40)
        if cid == 'direct' and hit:
            return 'direct', 'names tracked CoinGecko asset \u201c%s\u201d' % clip(hit[0][1], 40)
    m = FIXTURE_RX.search(t)
    if m:
        if hit:
            return 'direct', 'sports club with a tracked CoinGecko id \u201c%s\u201d' % clip(hit[0][1], 40)
        return 'control', 'fixture wording \u201c%s\u201d and no other keyword; no tracked CoinGecko id named' % clip(m.group(0), 40)
    return 'discovery', FALLBACK_BASIS


# ------------------------------------------------------------------ asset rule map (v1.2): tier + keywords -> CoinGecko ids
# A simple, fixed table. It only ever says "this kind of news is usually read through these coins, because ..." and it is
# always labelled "rule-map reason" on the page, so nobody mistakes it for Phoenix's own reasoning.
# (tier or None, regex, ids, reason, generic): generic rules apply only when no specific rule matched.
ASSET_RULES = [
    (None, _kw(r'solana', r'sol'), ['solana'], 'The title names Solana.', False),
    (None, _kw(r'bitcoin', r'btc'), ['bitcoin'], 'The title names Bitcoin.', False),
    (None, _kw(r'ethereum', r'ether', r'eth'), ['ethereum'], 'The title names Ethereum.', False),
    (None, _kw(r'dogecoin', r'doge'), ['dogecoin'], 'The title names Dogecoin.', False),
    (None, _kw(r'shib(?:a inu)?'), ['shiba-inu'], 'The title names Shiba Inu.', False),
    (None, _kw(r'pepe'), ['pepe'], 'The title names Pepe.', False),
    (None, _kw(r'bonk'), ['bonk'], 'The title names Bonk.', False),
    (None, _kw(r'xrp', r'ripple'), ['ripple'], 'The title names XRP.', False),
    (None, _kw(r'hyperliquid'), ['hyperliquid'], 'The title names Hyperliquid.', False),
    (None, _kw(r'chainlink'), ['chainlink'], 'The title names Chainlink.', False),
    (None, _kw(r'jupiter'), ['jupiter-exchange-solana'], 'The title names Jupiter.', False),
    (None, _kw(r'ondo', r'buidl', r'tokeni[sz]ed', r'rwa'), ['ondo-finance'], 'Tokenised-fund news is read through real-world-asset tokens such as ONDO.', False),
    (None, _kw(r'gold', r'xau'), ['pax-gold', 'tether-gold'], 'Tokenised gold tracks the gold price.', False),
    (None, _kw(r'stablecoins?', r'usdc', r'usdt', r'tether', r'depeg'), ['tether', 'usd-coin'], 'Stablecoin news is read through the two largest stablecoins.', False),
    ('economic', _kw(r'fed', r'fomc', r'federal reserve', r'powell', r'rates?', r'rate cuts?', r'rate hikes?', r'interest rates?'),
     ['bitcoin', 'ethereum', 'solana'], 'Central-bank rate news moves risk appetite, and large crypto assets trade as risk assets.', False),
    ('economic', _kw(r'inflation', r'cpi', r'ppi', r'pce'), ['bitcoin', 'ethereum'],
     'Inflation data changes rate expectations, which move risk assets such as the largest coins.', False),
    ('economic', _kw(r'recession', r'gdp', r'unemployment', r'jobs report', r'payrolls?', r'nfp', r'employment', r'stocks?', r's&p', r'nasdaq'),
     ['bitcoin', 'ethereum', 'solana'], 'Wider-market and growth news moves risk appetite across large crypto assets.', False),
    ('political', _kw(r'tariffs?', r'trade war', r'trade deal', r'sanctions?', r'embargo'), ['bitcoin', 'ethereum'],
     'Trade and sanctions news shifts risk appetite; Bitcoin is also watched as a hedge.', False),
    ('political', _kw(r'elections?', r'president(?:ial)?', r'senate', r'congress'), ['bitcoin', 'ethereum', 'solana'],
     'Election outcomes change expectations for crypto regulation and risk appetite.', False),
    ('political', _kw(r'sec', r'cftc', r'regulat(?:ion|ory|ors?|ed)', r'legislation', r'bill', r'lawsuit', r'ban'), ['bitcoin', 'ethereum', 'solana'],
     'Regulation news changes how the largest coins can be held and traded.', False),
    ('cultural', _kw(r'memecoins?', r'meme ?coins?', r'memes?', r'viral'), ['dogecoin', 'shiba-inu', 'pepe', 'bonk'],
     'Viral and meme news is read through the best-known memecoins.', False),
    ('direct', _kw(r'etfs?'), ['bitcoin', 'ethereum'], 'ETF news is read through the two coins that have ETFs.', True),
    ('direct', _kw(r'coinbase', r'binance', r'kraken', r'okx', r'bybit', r'bitget', r'gemini'), ['bitcoin', 'ethereum', 'solana'],
     'Exchange news changes trading activity in the largest coins.', True),
    ('direct', _kw(r'crypto', r'cryptocurrency', r'blockchain', r'defi', r'token launch(?:es)?', r'airdrops?', r'tokens?'), ['bitcoin', 'ethereum', 'solana'],
     'Crypto-wide news is read through the three largest coins.', True),
]
MAX_LINKED = 5


def rule_map_assets(text, tier, slug=None):
    """[(coingecko id, reason)] from the fixed rule map; [] when no rule matches (e.g. Control sport). Deterministic."""
    t = _norm(text, slug)
    out, specific = [], False
    for generic in (False, True):
        if generic and specific:
            break
        for rtier, rx, ids, reason, g in ASSET_RULES:
            if g != generic or (rtier and rtier != tier):
                continue
            if rx.search(t):
                if not g:
                    specific = True
                for i in ids:
                    if i not in [o[0] for o in out]:
                        out.append((i, reason))
    return out[:MAX_LINKED]


def category_block(cards):
    """provenance.categories: one entry per category in display order (Exploratory last), with a count of live cards."""
    n = dict((cid, 0) for cid in CATEGORY_IDS)
    for c in cards:
        if isinstance(c, dict) and c.get('category') in n:
            n[c['category']] += 1
    return [{'id': cid, 'label': lab, 'blurb': blurb, 'count': n[cid]} for cid, lab, blurb in CATEGORIES]


# ------------------------------------------------------------------ lessons (v1.2): one honest line only
LESSONS_EMPTY = 'No lessons yet: Phoenix needs scored outcomes first'


def lessons_block(scored_rows):
    """Only the empty state exists in v1.2. If the learning store ever holds scored rows, the page says so and that lesson
    summaries are not built yet; nothing is invented."""
    return {'scored_rows': scored_rows if isinstance(scored_rows, int) else None, 'empty_text': LESSONS_EMPTY}


# ------------------------------------------------------------------ forecasts line (v1.2)
def _plural(n, one, many):
    return '%d %s' % (n, one if n == 1 else many)


def forecast_line(f):
    """f = {records, records_with_direction, echoes, directional_estimates}. Wording is a template; every number is
    computed from the databases by enrich.py (nothing fixed). Returns the sentence shown on the page."""
    F, Fd, E, D = f.get('records'), f.get('records_with_direction'), f.get('echoes'), f.get('directional_estimates')
    if not isinstance(F, int) or not isinstance(D, int):
        return 'Forecast counts are not available in this snapshot.'
    first = '%s logged in the learning store' % _plural(F, 'forecast record is', 'forecast records are')
    if isinstance(Fd, int):
        first += ', %s with a direction or probability' % ('none of them' if Fd == 0 and F > 0 else '%d of them' % Fd)
    first += '.'
    second = ' %s issued (an echo that carries a probability%s).' % (
        _plural(D, 'directional estimate has been', 'directional estimates have been') if D else '0 directional estimates have been',
        (': %d echoes recorded, %d with one' % (E, D)) if isinstance(E, int) else '')
    if D == 0 and not Fd:
        tail = ' So Phoenix has written down what it is watching, but has not yet put a number on which way anything will move; there is nothing to score until it does.'
    elif D == 0:
        tail = ' The two counts are different things, and nothing has been scored yet.'
    else:
        tail = ' Estimates are scored only once forward scoring is switched on (see the shadow-mode note).'
    return first + second + tail


# ------------------------------------------------------------------ Solana tokens (ONE definition, v1.2)
def solana_stats(sol):
    """The Solana token summary, shared by the Umbrel enricher and the VM check (sol-ping-showcase-kit-v1.2).
    Computed only from provenance.solana.tokens; never a fixed number.
      entries        number of registry entries with a valid Solana mint (len(tokens))
      distinct_mints number of different mint addresses among them
      symbols        one symbol per distinct mint, sorted (a short mint if no symbol is recorded)
      themes         number of different themes among the entries (0 if none recorded)
      summary        e.g. "2 Solana tokens (SOL, USDC) tracked across 6 themes"
    Returns None if solana.tokens is not a list."""
    if not isinstance(sol, dict) or not isinstance(sol.get('tokens'), list):
        return None
    toks = [t for t in sol['tokens'] if isinstance(t, dict)]
    by_mint = {}          # mint -> {symbol: how many entries use it}
    themes = set()
    for i, t in enumerate(toks):
        m = t.get('mint') if isinstance(t.get('mint'), str) and t.get('mint') else 'entry-%d' % i
        sym = t.get('symbol').strip().upper() if isinstance(t.get('symbol'), str) and t.get('symbol').strip() else None
        d = by_mint.setdefault(m, {})
        if sym:
            d[sym] = d.get(sym, 0) + 1
        th = t.get('theme')
        if isinstance(th, str) and th.strip():
            themes.add(th.strip().lower())
    # one symbol per distinct mint: the one most entries use (ties: alphabetical); a short mint if none is recorded
    by_mint = dict((m, (sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if d else None)) for m, d in by_mint.items())
    syms = sorted(v if v else (k[:4] + '\u2026' + k[-4:]) for k, v in by_mint.items())
    entries, distinct, nth = len(sol['tokens']), len(by_mint), len(themes)
    if distinct == 0:
        summary = 'No Solana tokens in the registry yet'
    else:
        shown = ', '.join(syms) if len(syms) <= 6 else ', '.join(syms[:6]) + ' and %d more' % (len(syms) - 6)
        lead = '%s (%s)' % (_plural(distinct, 'Solana token', 'Solana tokens'), shown)
        if nth:
            summary = '%s tracked across %s' % (lead, _plural(nth, 'theme', 'themes'))
        else:
            summary = '%s tracked across %s' % (lead, _plural(entries, 'registry entry', 'registry entries'))
    return {'entries': entries, 'distinct_mints': distinct, 'symbols': syms, 'themes': nth, 'summary': summary}


def solana_token_count(sol):
    """Entries in provenance.solana.tokens (kept from v1.1; = solana_stats()['entries']). None if tokens is not a list."""
    if not isinstance(sol, dict) or not isinstance(sol.get('tokens'), list):
        return None
    return len(sol['tokens'])
