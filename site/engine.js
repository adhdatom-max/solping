/* engine.js - "Inside Phoenix" / Under the hood (sol-ping-showcase-kit-v1.2). Vanilla JS, no CDN, CSP-safe:
   no inline scripts, no eval, text set with textContent only, links only to coingecko / geckoterminal / solscan.
   Reads data.json (same folder) and refreshes every 5 minutes; horizon clocks tick every 30 seconds. */
'use strict';
var STAGES = ['curiosity', 'investigation', 'hypothesis', 'prediction', 'outcome', 'lesson'];
var STAGE_LABEL = {curiosity: 'Curiosity', investigation: 'Investigation', hypothesis: 'Hypothesis', prediction: 'Prediction', outcome: 'Outcome', lesson: 'Lesson'};
var LINK_OK = /^https:\/\/(www\.coingecko\.com|www\.geckoterminal\.com|solscan\.io)(\/[A-Za-z0-9\/_.\-]*)?$/;

function safeUrl(u) { return (typeof u === 'string' && LINK_OK.test(u)) ? u : null; }

function fmtLeft(ms) {
  if (ms < 60000) return 'under 1m left';
  var m = Math.floor(ms / 60000), h = Math.floor(m / 60);
  return h > 0 ? h + 'h ' + (m % 60) + 'm left' : m + 'm left';
}

/* countdown(startIso, hours[], nowMs) -> [{h, state: open|closed|unknown, left_ms, text}] */
function countdown(startIso, hours, nowMs) {
  var t = (typeof startIso === 'string') ? Date.parse(startIso) : NaN;
  return (hours || []).filter(function (h) { return typeof h === 'number' && h > 0; }).map(function (h) {
    if (isNaN(t)) return {h: h, state: 'unknown', left_ms: null, text: h + 'h · start time not recorded'};
    var left = t + h * 3600000 - nowMs;
    if (left > 0) return {h: h, state: 'open', left_ms: left, text: h + 'h · ' + fmtLeft(left)};
    return {h: h, state: 'closed', left_ms: 0, text: h + 'h · window closed'};
  });
}

function when(iso) {
  if (!iso) return 'time not recorded';
  var d = new Date(iso);
  if (isNaN(d)) return 'time not recorded';
  return d.toLocaleString(undefined, {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZoneName: 'short'});
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = {countdown: countdown, fmtLeft: fmtLeft, safeUrl: safeUrl, STAGES: STAGES};
}

if (typeof document !== 'undefined') (function () {
  var data = null, open = {};
  var $ = function (id) { return document.getElementById(id); };
  function el(tag, text, parent, cls) {
    var n = document.createElement(tag);
    if (text != null) n.textContent = String(text);
    if (cls) n.className = cls;
    if (parent) parent.appendChild(n);
    return n;
  }
  function link(text, url, parent) {
    var u = safeUrl(url);
    if (!u) return el('span', text, parent);
    var a = el('a', text, parent); a.href = u; a.rel = 'noopener noreferrer'; return a;
  }
  function num(v) { return (v == null) ? '—' : Number(v).toLocaleString(); }
  function mobile() { return window.matchMedia && window.matchMedia('(max-width: 860px)').matches; }

  function track(card, parent) {
    var ol = el('ol', null, parent, 'track' + (card.live ? '' : ' example'));
    ol.setAttribute('aria-label', card.live ? 'Lifecycle stage reached: ' + (STAGE_LABEL[card.stage] || 'none') : 'Lifecycle (example, no stage)');
    STAGES.forEach(function (s) {
      var on = card.live && card.reached.indexOf(s) >= 0;
      var li = el('li', STAGE_LABEL[s], ol, on ? ('on' + (s === card.stage ? ' cur' : '')) : '');
      if (on && card.stage_rows && card.stage_rows[s]) li.title = card.stage_rows[s];
    });
    if (!card.live) el('li', 'example', ol);
  }

  function clocks(card, parent) {
    var wrap = el('div', null, parent, 'clocks');
    wrap.setAttribute('data-clock', '1');
    paintClocks(card, wrap);
  }
  function paintClocks(card, wrap) {
    while (wrap.firstChild) wrap.removeChild(wrap.firstChild);
    var c = countdown(card.horizon.start, card.horizon.hours, Date.now());
    if (!c.length) { el('span', 'Horizon not recorded', wrap, 'clock'); return; }
    c.forEach(function (x) { el('span', x.text, wrap, 'clock ' + x.state); });
  }

  var TYPE_NAME = {coingecko: 'CoinGecko', geckoterminal_pool: 'GeckoTerminal pool', polymarket: 'Polymarket', phoenix: 'Phoenix', fusion: 'Fusion', news: 'News discovery'};
  function ukTime(iso) {
    if (!iso) return 'time not recorded';
    var d = new Date(iso);
    if (isNaN(d)) return 'time not recorded';
    return d.toLocaleString('en-GB', {timeZone: 'Europe/London', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZoneName: 'short'});
  }
  function money(v) { return (v == null) ? 'n/a' : '$' + (v >= 100 ? Number(v).toFixed(2) : Number(v).toPrecision(5)); }
  function signed(v) { return (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%'; }

  function source(s, parent, live) {
    var d = el('div', null, parent, 'src');
    el('div', TYPE_NAME[s.type] || s.type.replace('_', ' '), d, 't');
    link(s.endpoint_type || s.pool || (TYPE_NAME[s.type] || s.type) + ' data', s.url, d);
    el('div', !live ? 'example source · nothing fetched' : (s.fetched_at ? 'fetched ' + when(s.fetched_at) : (s.type === 'coingecko' || s.type === 'geckoterminal_pool' ? 'fetch time not recorded' : '')), d, 'meta');
    return d;
  }

  function wires(card, box) {
    var svg = box.querySelector('svg.wires');
    if (!svg) return;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    if (box.classList.contains('collapsed')) return;
    var r = box.getBoundingClientRect(), node = box.querySelector('.node').getBoundingClientRect();
    var col = box.querySelector('.srcs'); if (!col) return;
    var cr = col.getBoundingClientRect();
    svg.setAttribute('viewBox', '0 0 ' + r.width + ' ' + r.height);
    var x0 = node.left - r.left + node.width / 2, y0 = node.top - r.top + node.height / 2;
    var stacked = (cr.left - r.left) - x0 < 80;          // one column (phone): run down the left edge
    var tx = stacked ? x0 : (cr.left - r.left - 12), top = 6;
    box.querySelectorAll('.src').forEach(function (s) {
      var b = s.getBoundingClientRect(), x1 = b.left - r.left, y1 = b.top - r.top + b.height / 2;
      var d = stacked
        ? 'M' + x0 + ',' + (y0 + 10) + ' V' + (y1 - 8) + ' Q' + x0 + ',' + y1 + ' ' + (x0 + 8) + ',' + y1 + ' H' + x1
        : 'M' + x0 + ',' + (y0 - 10) + ' V' + top + ' H' + tx + ' V' + (y1 - 8) + ' Q' + tx + ',' + y1 + ' ' + (tx + 8) + ',' + y1 + ' H' + x1;
      var p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      p.setAttribute('d', d);
      svg.appendChild(p);
    });
  }

  function assetsBlock(c, parent, tiers) {
    var box = el('div', null, parent, 'assets');
    el('h4', 'Which assets could this affect, and why?', box);
    var list = c.assets || [];
    if (!list.length) {
      el('p', c.category === 'control' ? 'No linked CoinGecko assets: this is a control question, kept as a coincidence check.' : 'No linked assets found for this question.', box, 'mute');
      return;
    }
    list.forEach(function (a) {
      var d = el('div', null, box, 'asset');
      var h = el('div', null, d, 'asset-h');
      link(a.symbol, a.url, h).className = 'cgtag';
      if (a.solana) { var st = el('span', 'Solana token', h, 'cgtag sol'); st.title = 'mint ' + a.solana.mint; }
      var row = function (k, parent2) { var r = el('div', null, d, 'arow'); el('b', k, r, 'k'); return el('span', null, r, 'v'); };
      var w = row('Why this coin?');
      w.textContent = a.why.text;
      if (a.why.source === 'rule-map') el('span', 'rule-map reason', w, 'tag rm');
      else if (a.why.source === 'phoenix') el('span', "Phoenix's recorded reason", w, 'tag ph');
      var m = row('Market context');
      if (a.market) {
        m.textContent = money(a.market.price_usd) + ' · 24h change ' + (a.market.change_24h_pct == null ? 'not available (' + a.market.change_24h_note + ')' : signed(a.market.change_24h_pct)) +
          ' · latest stored snapshot ' + ukTime(a.market.at);
        el('span', 'market context, not the echo', m, 'tag');
      } else m.textContent = 'no snapshot yet';
      var e = row('Measured Echo');
      e.textContent = a.echo.text;
      if (a.echo.state === 'measured') el('span', 'derived by showcase', e, 'tag rm');
      var l = row('Lesson');
      l.textContent = a.lesson;
      if (a.solana) {
        var s = row('Solana DEX context');
        var pl = a.solana.pool;
        if (pl) { link(pl.name, pl.url, s); el('span', ' · ' + (pl.dex || 'dex not recorded') + ' · liquidity as stored $' + num(pl.reserve_usd) + ' · 24h volume as stored $' + num(pl.volume_24h_usd) + ' · fetched ' + ukTime(pl.fetched_at), s, 'meta'); }
        else s.textContent = a.solana.pool_note;
      }
    });
    el('p', 'Prices are read from CoinGecko snapshots already stored; nothing is fetched by this page. Linked assets and reasons come from Phoenix rows where recorded, otherwise from a fixed rule map (labelled).', box, 'meta');
  }

  function card(c, parent, tiers) {
    var box = el('article', null, parent, 'qcard' + (c.live ? '' : ' example'));
    box.id = c.id;
    if (c.live) box.setAttribute('data-stage', c.stage || 'none');
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'wires'); svg.setAttribute('aria-hidden', 'true'); box.appendChild(svg);
    el('span', null, box, 'node').setAttribute('aria-hidden', 'true');
    var head = el('div', null, box, 'qhead');
    var left = el('div', null, head);
    el('span', c.live ? 'LIVE' : 'ILLUSTRATIVE', left, 'badge ' + (c.live ? 'live' : 'ill'));
    el('span', c.live ? ('from ' + c.source_tables.join(', ') + ' · row time ' + when(c.updated_at)) : 'example of what Phoenix will ask · not live', left, 'meta');
    var btn = el('button', '', head); btn.type = 'button';
    el('div', c.question, box, 'q');
    track(c, box);
    el('div', c.status, box, 'status');
    var body = el('div', null, box, 'body');
    var a = el('div', null, body);
    var kv = function (k, v) { var p = el('div', null, a, 'kv'); el('b', k + ': ', p); el('span', v, p); };
    if (c.live && c.category) { var tn = (tiers || {})[c.category]; kv('Relevance tier', (tn ? tn.label : c.category) + (c.category_basis ? ' · ' + c.category_basis : '')); }
    kv('Baseline', c.baseline.text + (c.baseline.kind === 'derived' ? ' (derived by showcase)' : ''));
    if (c.live) { var hz = el('div', null, a, 'kv'); el('b', 'Horizon clock: ', hz); clocks(c, a); }
    kv('Answer', c.answer.text);
    if (c.evidence && c.evidence.length) { var ul = el('ul', null, a, 'ev'); c.evidence.forEach(function (e) { el('li', e, ul); }); }
    (c.notes || []).forEach(function (n) { el('p', n, a, 'note'); });
    var srcs = el('div', null, body, 'srcs');
    el('div', 'Evidence pulled', srcs, 'meta');
    (c.sources || []).forEach(function (s) { source(s, srcs, c.live === true); });
    if (c.live) assetsBlock(c, body, tiers);
    var isOpen = (c.id in open) ? open[c.id] : !mobile();
    function setOpen(v) {
      open[c.id] = v; box.classList.toggle('collapsed', !v);
      btn.textContent = v ? 'Hide' : 'Show thinking'; btn.setAttribute('aria-expanded', String(v));
      wires(c, box);
    }
    btn.addEventListener('click', function () { setOpen(!box.classList.contains('collapsed') ? false : true); });
    setOpen(isOpen);
    return box;
  }

  function brain(b, p) {
    var L = $('live'), I = $('ill');
    L.replaceChildren(); I.replaceChildren();
    var live = (b.live || []).filter(function (c) { return c.live === true; });
    var tiers = {};
    (p.categories || []).forEach(function (t) { tiers[t.id] = t; });
    var h = el('div', null, L, 'group-h'); el('h3', 'Live questions', h); el('span', live.length + ' built from engine rows, grouped by relevance to CoinGecko data', h, 'count');
    if (!live.length) el('p', 'No live questions in this snapshot yet.', L, 'mute');
    (p.categories || []).forEach(function (t) {
      var items = live.filter(function (c) { return c.category === t.id; });
      var ctl = t.id === 'control';
      var sec = el(ctl ? 'details' : 'section', null, L, 'cat tier-' + t.id);
      var head = ctl ? el('summary', null, sec) : el('div', null, sec, 'cat-h');
      el('h3', t.label, head); el('span', items.length + (items.length === 1 ? ' question' : ' questions'), head, 'count');
      if (ctl) el('span', 'collapsed by default · statistical comparison only', head, 'count');
      el('p', t.blurb, sec, 'blurb');
      if (ctl) { el('p', (p.categories_note && p.categories_note.control) || 'Control group: a statistical comparison or coincidence check only.', sec, 'note'); sec.addEventListener('toggle', redraw); }
      if (!items.length) el('p', 'No questions in this tier in this snapshot.', sec, 'empty');
      items.forEach(function (c) { card(c, sec, tiers); });
    });
    var h2 = el('div', null, I, 'group-h'); el('h3', 'Illustrative examples', h2); el('span', 'not live · no numbers, clocks or fetch times', h2, 'count');
    (b.illustrative || []).forEach(function (c) { if (c.live === false) card(c, I, tiers); });
  }

  function lessons(p) {
    var S = $('lessons'), box = $('lessons-box');
    box.replaceChildren();
    if (!p.lessons) { S.hidden = true; return; }
    S.hidden = false;
    var n = p.lessons.scored_rows;
    el('p', (n > 0) ? 'Scored outcomes exist (' + num(n) + ' rows), but lesson summaries are not built in this version.' : p.lessons.empty_text, box, 'empty');
  }

  function pipeline(p, feeds) {
    var P = $('pipe'); P.replaceChildren();
    var nodes = [
      ['CoinGecko inputs', [['price snapshots', p.inputs.coingecko_prices], ['context snapshots', p.inputs.coingecko_context]], 'also Polymarket ' + num(p.inputs.polymarket.rows) + ' · news ' + num(p.inputs.news.rows)],
      ['Phoenix', [['assessments', p.phoenix.assessments]], null],
      ['Pings & echoes', [['pings', p.signals.pings], ['institutional events', p.signals.events], ['echoes', p.signals.echoes]], null],
      ['Outcomes', [['1h', p.outcomes.by_horizon['1']], ['6h', p.outcomes.by_horizon['6']], ['24h', p.outcomes.by_horizon['24']], ['institutional', p.outcomes.institutional_outcomes]], null],
      ['Learning', [['examples', p.learning.examples], ['forecasts', p.learning.forecasts], ['scores', p.learning.scores]], null]
    ];
    nodes.forEach(function (n) {
      var d = el('div', null, P, 'pnode'); el('h3', n[0], d);
      n[1].forEach(function (r) {
        var x = r[1] || {}; var row = el('div', null, d);
        el('span', num(x.rows) + ' ', row, 'n'); el('span', r[0], row);
        el('div', 'last ' + when(x.last), d, 'meta');
      });
      if (n[2]) el('div', n[2], d, 'meta');
    });
  }

  function feedsTable(feeds) {
    var T = $('feedtable'); T.replaceChildren();
    var hr = el('tr', null, el('thead', null, T));
    ['Feed', 'CoinGecko endpoint type', 'Rows', 'Last fetch', 'Where'].forEach(function (x) { el('th', x, hr); });
    var tb = el('tbody', null, T);
    feeds.forEach(function (f) {
      var tr = el('tr', null, tb); el('td', f.label, tr);
      el('td', (f.endpoint_types || []).join(', ') || '—', tr, 'mono');
      el('td', num(f.rows), tr); el('td', when(f.last_fetch), tr);
      var w = el('td', null, tr); el('div', f.code_ref || '', w, 'mono'); el('div', f.basis || '', w, 'meta');
    });
  }

  function tokens(sol) {
    var T = $('toktable'); T.replaceChildren();
    var n = (sol.tokens || []).length;   // same definition as the enricher and the VM check: entries in solana.tokens
    if ($('tokcount')) $('tokcount').textContent = sol.summary ? sol.summary + (sol.entries !== sol.distinct_mints ? ' · ' + sol.entries + ' registry entries share ' + sol.distinct_mints + ' distinct mints' : '') : (n === 1 ? '1 token from the registry' : n + ' tokens from the registry');
    var hr = el('tr', null, el('thead', null, T));
    ['Token', 'Mint', 'Top pool (by liquidity)', 'Price', 'Links'].forEach(function (x) { el('th', x, hr); });
    var tb = el('tbody', null, T);
    (sol.tokens || []).forEach(function (t) {
      var tr = el('tr', null, tb);
      var a = el('td', null, tr); el('div', t.symbol || t.coingecko_id, a); el('div', t.symbol ? t.coingecko_id : 'symbol not recorded', a, 'meta');
      var m = el('td', null, tr, 'mono'); link(t.mint.slice(0, 6) + '…' + t.mint.slice(-4), t.links.solscan, m).title = t.mint;
      el('div', t.verified === true ? 'verified in registry' : (t.verified === false ? 'not in verification file' : 'verification not recorded'), m, 'meta');
      var p = el('td', null, tr);
      if (t.top_pool) {
        link(t.top_pool.name || t.top_pool.address.slice(0, 6) + '…', t.top_pool.links.geckoterminal, p);
        el('div', (t.top_pool.dex || 'dex not recorded') + ' · liquidity as stored $' + num(t.top_pool.reserve_usd) + ' · fetched ' + when(t.top_pool.fetched_at), p, 'meta');
      } else el('span', t.top_pool_note || 'not recorded', p, 'meta');
      var pr = el('td', null, tr);
      if (t.price) { link('$' + Number(t.price.usd).toPrecision(6), t.links.coingecko, pr); el('div', 'coins/markets · ' + when(t.price.fetched_at), pr, 'meta'); }
      else el('span', 'no price snapshot', pr, 'meta');
      var l = el('td', null, tr);
      link('GeckoTerminal', t.links.geckoterminal, l); el('span', ' · ', l); link('CoinGecko', t.links.coingecko, l); el('span', ' · ', l); link('Solscan', t.links.solscan, l);
    });
    var P = $('pools'); P.replaceChildren();
    [['Trending Solana pools', sol.trending_pools], ['New Solana pools', sol.new_pools]].forEach(function (g) {
      if (!g[1] || !g[1].length) return;
      el('h3', g[0], P).style.marginTop = '16px';
      var ul = el('ul', null, P, 'ev');
      g[1].forEach(function (x) { var li = el('li', null, ul); link(x.name || x.address.slice(0, 6) + '…', x.links.geckoterminal, li); el('span', ' · 24h volume $' + num(x.volume_24h_usd) + ' · ' + x.endpoint_type + ' · fetched ' + when(x.fetched_at), li, 'meta'); });
    });
  }

  function worked(w) {
    var W = $('worked'); W.replaceChildren();
    if (!w) { el('p', 'No ping in this snapshot has a measured window with stored prices at both ends yet.', W, 'mute'); return; }
    el('p', 'Ping #' + w.ping_id + ' traced to its ' + w.horizon_h + 'h outcome for ' + w.asset + '.', W);
    var ol = el('ol', null, W, 'steps');
    w.steps.forEach(function (s) {
      var li = el('li', null, ol); el('b', s.step + ': ', li); el('span', s.text + ' → ', li); el('b', s.value, li);
      var m = el('div', null, li, 'meta'); el('span', s.table + ' · ', m);
      link(s.source.endpoint_type, s.source.url, m);
      if (s.source.fetched_at) el('span', ' · fetched ' + when(s.source.fetched_at), m);
    });
    var ck = el('p', null, W, 'meta');
    ck.textContent = w.check.text + ': ' + (w.check.value == null ? 'not possible' : (w.check.value >= 0 ? '+' : '') + w.check.value.toFixed(2) + '%') +
      (w.check.btc_value != null ? ' (BTC over the same snapshots: ' + (w.check.btc_value >= 0 ? '+' : '') + w.check.btc_value.toFixed(2) + '%)' : '') + '. ' + w.note;
  }

  function render() {
    var p = data && data.provenance;
    if (!p) { $('status').textContent = 'This snapshot has no provenance block yet (the Umbrel job adds it every 5 minutes).'; return; }
    var s = $('shadow');
    if (p.shadow && (p.shadow.directional_estimates === 0 || p.shadow.scores === 0)) {
      s.hidden = false; s.replaceChildren(); el('strong', 'Shadow mode. ', s);
      el('span', p.shadow.text + ' ' + (p.forecasts && p.forecasts.line ? p.forecasts.line : 'Today: ' + num(p.shadow.directional_estimates) + ' directional estimates, ' + num(p.shadow.scores) + ' scores, ' + num(p.shadow.forecasts) + ' forecasts recorded.'), s);
    } else s.hidden = true;
    brain(p.brain || {live: [], illustrative: []}, p);
    lessons(p);
    pipeline(p.pipeline, p.feeds);
    feedsTable(p.feeds || []);
    tokens(p.solana || {});
    worked(p.worked_example);
    redraw();
  }
  function redraw() { document.querySelectorAll('.qcard').forEach(function (b) { wires(null, b); }); }
  function tick() {
    if (!data || !data.provenance) return;
    var all = (data.provenance.brain.live || []);
    all.forEach(function (c) { var b = document.getElementById(c.id); var w = b && b.querySelector('[data-clock]'); if (w) paintClocks(c, w); });
  }
  async function load() {
    try {
      var r = await fetch('data.json', {cache:'no-store',signal:typeof AbortSignal!=='undefined' && AbortSignal.timeout ? AbortSignal.timeout(25000) : undefined});
      if (!r.ok) throw Error('http');
      data = await r.json();
      var g = Date.parse(data.generated);
      $('status').textContent = 'Snapshot: ' + when(data.generated) + (Date.now() - g > 600000 ? ' · STALE' : '') + ' · refreshes every 5 minutes';
      render();
    } catch (e) {
      $('status').textContent = 'Live data unavailable; ' + (data ? 'showing previous snapshot' : 'awaiting first export');
    }
  }
  var rt; window.addEventListener('resize', function () { clearTimeout(rt); rt = setTimeout(redraw, 150); });
  let refreshPending=false;
async function refreshVisible(){
 if(document.hidden || refreshPending) return;
 refreshPending=true;
 try {await load()} finally {refreshPending=false}
}
document.addEventListener('visibilitychange',refreshVisible);
setInterval(refreshVisible,300000);
refreshVisible(); setInterval(tick, 30000);
})();
