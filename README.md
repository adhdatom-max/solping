# Sol Ping

**Sol Ping: a home-built AI agent that asks its own questions of Coingecko data.**

*Ping notices. Echo measures. Phoenix learns.*

Ping detects change. Echo measures the response. Phoenix learns the relationship.

Sol Ping runs on our own hardware at home, not in a big cloud. Its brain is called **Phoenix**. Phoenix runs at home on a 2013 Mac Pro "trashcan" (its two AMD FirePro D700 GPUs are nicknamed the Firebirds, hence the name Phoenix).

- **Live site:** https://ping.solplenum.vip/
- **Demo video:** https://youtu.be/IqM3AFIP9ms
- **Inside Phoenix (the questions it is asking):** https://ping.solplenum.vip/engine.html
- **Public data:** https://ping.solplenum.vip/data.json
- **Code:** https://github.com/adhdatom-max/solping

Built for the CoinGecko × Superteam *Long Tail: AI Agents with Coingecko Data* track.

## What it is

Sol Ping watches Polymarket odds and institutional news for sudden moves ("pings"). It then measures how crypto assets, including Solana tokens and onchain pools, "echo" each ping over the next 1, 6 and 24 hours, compared with Bitcoin.

Phoenix, the reasoning layer, writes down an interpretation of each ping and the assets that might react. Then the measurements decide whether it was right. **"Inside Phoenix"** shows the questions Phoenix is asking right now. Each question card shows its lifecycle (Curiosity → Investigation → Hypothesis → Prediction → Outcome → Lesson), its evidence, its baseline and its answer. A stage only lights up when a real database row exists.

Every number on the site comes from a stored row, with its source and fetch time.

## Built during the hackathon

The hackathon started on 1 December 2026. We checked the engine folder on 10 December 2026: all 86 files in it were last modified on or after **9 December 2026, 21:05 UTC**, and none before 1 December. There is no git history, so these dates show when files last changed, not when they were first written.

The parts in this submission are:
- the CoinGecko collectors (prices, market context, Solana onchain DEX pools, OHLC, event history) in `collectors/`;
- the export and provenance pipeline (`pipeline/`);
- the public site and the "Inside Phoenix" page (`site/`).

## How CoinGecko API is used

CoinGecko is the engine's market source of truth. The collectors call the **CoinGecko Pro API**, with the key read from the environment (`COINGECKO_API_KEY`) and sent as the `x-cg-pro-api-key` header. The key is never published.

| What | Endpoint | Collector |
|---|---|---|
| Prices for every tracked asset | `/coins/markets` (vs_currency=usd) | [`collectors/market_data.py`](collectors/market_data.py) |
| Registry check (CoinGecko ids, and the Solana mint CoinGecko lists for each) | `/coins/{id}` | [`collectors/market_data.py --verify`](collectors/market_data.py) |
| Market context | `/global`, `/coins/categories`, `/derivatives`, `/search/trending` | [`collectors/market_context.py`](collectors/market_context.py) |
| **Solana onchain DEX pools** | `/onchain/networks/solana/trending_pools`, `/new_pools`, `/tokens/{mint}/pools` | [`collectors/dex_context.py dex`](collectors/dex_context.py) |
| Intraday candles | `/coins/{id}/ohlc` (days=1; BTC, ETH, SOL, PAXG, XAUT, LINK, HYPE) | [`collectors/dex_context.py ohlc`](collectors/dex_context.py) |
| Event returns around Fed decisions | `/coins/{id}/market_chart/range` | [`collectors/history_v5.py`](collectors/history_v5.py) |
| Replay of the 9 Dec 2026 Fed decision, against Polymarket odds | `/coins/{id}/market_chart/range` | [`collectors/replay_fed.py`](collectors/replay_fed.py) |

How the numbers trace back:
- Echo measurements store the asset return and the return against BTC for each horizon (1, 6, 24 hours). They are worked out from the stored CoinGecko price snapshots.
- `/engine.html` lists every CoinGecko feed with its endpoint type, row count and last fetch time. Each question card links to a public CoinGecko coin page or GeckoTerminal pool, with the fetch time.
- The public data shows endpoint **types** only. No API URL with parameters, and no key, is ever published.

**Attribution:** every page that shows CoinGecko data carries "Data: CoinGecko", linked to https://www.coingecko.com.

## How Solana is used

- **Solana tokens in the registry.** `market_data.py --verify` reads each coin's Solana mint from CoinGecko's `/coins/{id}`, then checks on the public Solana RPC that the address is a token mint. On the live site on 10 December, the registry had 6 rows with a Solana mint: 4 rows for SOL and 2 for USDC (different themes), so 2 distinct tokens.
- **Onchain pool data from CoinGecko's onchain (GeckoTerminal) API:** Solana trending pools, new pools, and the pools for each verified mint.
- `/engine.html` shows each token with its top pool by liquidity, its price and fetch time, and links to the GeckoTerminal pool, the CoinGecko coin page and the Solscan token page.
- SOL is also an echo asset in its own right: Phoenix asks whether Solana moves after a ping, compared with BTC.
- No wallet, signing or payments.

## Screenshots (live, captured 10 December 2026, showcase v1.2)

| Home page, desktop | Home page, mobile |
|---|---|
| ![Home page, desktop](screenshots/home-desktop-1440x900.png) | ![Home page, mobile](screenshots/home-mobile-390x844.png) |

| Inside Phoenix, desktop | Inside Phoenix, mobile |
|---|---|
| ![Inside Phoenix, desktop](screenshots/inside-phoenix-desktop-1440x900.png) | ![Inside Phoenix, mobile](screenshots/inside-phoenix-mobile-390x844.png) |

| How Phoenix uses CoinGecko + Solana (strip) | Inside Phoenix, top of page, mobile |
|---|---|
| ![How Phoenix uses CoinGecko + Solana](screenshots/phoenix-strip-desktop.png) | ![Inside Phoenix, top, mobile](screenshots/inside-phoenix-top-mobile-390x844.png) |

| Linked-assets card expanded: BlackRock BUIDL on Abu Dhabi's ADI chain (desktop) | Worked example: XAUT against BTC (desktop) |
|---|---|
| ![BUIDL / ADI card, desktop](screenshots/buidl-adi-card-desktop.png) | ![XAUT worked example](screenshots/xaut-worked-example-desktop.png) |

More captures in `screenshots/`: `inside-phoenix-top-desktop-1440x900.png`, `buidl-adi-card-mobile.png`, `phoenix-strip-mobile.png`, `xaut-worked-example-mobile.png`.

## What's in this repo

```
collectors/
  market_data.py      CoinGecko Pro prices (/coins/markets) into signal_echo.db; --verify checks registry ids and Solana mints
  market_context.py   /global, /coins/categories, /derivatives, /search/trending into market_context.db
  dex_context.py      Solana onchain pools (`dex`) and OHLC candles (`ohlc`) into market_context.db
  history_v5.py       returns 1, 6 and 24 hours after past Fed decisions (/coins/{id}/market_chart/range) into history_v5.db
  replay_fed.py       one-off replay of the 9 Dec 2026 Fed decision: Polymarket odds vs CoinGecko prices
pipeline/
  export.py           reads the engine databases read-only and writes data.json (pings, events, stats)
  enrich.py           adds the "provenance" block to data.json: CoinGecko feeds, Solana tokens, pipeline counts, worked example
  brain.py            builds the "Inside Phoenix" question cards and checks them against schema v1
  illustrative.json   3 illustrative example questions (live:false, never mixed with live cards)
  validate_export.py  checks data.json before it is published: no private paths, addresses, keys or API hosts
site/
  index.html, app.js        the home page
  engine.html, engine.js    "Inside Phoenix"
screenshots/                live captures of both pages
.env.example                where your CoinGecko API key goes (empty)
```

**Not in this repo:** the Phoenix and fusion engine code, and the databases. They stay on the home machine.

## Setup

Needs Python 3.9 or newer. Standard library only, no installs. The only setting is your CoinGecko API key, read from the environment variable `COINGECKO_API_KEY`.

```bash
git clone https://github.com/adhdatom-max/solping
cd solping
cp .env.example coingecko.env      # put your own CoinGecko API key after COINGECKO_API_KEY=
set -a; source coingecko.env; set +a

# Offline self-tests (no key, no network):
cd collectors
python3 market_context.py --self-test
python3 dex_context.py --self-test
python3 history_v5.py --self-test
```

### Run the collectors

The collectors read and write SQLite files in their own folder (`collectors/`). They expect two files from the engine there, which are not in this repo:
- `signal_echo.db`, with a `registry` table (column `coingecko_id`) listing the tracked coins;
- `registry_verification.json`, written by `market_data.py --verify`, which lists the verified Solana mints.

```bash
cd collectors   # skip this line if you are already in collectors
python3 market_data.py --verify     # checks registry ids and Solana mints; writes registry_verification.json
python3 market_data.py              # prices for the registry coins -> signal_echo.db
python3 market_context.py all       # global, categories, derivatives, trending -> market_context.db (groups: fast, positioning, hourly, all)
python3 dex_context.py dex          # Solana trending, new and per-mint pools -> market_context.db
python3 dex_context.py ohlc         # 1-day OHLC candles -> market_context.db
python3 history_v5.py --limit 16    # Fed-decision event windows -> history_v5.db (add --report to print a summary)
python3 replay_fed.py               # replay of 9 Dec 2026 -> ./replay-fed-20261209/ (no options; starts straight away)
```

### Build the public data and view the site

```bash
# With a copy of the engine databases in a folder (for example ./engine-data), from the repo root:
python3 pipeline/export.py ./engine-data ./site/data.json
python3 pipeline/enrich.py ./engine-data ./site/data.json
python3 pipeline/validate_export.py ./site/data.json

# Serve the site locally:
cd site && python3 -m http.server 8080     # open http://localhost:8080 and http://localhost:8080/engine.html
```

To see the pages without any databases, just open the live site: https://ping.solplenum.vip/

In production, the collectors and Phoenix run as scheduled jobs on the home machine. A publish job runs every 5 minutes: it runs `export.py`, then `enrich.py`, checks the result with `validate_export.py`, and publishes one `data.json` to the public site. Everything opens the databases read-only.

## Live vs illustrative

- **Live** question cards are built from real database rows, using fixed templates. No model writes the wording. If a field is missing, the card says so (for example, "baseline not recorded").
- **Illustrative** cards are 3 static examples, shown in their own group and badged ILLUSTRATIVE. They never carry numbers, times or countdowns.

## Honest limits

- **Shadow mode:** directional estimates and scores are 0 today. The Phoenix code says "forward scoring disabled pending issuance-aligned prices". Until forward scoring is switched on with prices taken at the moment each estimate is issued, nothing is scored, and the site says so.
- Events that Phoenix found but a second source hasn't confirmed are labelled "Found by Phoenix, not yet confirmed by a second source".
- Experimental. This is not financial advice and not a forecast service.

## Attribution

Data: [CoinGecko](https://www.coingecko.com) (Pro API, including the onchain/GeckoTerminal endpoints), plus Polymarket and institutional news discovery.

## Licence

MIT © 2026 Andrew Henstock-Mawer
