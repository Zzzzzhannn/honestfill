# HonestFill — demo script (≤ 3 minutes)

Screen: `python3 app.py`, browser at 1280px, default swing view. Speak the
numbers exactly as they appear; do not round them into something better.
Total spoken words ≈ 400, which is about 2:40 at a normal pace.

---

**[0:00 — overview, cursor on the 6/200 card]**

> This is one day of Solana launches. Two hundred consecutive PumpSwap pools,
> created on the 26th and 27th of November, pulled from CoinGecko by when
> they were *created* — no volume filter, no quality filter. Fourteen days
> later, six of them are still visible. The other hundred and ninety-four
> are the pools your backtest never met.

**[0:22 — the naive and honest cards]**

> HonestFill runs one ordinary breakout strategy five times on identical
> candles, and removes one flattering assumption per run. The naive version —
> survivors only, fill at the signal close, no fees — makes ten dollars
> sixty-two per hundred-dollar trade. The honest version loses fifty cents.
> Eleven dollars and thirteen cents a trade of that edge was never there.

**[0:48 — scroll to the stage table, trace the delta column]**

> And here is where it went. Putting the dead pools back: minus four
> forty-nine. Paying the pool fee and the actual constant-product price
> impact, sized against each pool's real CoinGecko reserve: minus five
> eighty-one. Writing down the position that never printed an exit: minus
> eighty-three cents. Timing is zero at this horizon, and I'll show you why
> that's a finding and not a bug.

**[1:15 — horizon table]**

> Same cohort, three horizons, all of them on screen. Scalp for forty-eight
> hours and the dead pools actually *help* you — plus two sixty-three —
> because they were volatile before they died and your stop-loss truncates
> the death. We didn't hide that row. Hold for a week with no stop, and
> survivorship is worth a hundred and eighteen dollars ninety of imaginary
> expectancy per hundred-dollar trade. Plus eighty-two naive, minus
> fifty-five seventy-four honest.

**[1:45 — click the buy-and-hold row]**

> Click it and the whole page reruns. Six trades became forty. Ten positions
> stranded with no candle to exit on. Six more were censored, because the
> recording ended before their deadline — excluded and counted, not marked
> at the last print.

**[2:05 — order-size table, then change order size to 2000 and rerun]**

> Size is a strategy parameter. The same rules at twenty-five dollars an
> order, at a hundred, at five hundred, at two thousand — where expectancy
> is minus thirty-six percent of the order, because the median pool in this
> cohort holds twelve hundred and eighty-nine dollars. A backtest that
> doesn't state its size hasn't stated its result.

**[2:28 — caveats panel]**

> What it doesn't know, on the page, not in a footnote: historical reserves
> are rescaled from today's with constant-product arithmetic, and there's a
> switch to turn that off. Hourly candles aren't ticks. The stranded haircut
> is a dial. One cohort, one DEX, one day of launches. No MEV, no priority
> fees — real fills are worse than this line.

**[2:48 — back to the verdict]**

> And the verdict is mechanical. The confidence interval crosses zero, so it
> says edge not proven. HonestFill will not tell you a strategy works because
> a small sample went up. It tells you what your assumptions cost. Data
> provided by CoinGecko; every pool verified read-only on Solana. Thanks.

---

### Recording notes

- Start the server before recording; the snapshot is local, so nothing waits
  on the network and no API key can appear on screen.
- Do not show a terminal with environment variables in it. `python3 app.py`
  needs no key.
- If a number on screen differs from this script, the screen is right and the
  script is stale — re-read the number, never the other way round.
