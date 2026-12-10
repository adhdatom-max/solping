#!/usr/bin/env python3
"""brain.py - "Inside Phoenix" question cards (sol-ping-showcase-kit-v1.1; Python 3.9+, standard library only).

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
"""
import re

SCHEMA_VERSION = 1
STAGES = ['curiosity', 'investigation', 'hypothesis', 'prediction', 'outcome', 'lesson']
STAGE_LABEL = {'curiosity': 'Curiosity', 'investigation': 'Investigation', 'hypothesis': 'Hypothesis',
               'prediction': 'Prediction', 'outcome': 'Outcome', 'lesson': 'Lesson'}
CARD_KEYS = ['id', 'schema_version', 'live', 'kind', 'question', 'stage', 'reached', 'stage_rows', 'status',
             'sources', 'evidence', 'baseline', 'horizon', 'answer', 'source_tables', 'updated_at']
ANSWER_STATES = ('measured', 'watching', 'unmeasured', 'not_recorded', 'example')
BASELINE_KINDS = ('btc', 'own_prior', 'recorded', 'not_recorded', 'example')
SOURCE_TYPES = ('coingecko', 'geckoterminal_pool', 'polymarket', 'phoenix', 'fusion', 'news')
URL_OK = re.compile(r'^https://(www\.coingecko\.com|www\.geckoterminal\.com|solscan\.io)/[A-Za-z0-9/_.\-]*$')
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


def validate_card(c):
    """Returns a list of problems (empty = valid)."""
    p = []
    if not isinstance(c, dict):
        return ['card is not an object']
    if sorted(c) != sorted(CARD_KEYS):
        p.append('keys %s != schema' % sorted(set(c) ^ set(CARD_KEYS)))
        return p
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
        if c['kind'] == 'example' or not c['id'].startswith('live-'):
            p.append('live card with example id/kind')
        if not c['reached'] or c['stage'] != c['reached'][-1]:
            p.append('live stage must be the highest reached stage')
        if not c['source_tables']:
            p.append('live card without source tables')
        if c['answer']['state'] == 'example' or c['baseline']['kind'] == 'example':
            p.append('live card with example answer/baseline')
    elif c['live'] is False:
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
    """brain = {schema_version, live: [...], illustrative: [...]} -> list of problems."""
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


# ------------------------------------------------------------------ Solana token count (ONE definition)
def solana_token_count(sol):
    """The Solana token count, shared by the enricher and the site check (sol-ping-showcase-kit-v1.1).
    = the number of entries in provenance.solana.tokens. enrich.py writes one entry per registry row that carries a
    valid Solana mint (it already applied the base58 check), so this counts ROWS, never distinct mint strings, symbols
    or pools. Returns None if solana.tokens is not a list."""
    if not isinstance(sol, dict) or not isinstance(sol.get('tokens'), list):
        return None
    return len(sol['tokens'])
