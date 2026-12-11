# Submission text — Long Tail: Trading & Financial Markets with CoinGecko Data

Placeholders to fill at submit time: `REPO_URL`, `VIDEO_URL`, `DEMO_URL` (optional).

---

**Project name:** HonestFill — the backtest you published vs the trades you would have got

**One line:** A Solana DEX backtester with no survivorship bias that prices each flattering assumption — dead pools, lookahead fills, fees and AMM price impact, stranded exits — in dollars per trade, and refuses to call an edge proven when the confidence interval crosses zero.

**Links:** Repo REPO_URL · Demo video (≤3 min) VIDEO_URL · Live demo DEMO_URL

## What we built

Most DEX backtests start from a trending or top-volume list, which by construction contains only survivors, then fill at the signal candle's close, charge no price impact, and mark positions that never printed an exit at their last price. HonestFill inverts the universe construction and then measures the damage.

Using CoinGecko's onchain megafilter with a pool-age filter and creation-time sort, we take a **launch cohort**: consecutive Solana pools by when they were created, with no reserve, volume or quality filter. The shipped cohort is 200 PumpSwap pools created 2026-11-26T08:40:52Z to 2026-11-27T08:12:55Z, recorded 2026-12-11, with 16,620 hourly pool candles. **Only 6 of the 200 (3.0%) are still alive** by the screen a trader browsing today would apply; 107 traded exactly $0 in the prior 24 hours and the median reserve is $1,289. All 200 pool accounts were verified read-only on Solana at slot 480,133,965, all owned by the PumpSwap AMM program.

One mechanical breakout strategy then runs five times on identical candles, removing exactly one assumption per stage: naive → honest timing (closed-candle signal, next-open entry, entry candle checked, stop first, gaps fill at the open) → full cohort including dead pools → pool fees plus constant-product price impact on both legs sized against each pool's real CoinGecko reserve → stranded positions written down instead of marked at the last print. Positions whose deadline falls after the recording are censored — excluded and counted. Output: per-bias dollar deltas, equity curves for all five stages, order-size sensitivity, a full trade ledger (CSV/JSON), a seeded bootstrap confidence interval for expectancy, and a mechanical verdict.

## The numbers (real cohort, $100 per trade, nothing tuned away)

- **Swing, 7 days, +100%/−30%:** naive +$10.62/trade (16 trades) → dead pools −$4.49 → fees+impact −$5.81 → stranded −$0.83 → honest **−$0.50/trade** (65 trades, 95% CI −$13.58…+$13.07). Verdict: edge not proven.
- **Buy and hold, 7 days, no stop:** naive +$82.11 (6 trades in the 6 survivors) → timing −$10.72 → dead pools **−$118.90** → fees+impact −$3.52 → stranded −$4.70 → honest **−$55.74/trade** (40 trades, 10 stranded, CI entirely below zero).
- **Scalp, 48h, +25%/−12%:** naive +$0.33 → dead pools **+$2.63** (they were volatile before they died, and a stop truncates the death — we show the row where survivorship does not flatter) → fees+impact −$4.51 → honest −$1.55.
- **Size:** the swing at $2,000 an order returns −36.05% of notional per trade. A backtest that does not state its size has not stated its result.

The listing said the numbers must be right and the risk visible, and that we do not need to show profits. This is that tool: it shows a strategy losing its entire apparent edge to accounting, and says so.

## How CoinGecko API is used

`GET /onchain/pools/megafilter` (networks=solana, dexes, `pool_created_hour_min`, `sort=pool_created_at_desc`, include base/quote token and DEX) builds the cohort by creation time — the pool-age filter is what makes a survivorship-free universe possible, since it returns $0-volume pools alongside winners. `GET /onchain/networks/solana/pools/{address}/ohlcv/hour` supplies each pool's own candles, including dead pools. `reserve_in_usd` sizes AMM impact (both sides combined; quote side is half, rescaled to trade time with constant-product arithmetic `x_then = x_now·√(P_then/P_now)`, with a UI switch to the raw reserve), `volume_usd.h24` defines the naive alive screen. 210 keyed calls recorded the shipped snapshot; the key comes from the environment only, is sent as a header, and a 429 stops the run. The timestamped snapshot ships in the repo so judges reproduce every number offline without a paid key, and `scripts/record_snapshot.py` records a fresh cohort on any DEX. Data provided by CoinGecko, attributed in the UI and README.

## How Solana is used

Real PumpSwap AMM pools on Solana, verified against the chain: read-only `getSlot` and batched `getMultipleAccounts` JSON-RPC confirm every pool account, its owner program and the slot. "Dead" therefore means untraded, not vanished — which matters, because a dead AMM pool can still be sold into for whatever quote reserve remains, and the impact model charges exactly that. No wallet, no signing, no transactions.

## Engineering

Python standard library only, zero dependencies, local web UI with hand-drawn SVG charts (no CDN), CLI, CSV ledger and JSON API. 33 offline tests covering constant-product math against k arithmetic, no-lookahead signals, entry-candle stops, stop-and-target in one candle, gaps through stops, dead pools staying in the universe, stranded vs censored positions, bootstrap intervals and parsers. CI on Python 3.11/3.12/3.13, MIT, `.env.example`, setup is `python3 app.py`.

## Honest limitations

Historical reserves are estimated from current reserves under a stated constant-k assumption; hourly candles are not ticks (which is why the timing delta is often $0.00 until a pool gaps); the stranded haircut is an adjustable assumption; one cohort on one DEX is enough to price biases, not to certify a strategy; no MEV, priority fees, failed transactions or token taxes, so real fills are worse than our honest line. All of this is in the UI, not a footnote.
