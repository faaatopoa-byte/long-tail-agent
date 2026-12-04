# Long Tail Agent — Solana Token Due Diligence + "Why Did It Move?"

An agent that takes a Solana token address (or ticker) and writes a short
due-diligence memo where **every figure is traceable to a CoinGecko API
endpoint call with a fetch timestamp**. If data is missing, the memo says so
in a Data Gaps section instead of filling the hole with a guess.

Built for the Long Tail hackathon (Superteam Earn × CoinGecko), AI Agents
track. This project was built during the hackathon, starting 1 Dec 2026.

## What it does

Input: a Solana token contract address, or a ticker symbol that the agent
resolves to an address through pool search.

Output memo sections:

- **Price** — current price (cross-checked across two endpoints), 24h change,
  7d change computed from daily OHLCV closes, 24h volume, market cap, FDV.
- **Liquidity** — total reserve across pools, top pools with DEX, reserve,
  volume, buy/sell counts and pool creation dates.
- **Holders** — holder count, top-10 concentration, largest wallets.
- **Security** — GT score, mint/freeze authority, honeypot flag, developer
  holding share.
- **Category context** — the token's CoinGecko category, its 24h move, and
  comparable tokens in the same category.
- **Why did it move?** — a plain-language explanation built only from price
  action, volume vs its 7-day median, pool buy/sell flow, new pool creation,
  liquidity events, and category movement.
- **Risk score** — a transparent 0–100 rule-based score. Every rule, its
  points and its evidence are printed in the memo.
- **Sources** — every endpoint called, with timestamps. Figures carry `[n]`
  citations into this list.

## Setup

Requirements: Python 3.10+ (standard library only, nothing to install) and a
CoinGecko API key with Analyst plan access (hackathon builders claim a free
Analyst key through the Long Tail access form; access runs to 31 Dec 2026).

```bash
cp .env.example .env
# edit .env and set COINGECKO_API_KEY=<your key>  (never commit .env)
```

Run it:

```bash
# Live mode (uses COINGECKO_API_KEY from the environment or .env)
python3 agent.py <token_address_or_ticker>

# JSON output
python3 agent.py <token_address_or_ticker> --json

# Offline demo on bundled sample data (no key needed, clearly labeled)
python3 agent.py SMPL --mock

# Write a memo JSON for the HTML demo page
python3 agent.py SMPL --mock --out demo/memo.json
cd demo && python3 -m http.server 8000   # then open http://localhost:8000
```

### Autonomous modes

The agent also works on its own schedule, not only when asked:

```bash
# Watchlist: re-check every token in watchlist.txt and alert on material
# changes since the last run (risk band change, ±15% price move, new pool,
# sharp move). State is kept in watch-state.json between runs.
python3 agent.py --watchlist watchlist.txt

# Trending screen: take the base tokens of Solana's trending pools, run the
# full due-diligence pass on each, and rank them by risk score.
python3 agent.py --trending 3
```

Run the watchlist from cron or any scheduler for a standing monitor; each
run prints a dated report and updates the state file.

## How CoinGecko API is used

Base URL: `https://pro-api.coingecko.com/api/v3`, authenticated with the
`x-cg-pro-api-key` header. CoinGecko data drives every section of the memo:

| Endpoint | Used for |
| --- | --- |
| `GET /onchain/search/pools?query=` | Resolve a ticker to a Solana token address via its deepest pool |
| `GET /onchain/networks/solana/tokens/{address}/info` | Name/symbol, CoinGecko coin ID, GT score + breakdown, holder distribution, mint/freeze authority, honeypot flag, developer holding |
| `GET /onchain/networks/solana/tokens/{address}` | Price, FDV, market cap, total reserve across pools, 24h volume, last trade |
| `GET /onchain/simple/networks/solana/token_price/{address}` | Price cross-check, 24h price change, 24h volume, market cap, total reserve |
| `GET /onchain/networks/solana/tokens/{address}/pools` | Top pools: reserve, volume, price change, buy/sell counts, pool age |
| `GET /onchain/networks/solana/tokens/{address}/top_holders` | Largest holder wallets and their share of supply |
| `GET /onchain/networks/solana/tokens/{address}/ohlcv/day` | Daily candles: 7d change, largest 1-day move, volume vs 7-day median |
| `GET /onchain/networks/solana/pools/{pool}/liquidity_events` | Recent add/remove liquidity (attempted; CoinGecko returns HTTP 400 "not tracked" for Solana pools, reported as a data gap) |
| `GET /onchain/networks/solana/trending_pools` | Trending screen: base tokens to run due diligence on |
| `GET /coins/{id}` | CoinGecko categories for the token's coin listing |
| `GET /coins/categories/list` | Map category names to category IDs |
| `GET /coins/categories` | Category market cap and its 24h change |
| `GET /coins/markets?category=` | Comparable tokens in the same category (24h/7d changes) |

Endpoint paths and response fields were verified against the CoinGecko API
docs (docs.coingecko.com) and the Long Tail Builder Kit. Data by CoinGecko
API, shown wherever data appears.

## How Solana is used

The agent works entirely on Solana market structure:

- All onchain queries use the CoinGecko/GeckoTerminal network ID `solana`:
  token prices from Solana DEX pools, pool reserves and creation times,
  buy/sell flow, liquidity events, and holder distribution for Solana token
  accounts.
- Holder entries link to Solscan explorer pages for manual verification.
- The "why did it move" analysis reads Solana pool behavior directly: new
  pool creation, liquidity adds/removes, and volume shifts on the token's
  deepest Solana pool.

## Risk score rules

0–100, higher = riskier. Points: liquidity under $10k +30 / $10–50k +20 /
$50–250k +10 (unknown +15); top-10 holders over 50% +25 / 30–50% +15 /
15–30% +8 (unknown +10); mint authority active +15; freeze authority active
+10; honeypot flag +30 (unknown +5); developer holding over 20% +10 /
10–20% +5; GT score under 40 +10 / 40–60 +5; all top pools under 7 days old
+10 / oldest under 30 days +5; 24h volume over 3× liquidity or under 1% of
liquidity +5. Bands: 0–24 Low, 25–49 Moderate, 50–74 High, 75–100 Very high.
The memo prints each rule with its evidence and citation.

## Screenshots

Live captures (real CoinGecko data, 4 Dec 2026):

- `screenshots/demo-bonk-live.png` — demo page rendering a live BONK memo
- `screenshots/demo-sol-live.png` — demo page rendering a live Wrapped SOL memo

## Live verification notes

Verified against the live API on 4 Dec 2026 with a hackathon Analyst key:
SOL (address input) and BONK (ticker input, resolved through pool search)
both produce complete memos with per-figure citations. Two live-data
findings shaped the code: the search endpoint returns no `included`
tokens, so ticker resolution derives addresses from relationship IDs and
pool names; and `liquidity_events` returns HTTP 400 ("not tracked for
this network or DEX") for every Solana DEX checked, so the memo reports
that as an explicit data gap instead of failing. Pool-age risk uses the
oldest of all returned pools, and pools whose reserve exceeds 500× their
24h volume are flagged in the memo as needing caution.

## Demo video

<!-- TODO before submission: add the ≤3-minute demo video link (YouTube, Loom or X). -->

## Notes

- Mock mode (`--mock`) uses bundled sample responses in
  `mock/sample_token.json` and labels all output as sample data. It exists so
  the demo runs end-to-end without a key; live mode is the real product.
- Holder data is beta per CoinGecko docs; distribution includes all wallet
  types (CEX, treasury, pools).
- The agent never invents numbers: failed or empty endpoint responses land in
  the memo's Data Gaps section.
- Not financial advice.

Data by CoinGecko API.
