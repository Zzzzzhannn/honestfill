# HonestFill

**A DEX backtester whose product is the gap between the backtest you would publish and the trades you would actually have got — priced one assumption at a time.**

Data provided by [CoinGecko](https://www.coingecko.com/en/api). Solana pools, real candles, dead pools left in. No wallet, no signing, no profit promises.

![HonestFill overview](assets/01-overview.png)

## The result that made us build it

We took **200 consecutive PumpSwap pools on Solana, created between 2026-11-26T08:40:52Z and 2026-11-27T08:12:55Z** — roughly one day of launches, at least 14 days old when recorded on 2026-12-11, with **no reserve, volume or quality filter**. Then we asked a simple question: how many of them can you still see?

**Six.** 3.0% pass the screen a trader browsing today would implicitly apply (reserve ≥ $5,000, 24h volume ≥ $100). 107 of the 200 traded exactly $0 in the last 24 hours; the median reserve is $1,289. All 200 still exist on chain — we checked every pool account read-only against Solana JSON-RPC at slot 480,133,965, and all 200 are owned by the PumpSwap AMM program `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`. They are not gone. They are just invisible to any backtest that starts from a trending list.

So HonestFill runs one mechanical strategy **five times on identical candles**, removing one flattering assumption per run, and reports what each assumption was worth in dollars per trade.

### Same cohort, same breakout signal, three horizons ($100 per trade)

| Strategy | Naive | Δ timing | Δ dead pools | Δ fee + impact | Δ stranded | Honest |
|---|---:|---:|---:|---:|---:|---:|
| Scalp — 48h, +25% / −12% | +$0.33 (24 trades) | $0.00 | **+$2.63** | −$4.51 | $0.00 | **−$1.55** (84 trades) |
| Swing — 7 days, +100% / −30% | +$10.62 (16 trades) | $0.00 | −$4.49 | −$5.81 | −$0.83 | **−$0.50** (65 trades) |
| Buy and hold — 7 days, no stop | +$82.11 (6 trades) | −$10.72 | **−$118.90** | −$3.52 | −$4.70 | **−$55.74** (40 trades) |

Three things in that table are worth more than the headline:

1. **Horizon decides which bias kills you.** Hold for a week with no stop and survivorship is worth $118.90 of imaginary expectancy per $100 trade — the naive backtest is six trades in the six pools that survived, one of which mooned. Scalp for 48 hours with a tight stop and the dead pools actually *helped* (+$2.63): they were volatile before they died, and a stop-loss truncates the death. We show that row rather than hiding it, because a tool that only reports the bias in the direction you expected is doing the same thing it accuses backtests of.
2. **Execution is the tax nobody budgets.** Fees plus constant-product price impact cost $3.52–$5.81 per $100 trade in every row — 3.5–5.8% of notional, per round trip, in pools whose median reserve is $1,289. At $2,000 an order the swing strategy's expectancy falls from −0.50% to **−36.05% of the order**. A backtest that does not state its size has not stated its result.
3. **None of these strategies has a proven edge, and the tool says so.** The swing's honest 95% bootstrap interval is −$13.58 … +$13.07 per trade over 65 trades: indistinguishable from coin flips with fees. Buy-and-hold is the only row whose interval (−$83.98 … −$10.65) excludes zero — in the wrong direction.

![Horizon table and equity curves](assets/02-horizon-and-equity.png)

![Buy and hold: +$82.11 naive, −$55.74 honest](assets/03-buy-and-hold.png)

## Run it (30 seconds, no API key, no dependencies)

Python 3.11+ standard library only. The recorded cohort ships in the repo, so every number above reproduces offline, exactly.

```bash
git clone <this repo> && cd honestfill
python3 app.py            # http://127.0.0.1:8765
python3 app.py --cli      # the five stages as a table
python3 app.py --cli --order-usd 500 --lookback 24 --hold-hours 48
python3 -m unittest discover -s tests -v
```

The web UI recomputes everything on each request: lookback, target, stop, hold, order size, fee, minimum signal volume, stranded haircut, what counts as "alive", and the historical reserve model are all dials. `/ledger.csv` exports every trade in every stage; `/api/run` returns the whole audit as JSON.

![Controls and order-size sensitivity](assets/04-controls-and-size.png)

### Record your own cohort

```bash
cp .env.example .env      # then export the key; it is read from the environment only
COINGECKO_API_KEY=... python3 scripts/record_snapshot.py --dex pumpswap --min-age-hours 336 --pages 10
COINGECKO_API_KEY=... python3 scripts/record_snapshot.py --dex raydium --min-age-hours 720 --pages 5 --out data/raydium.json.gz
HONESTFILL_SNAPSHOT=data/raydium.json.gz python3 app.py
```

## How CoinGecko API is used

CoinGecko is not a price feed bolted onto this tool; the choice of endpoint **is** the methodology.

| Endpoint | What it does here |
|---|---|
| `GET /onchain/pools/megafilter` with `networks=solana`, `dexes=pumpswap`, `pool_created_hour_min=336`, `sort=pool_created_at_desc`, `include=base_token,quote_token,dex` | Builds the universe **by when pools were created**, not by whether they are worth looking at today. Trending and top-volume lists cannot be used for this: by construction they contain only survivors. Megafilter's pool-age filter is what makes a launch cohort possible at all — it returns pools with $0 volume and three-figure reserves alongside the winners. (Analyst plan or above.) |
| `GET /onchain/networks/solana/pools/{address}/ohlcv/hour?aggregate=1&limit=1000&currency=usd` | Each pool's own hourly candles — 16,620 of them across the cohort, including for pools that no longer trade. A dead pool's history is still in the API; most backtests simply never ask for it. |
| Pool attributes from megafilter | `reserve_in_usd` sizes the AMM price impact, `base_token_price_usd` anchors the constant-k reserve rescaling, `volume_usd.h24` and `transactions.h24` define the naive "alive" screen, `pool_created_at` defines the cohort. |

210 keyed calls recorded the shipped snapshot (10 megafilter pages + 200 OHLCV). The key is sent as the `x-cg-pro-api-key` header, read from the environment, and never written to disk, logs or URLs. A 429 raises and stops rather than retrying around a rate limit. Responses are cached as a timestamped snapshot (`data/recorded_snapshot.json.gz`) labelled with its source and recording time, because a backtest audit whose numbers change on reload is not an audit — and because judges should not need a paid key to check our arithmetic.

## How Solana is used

The pools are real Solana AMM pools (PumpSwap), and the chain is used to verify that claim rather than to decorate it. `honestfill/solana_rpc.py` makes two read-only JSON-RPC calls — `getSlot` and batched `getMultipleAccounts` with a zero-length data slice — and records the owner, lamports and slot for every pool in the cohort. Result for the shipped snapshot: **200/200 accounts found at slot 480,133,965, all owned by `pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA`** (the PumpSwap AMM program).

That check carries a real distinction the tool depends on: "dead" here means nobody trades the pool, not that it vanished. A dead AMM pool can usually still be sold into — for whatever its remaining quote reserve is worth, which is exactly what the price-impact model charges. No wallet is ever loaded, nothing is signed, and no transaction is ever sent.

## Methodology

**Signal** (deliberately ordinary — the strategy is not the product): a closed hourly candle closes above the highest high of the previous 12 printed candles, on at least $1,000 of volume in that candle. One position per pool, 24h cooldown after an exit, fixed notional per trade. A stranded position blocks its pool for good, because the capital is still in there.

**The five stages.** Each removes exactly one assumption, so consecutive deltas are attributable:

0. **Naive** — only pools alive today; fill at the signal candle's close; no fee, no impact; target assumed first when a candle prints both; stops fill exactly at the stop.
1. **+ honest timing** — signal from a *closed* candle, entry at the next candle's open (and no trade at all if nothing prints within 3 hours); the entry candle is checked for stop and target; stop first when both print; a gap through the stop fills at the open, not at the price the stop promised.
2. **+ full cohort** — every pool that launched, dead ones included. Nothing else changes.
3. **+ fees & AMM price impact** — pool fee per leg plus constant-product impact on both legs. Buying `dx` into a quote reserve `x` returns tokens worth `x·dx′/(x+dx′)` at the pre-trade price; selling can never extract more than the quote reserve, however high the last printed price was.
4. **+ stranded positions written down** — if no candle prints near the exit deadline, the last printed price is not money. An explicit haircut (85% by default, adjustable) is applied before the AMM exit.

**Reserves, honestly.** CoinGecko's `reserve_in_usd` is the *current* value of both sides combined; the quote side of a balanced constant-product pool is half. Using today's reserve for a trade two weeks ago would be wrong in a known direction for a collapsed pool, so by default we rescale it with constant-product arithmetic: with `x·y = k` and `P = x/y`, the quote reserve is `x = √(k·P)`, so `x_then = x_now · √(P_then / P_now)` if liquidity was never added or removed. LP changes and accrued fees break that assumption. It is an estimate with a stated assumption, not a measurement — and the UI has a switch to the raw current reserve so you can see how much the answer depends on it.

**Censoring.** A position whose deadline falls after the recording ends has an unknown outcome. Counting it as stranded would manufacture losses; marking it at the last print would manufacture returns. Such positions are excluded and counted in the open (the swing row: 2 censored, 1 stranded).

**Uncertainty.** Expectancy gets a seeded percentile-bootstrap 95% interval (2,000 resamples), and the verdict is mechanical: interval above zero, below zero, crossing zero, or too few trades. Deltas are per trade, because the honest universe legitimately contains more trades than the survivor-only one; totals and equity curves are shown beside them.

## What this does not know

- **Historical reserves are estimated, not observed** (see above). This is the largest modelling assumption in the tool.
- **Hourly candles are not ticks.** Stop-before-target and gap-at-open are conventions, stated rather than buried. It is also why the timing delta is often $0.00 here: CoinGecko's next hourly open usually equals the previous close, so the fill only moves when a pool gaps or stops printing — the buy-and-hold row shows that costing $10.72 a trade. At minute resolution, or with a latency model, that line grows.
- **The stranded haircut is a dial, not a measurement.** 85% is a choice; move it and watch the row move.
- **One cohort, one DEX, one day of launches.** 200 pools is enough to price the biases and far too few to certify a strategy. PumpSwap launches are also an extreme population — the same audit on Raydium majors would produce smaller numbers, and `scripts/record_snapshot.py` is there so you can find out rather than take our word for it.
- **No MEV, priority fees, failed transactions, token taxes, freeze authority or LP removal mid-trade.** Real Solana fills are worse than the honest line, not better.
- **Pool fee is a setting** (0.25% per leg by default, PumpSwap's standard total): megafilter does not publish the fee tier for these pools.
- **Fixed notional, unlimited concurrent positions.** This measures per-trade expectancy, not a capital-constrained portfolio with correlation between simultaneous launches.
- The breakout is one mechanical rule. The biases are properties of the market and the accounting, but their exact dollar values are properties of this strategy on this cohort.

## Layout

```
app.py                        web UI or CLI
honestfill/engine.py          signals, five stages, AMM math, bootstrap, verdict
honestfill/coingecko.py       megafilter cohort + pool OHLCV (key from env, 429 = stop)
honestfill/solana_rpc.py      read-only getSlot / getMultipleAccounts
honestfill/server.py          stdlib web UI, hand-drawn SVG charts, CSV + JSON
honestfill/snapshot.py        timestamped recorded cohorts
scripts/record_snapshot.py    record a fresh cohort with your own key
data/recorded_snapshot.json.gz  the shipped cohort (public market data only)
data/recorded_results.json    the numbers in this README, machine-readable
tests/                        33 offline tests: AMM math, no-lookahead, entry-candle
                              stops, gaps, dead pools, censoring, CI, parsers
docs/DEMO_SCRIPT.md           the 3-minute demo, word for word
```

## Tests and CI

33 offline tests, no network and no key, on Python 3.11 / 3.12 / 3.13. They cover the places a backtester usually lies to itself: constant-product fills checked against `k` arithmetic, a sale that cannot extract more than the reserve, a signal that cannot see the future, a stop inside the entry candle, both legs printing in one candle, a gap through the stop, no print to enter on, a dead pool that stays in the universe, a stranded position that is haircut rather than marked, a censored position that is neither, and a snapshot whose honest universe is the whole cohort.

## Licence

MIT. Data provided by CoinGecko; pool accounts verified against Solana JSON-RPC. Not financial advice — a measurement instrument. If it tells you your strategy has no proven edge, it is working.
