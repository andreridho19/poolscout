# PoolScout

**PoolScout is an AI-agent-style screener for brand-new Solana liquidity pools.**
It polls the CoinGecko Onchain API for newly created pools, scores each one with a
transparent model, and — for every pool that passes — goes one step further than
an alert bot: it **prepares the trade**. Using the Jupiter quote API it builds a
paper trade ticket (estimated output, price impact, route) for a configurable
SOL amount, and delivers it all as a plain-language reasoning alert, to Telegram
or to stdout in dry-run mode. Preparation only: PoolScout never signs or
executes anything (see the safety boundary below).

Built for the Superteam × CoinGecko **Long Tail Hackathon** (AI Agents track).

## Demo video

**[Watch the 2:33 demo](demo/poolscout-demo.mp4)** — a real PoolScout scan: 20 brand-new Solana pools pulled from the CoinGecko Onchain API, scored, and the one pool that passed gets a prepared (paper, never executed) Jupiter trade ticket, with every number traced to the API field it came from.


## How CoinGecko API is used

PoolScout was built for the Superteam × CoinGecko Long Tail Hackathon
(AI Agents track), starting December 2026, and the CoinGecko Onchain API is
its only market-data source:

- **`GET /networks/solana/new_pools`** (with `include=base_token,quote_token,dex`)
  — the discovery feed. Every pool PoolScout knows about comes from this
  endpoint; all screening metrics (liquidity, volume, transactions, FDV,
  price, pool age) are fields of this response.
- **`GET /networks/solana/tokens/{address}/info`** — enrichment for
  shortlisted pools: the GeckoTerminal `gt_score` (risk flag) and the
  token's `decimals` (used to convert Jupiter's raw quote amounts).
- **Pro vs public, one swap point** — with `COINGECKO_API_KEY` set,
  PoolScout calls the CoinGecko Pro Onchain API
  (`https://pro-api.coingecko.com/api/v3/onchain`, header
  `x-cg-pro-api-key`); without a key it uses the free public GeckoTerminal
  API (`https://api.geckoterminal.com/api/v2`), which serves the same
  Onchain data. The choice lives in exactly one place, `poolscout/config.py`.

One deliberate separation: the trade-preparation quotes come from
**Jupiter's** public quote API, not CoinGecko — CoinGecko data decides
*which* pools deserve a prepared trade and provides the risk picture;
Jupiter prices the hypothetical trade. Each figure in an alert is labelled
with the API it came from.

## Trade preparation, never execution — the safety boundary

The AI Agents brief asks for agents that act, not just alert — so PoolScout
prepares trades. It is equally deliberate about where the action stops:

- PoolScout **holds no private key** and connects **no wallet**.
- It calls Jupiter's read-only `/quote` endpoint only — never `/swap`,
  never builds, signs, or sends a transaction.
- Every ticket is a **paper** preparation for a human to review: the input
  amount is a configuration value, the output/impact/route are copied from
  Jupiter's response, and the alert states in plain words that nothing was
  signed or executed.

## The one rule: every number traces to CoinGecko data

Judges can audit any alert. Each figure in an alert is copied from a named field
of a CoinGecko API response for that pool:

| Alert line | API source field |
|---|---|
| Liquidity | `attributes.reserve_in_usd` |
| Volume (h24 window) | `attributes.volume_usd.h24` |
| Buys / sells / buyers / sellers | `attributes.transactions.h24` |
| FDV | `attributes.fdv_usd` (often `null` for new pools — the alert says "not reported by the API" instead of guessing) |
| Token price | `attributes.base_token_price_usd` |
| Price change (h24) | `attributes.price_change_percentage.h24` |
| Pool age | derived from `attributes.pool_created_at` vs fetch time |
| GT score (when shown) | `gt_score` from `/networks/solana/tokens/{address}/info` |
| Token name / symbol | the response's `included` array (requested via `include=base_token,quote_token,dex`) |

The prepared-trade section follows the same rule, against the Jupiter quote
response:

| Alert line | API source field |
|---|---|
| Estimated output | `outAmount` from the Jupiter quote response (raw; converted with `decimals` from the CoinGecko token `/info` endpoint when available — the conversion is labelled, and the raw figure is always shown) |
| Price impact | `priceImpactPct` from the Jupiter quote response, reproduced verbatim |
| Route | `routePlan` from the Jupiter quote response (step count + AMM labels) |
| No-route case | Jupiter's own `error` text, quoted — a quote is never invented |

The only arithmetic is two labelled ratios: volume ÷ liquidity, and the buy
share of transactions. Nothing is estimated or hallucinated; market data
comes only from CoinGecko, trade quotes only from Jupiter, and each figure
is labelled with its source.

## How it works

1. **Fetch** — `GET /networks/solana/new_pools` (with `include=base_token,quote_token,dex`),
   one or more pages of 20 pools.
2. **Score** — every pool gets 0–100 points from the model below.
3. **Shortlist** — pools at or above the threshold (default 55) make the cut.
4. **Enrich** — the top few shortlisted pools get one extra call to the token
   `/info` endpoint for their GeckoTerminal `gt_score` (reported in the alert
   and used as a risk flag; it does not change the score) and the token's
   `decimals` (used by step 5).
5. **Prepare the trade** — for every shortlisted pool, PoolScout requests a
   Jupiter quote for the configured paper amount of SOL (default 0.1 SOL,
   slippageBps default 100) and builds a trade ticket from the response:
   estimated output, price impact, route. If Jupiter has no route yet —
   common for pools that are seconds old — the ticket says so plainly, with
   Jupiter's own error. Nothing is signed or executed; there is no wallet.
6. **Alert** — a reasoning message per shortlisted pool: why it passed, the
   key metrics, the risks, the prepared trade, the token address, and a
   GeckoTerminal link.

## The scoring model (0–100, fully transparent)

| Component | Max | How it is computed |
|---|---|---|
| Liquidity depth | 30 | Log scale on `reserve_in_usd`: 0 pts at ≤ $500, 30 pts at ≥ $250,000 |
| Turnover | 25 | `volume_usd.h24 / reserve_in_usd` in bands: <0.05 → 2, <0.3 → 10, <1 → 18, 1–5 → **25**, 5–15 → 18, >15 → 8 (extreme churn smells like wash trading) |
| Buy/sell balance | 20 | Buy share of `transactions.h24`: 50–70% → **20**, 40–50% or 70–80% → 14, 30–40% or 80–90% → 8, otherwise 3; fewer than 10 trades caps it at 3 (not enough data) |
| Age window | 15 | From `pool_created_at`: <2 min → 2, <10 min → 6, <1 h → 12, 1–6 h → **15** (new but survived its first hour), <24 h → 12, <48 h → 6, older → 2 |
| FDV sanity | 10 | `fdv_usd`: null → 3 (unknown, unverifiable), <$10k → 2, <$50k → 6, $50k–$1M → **10**, ≤$10M → 8, ≤$50M → 5, above → 2 |

Risk notes in alerts are generated the same way — each one is triggered by, and
quotes, an actual field (very young pool, liquidity under $10k, more sells than
buys, h24 price change ≤ −50%, missing FDV, GT score under 30).

The model lives in `poolscout/scoring.py`; this table and the code are kept in sync.

## Setup

Requirements: Python 3.10+. **No third-party packages** — stdlib only.

```bash
git clone <this repo> && cd poolscout
cp .env.example .env   # then fill in your own values
```

Environment variables (see `.env.example`):

| Variable | Required | Purpose |
|---|---|---|
| `COINGECKO_API_KEY` | No | If set, PoolScout uses the CoinGecko **Pro** Onchain API (`https://pro-api.coingecko.com/api/v3/onchain`, header `x-cg-pro-api-key`). If unset, it uses the free public GeckoTerminal API (`https://api.geckoterminal.com/api/v2`). The swap lives in one place: `poolscout/config.py`. |
| `TELEGRAM_BOT_TOKEN` | No | Telegram Bot API token for alert delivery. |
| `TELEGRAM_CHAT_ID` | No | Chat to receive alerts. If either Telegram variable is unset, PoolScout runs in **dry-run mode** and prints alerts to stdout. |
| `POOLSCOUT_SCORE_THRESHOLD` | No | Alert threshold, default 55. |
| `POOLSCOUT_PAGES` | No | Pages of new pools per scan, default 1 (20 pools). |
| `POOLSCOUT_ENRICH_LIMIT` | No | Max token-info lookups per scan, default 5. |
| `POOLSCOUT_PAPER_TRADE_SOL` | No | Paper SOL amount each trade ticket is prepared for, default 0.1. Preparation only — no wallet, no execution. |
| `POOLSCOUT_SLIPPAGE_BPS` | No | Slippage setting sent to the Jupiter quote API, default 100 (1%). |

No Jupiter key or wallet configuration exists — the quote API is public and
PoolScout has nothing to sign with, by design.

> ⚠️ **Never commit a real key.** `.env` is git-ignored. A leaked API key in a
> public repo is both a security incident and — for this hackathon — a
> disqualification.

## Run

```bash
# One scan, alerts printed to stdout if Telegram is not configured:
python -m poolscout run --once

# Continuous scanning every 5 minutes (each pool is alerted only once):
python -m poolscout run --loop --interval 300

# Tune on the command line:
python -m poolscout run --once --threshold 60 --pages 2 --dry-run

# Prepare larger paper tickets (still preparation only, never execution):
python -m poolscout run --once --paper-sol 0.5 --slippage-bps 200
```

Example alert — **actual output** of a live `run --once` smoke test against
the public APIs (2026-12-02 02:13 UTC). This pool was about a minute old and
Jupiter already had a route for it, so the ticket carries a real quote:

```
PoolScout alert — PigeonWifCigar42 (PWC42) / SOL

Score: 64/100 (liquidity 21, turnover 18, buy/sell 20, age 2, FDV 3)
Pool age: 1 min (created 2026-12-02 02:12 UTC)
Liquidity (reserve_in_usd): $41,891
Volume, API h24 window (volume_usd.h24): $37,952
Transactions, API h24 window: 163 buys / 87 sells (116 buyers, 35 sellers; 65% buys)
FDV (fdv_usd): not reported by the API
Token price (base_token_price_usd): $0.0000212829
Price change, API h24 window: +6.0%
GT score (token info endpoint): 2.1/100

Why it passed:
- Liquidity is real for a new pool: reserve_in_usd = $41,891.
- Active trading: volume_usd.h24 = $37,952, which is 0.9x the pool's liquidity.
- Two-sided flow: 163 buys vs 87 sells in the h24 window (65% buys) — not a one-way dump.

Risks:
- Very young pool: created 1 min ago (pool_created_at) — almost no track record.
- FDV/market cap not yet reported by the API (fdv_usd is null), so valuation cannot be verified.
- Low GeckoTerminal score: gt_score is 2.1/100 on the token info endpoint.

Prepared trade (paper, NOT executed):
- Input (paper amount): 0.1 SOL = 100,000,000 lamports, slippageBps setting: 100
- Estimated output (Jupiter outAmount): 334,414.82 PWC42 (raw outAmount 334414822059 converted with decimals = 6 from the GeckoTerminal token info endpoint)
- Price impact (Jupiter priceImpactPct, as returned): 0
- Route (Jupiter routePlan): 1 step(s) via Meteora DAMM v2
- Status: PREPARED ONLY — nothing was signed or executed. PoolScout holds no private key and no wallet is connected.

Token: <redacted>
Pool: https://www.geckoterminal.com/solana/pools/3vmKgGZKgvLqwsxi9rvkHKycNCo9RGPr7Ad8Du57QNpY
Data: CoinGecko Onchain API (GeckoTerminal, public), fetched 2026-12-02 02:13 UTC. Every figure above is copied from that API response or the Jupiter quote response.
```

Note: the GT-score line only appears once GeckoTerminal has indexed the token —
the `/info` endpoint returns 404 for tokens that are only seconds old, and
PoolScout treats that as "no score yet" rather than an error. The prepared
trade behaves the same way: when Jupiter answers that the token is not yet
tradable or has no route, the ticket prints "No route available yet — trade
cannot be prepared" with Jupiter's own error text instead of a quote.

## Rate limits

The free public CoinGecko API allows roughly 30 calls/minute. PoolScout enforces a
minimum 2.2 s between CoinGecko calls (≈27/min ceiling) and retries HTTP 429 with
exponential backoff, honouring `Retry-After`. A default scan costs
1 + (shortlist enrichment, ≤5) CoinGecko calls, plus one Jupiter quote call
per shortlisted pool (a separate, keyless API).

A note on the Jupiter endpoint: the public v6 quote host
(`quote-api.jup.ag/v6`) currently returns empty replies — it has been
retired in favour of the Swap API host (`lite-api.jup.ag/swap/v1`), which
takes the same parameters and returns the same fields. PoolScout tries the
v6 host first and falls back only on transport-level failure; an
authoritative API error (no route, token not tradable) is always reported
as-is. The base list lives in `poolscout/config.py` (`JUPITER_API_BASES`).

## Tests

Offline tests parse trimmed recordings of real API responses and check the
parser, scoring range, the trade-ticket builder (real quote fixture +
no-route error fixture), and that alerts contain the fixtures' own figures:

```bash
python -m unittest discover -s tests
```

## Project layout

```
poolscout/
├── poolscout/
│   ├── config.py     # API base/key swap + env handling (the only config place)
│   ├── client.py     # CoinGecko Onchain client: throttling + 429 backoff
│   ├── models.py     # Pool dataclass + JSON:API response parsing
│   ├── scoring.py    # The transparent 0–100 scoring model + risk flags
│   ├── jupiter.py    # Trade preparation: Jupiter quote client + trade tickets (quotes only — no keys, no signing, no /swap)
│   ├── reasoning.py  # Alert text generation (API fields only)
│   ├── notify.py     # Telegram delivery, or stdout in dry-run mode
│   └── cli.py        # `run --once` / `run --loop --interval N`
├── tests/            # Offline fixture tests (CoinGecko + Jupiter fixtures)
├── SUBMISSION.md     # Hackathon submission description (paste-ready)
├── .env.example      # Variable names only — no real values
└── pyproject.toml    # Stdlib-only package, `poolscout` console script
```

## Scope of v2

Solana only, new pools only, one scoring model, Telegram/stdout delivery,
and paper trade preparation via Jupiter quotes (added in v2 on top of the
v1 screening agent). Not financial advice — PoolScout surfaces data,
reasoning and a prepared ticket; it does not recommend buying anything, it
never executes, and most brand-new pools are extremely risky.
