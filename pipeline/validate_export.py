#!/usr/bin/env python3
"""validate_export.py <data.json>  (sol-ping-showcase-kit-v1.1, replaces the v2 copy; Python 3.9+)

Same rules as v2, plus: an optional "provenance" block (added by enrich.py) is allowed. Inside it, links may
only go to www.coingecko.com, www.geckoterminal.com or solscan.io; no CoinGecko API host, header or key name may
appear anywhere; the "Inside Phoenix" cards must match schema v1 and live/illustrative cards are never mixed.

Inspects the export BEFORE it is published: valid JSON with only the fields export.py writes,
under 8 MB, real non-zero ping and event counts, and nothing that looks private (home or system paths,
database file names, internal addresses, Ollama, keys). Exit 0 = OK to publish, 5 = do not publish.
"""
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brain  # noqa: E402

MAX = 8 * 1024 * 1024
TOP = {'generated', 'pings', 'events', 'stats'}
OPTIONAL = {'provenance'}
MAX_PROVENANCE = 1500 * 1024
PUBLIC_LINK = re.compile(r'^https://(www\.coingecko\.com|www\.geckoterminal\.com|solscan\.io)(/[A-Za-z0-9/_.\-]*)?$')
API_LEAK = re.compile(r'(?i)pro-api\.coingecko|api\.coingecko\.com|x-cg-(pro|demo)-api-key|coingecko_api_key|api\.geckoterminal\.com|x_cg_')
PRIVATE = [
    (r'/home/|/root/|/var/lib/|/opt/|/etc/|~/', 'a server path'),
    (r'\.(db|sqlite3?)\b', 'a database file name'),
    (r'\b(127\.0\.0\.1|localhost|0\.0\.0\.0)\b', 'a local address'),
    (r'\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b192\.168\.\d{1,3}\.\d{1,3}\b|\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b|\b172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b', 'a private network address'),
    (r'(?i)ollama|:11434\b', 'Ollama'),
    (r'(?i)-----BEGIN [A-Z ]*PRIVATE KEY|ssh-(ed25519|rsa) AAAA', 'a key'),
    (r'(?i)\b(api[_-]?key|secret[_-]?key|password|access[_-]?token|auth[_-]?token|bearer)\s*[:=]', 'a secret-looking field'),
]


def strings(obj, path='$'):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from strings(v, '%s.%s' % (path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from strings(v, '%s[%d]' % (path, i))
    elif isinstance(obj, str):
        yield path, obj


def main(p):
    raw = open(p, 'rb').read()
    if len(raw) > MAX:
        print('FAIL: export is %d bytes (over 8 MB) - not publishing' % len(raw))
        return 5
    try:
        doc = json.loads(raw.decode('utf-8'))
    except Exception:
        print('FAIL: export is not valid JSON - not publishing')
        return 5
    bad = 0
    if not isinstance(doc, dict) or not (TOP <= set(doc) <= TOP | OPTIONAL):
        print('FAIL: unexpected top-level fields %s - not publishing' % sorted(doc) if isinstance(doc, dict) else 'FAIL: not an object')
        return 5
    stats = doc['stats']
    for k in ('pings', 'events'):
        if not isinstance(stats.get(k), int) or stats[k] <= 0:
            print('FAIL: stats.%s is %r - no real data, not publishing' % (k, stats.get(k)))
            bad += 1
    if not (doc['pings'] or doc['events']):
        print('FAIL: no pings or events - not publishing')
        bad += 1
    if 'provenance' in doc:
        prov = doc['provenance']
        plen = len(json.dumps(prov))
        if not isinstance(prov, dict) or plen > MAX_PROVENANCE:
            print('FAIL: provenance block is not an object or is over %d bytes - not publishing' % MAX_PROVENANCE)
            return 5
        for k in ('attribution', 'feeds', 'solana', 'pipeline', 'shadow', 'brain'):
            if k not in prov:
                print('FAIL: provenance.%s missing - not publishing' % k)
                bad += 1
        att = prov.get('attribution') or {}
        if att.get('text') != 'Data: CoinGecko' or att.get('url') != 'https://www.coingecko.com':
            print('FAIL: CoinGecko attribution missing or changed - not publishing')
            bad += 1
        for x in brain.validate_brain(prov.get('brain')):
            print('FAIL: Inside Phoenix cards: %s - not publishing' % x)
            bad += 1
        for path, s in strings(prov, '$.provenance'):
            if re.search(r'https?://', s) and not PUBLIC_LINK.match(s):
                print('FAIL: %s is a link that is not a public CoinGecko / GeckoTerminal / Solscan page - not publishing' % path)
                bad += 1
        print('-> provenance: %d bytes, %d Solana tokens, %d live + %d illustrative cards' % (
            plen, len((prov.get('solana') or {}).get('tokens') or []), len((prov.get('brain') or {}).get('live') or []),
            len((prov.get('brain') or {}).get('illustrative') or [])))
    urls = 0
    for path, s in strings(doc):
        if API_LEAK.search(s):
            print('FAIL: %s mentions a CoinGecko API host, header or key name - not publishing' % path)
            bad += 1
        if re.search(r'https?://', s) and not path.startswith('$.provenance'):
            urls += 1
        for rx, what in PRIVATE:
            if re.search(rx, s):
                print('FAIL: %s looks like it contains %s - not publishing' % (path, what))
                bad += 1
                break
    if urls:
        print('WARN: %d text field(s) outside provenance contain web links' % urls)
    print('-> export: %d bytes, %d pings listed, %d events listed; counts %s' % (
        len(raw), len(doc['pings']), len(doc['events']), ', '.join('%s=%s' % kv for kv in sorted(stats.items()))))
    if bad:
        return 5
    print('PASS: export looks right and has nothing private in it')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
