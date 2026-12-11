"""HonestFill backtest engine.

The product is not the strategy. The product is the *gap* between the
backtest most people publish and the same strategy run without the
flattering assumptions, decomposed one bias at a time:

    stage 0  naive          pools still alive today, fill at the signal
                            candle's close, no fees, no price impact,
                            stop/target only checked from the next candle,
                            target assumed first when both print
    stage 1  + timing       signal from a *closed* candle, entry at the
                            next candle's open, entry candle checked for
                            stop/target, stop first when both print,
                            gaps through the stop fill at the open
    stage 2  + universe     the full launch cohort, including pools that
                            are dead today (survivorship removed)
    stage 3  + execution    pool fee + constant-product price impact on
                            both legs, sized against the pool's real
                            CoinGecko reserve (see reserve model below)
    stage 4  + stranded     positions with no candle to exit on are
                            written down by an explicit, adjustable
                            haircut instead of being marked at the last
                            printed price as if that price were money

Every stage runs the identical signal rules on the identical candles, so
the difference between consecutive stages is attributable to exactly one
assumption. Deltas are reported per trade (expectancy), because the
stages deliberately contain different numbers of trades.

Reserve model
-------------
CoinGecko's onchain ``reserve_in_usd`` for a pool is the *current* value
of both sides combined. For a balanced constant-product pool the quote
side is half of that. Using today's reserve for a trade two weeks ago
would be wrong in a known direction for a collapsed pool, so by default
we rescale it with constant-product arithmetic: with ``x*y=k`` and price
``P=x/y``, the quote reserve is ``x = sqrt(k*P)``. If liquidity was never
added or removed, ``x_then = x_now * sqrt(P_then / P_now)``. LP changes
and accrued fees break the constant-k assumption, so this is an estimate
with a stated assumption, not a measurement -- and the UI can switch to
the raw current reserve to see how much the answer depends on it.
"""
from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass, field, asdict

HOUR = 3600


@dataclass
class Config:
    lookback: int = 12            # candles in the breakout window
    take_profit_pct: float = 25.0
    stop_loss_pct: float = 12.0
    hold_hours: float = 48.0
    order_usd: float = 100.0      # fixed notional per trade
    fee_pct: float = 0.25         # pool fee per leg (CoinGecko does not
                                  # publish the tier for these pools;
                                  # 0.25% is PumpSwap's standard total)
    min_signal_volume_usd: float = 1000.0
    cooldown_hours: float = 24.0
    stranded_haircut_pct: float = 85.0
    max_entry_delay_hours: float = 3.0
    time_exit_grace_hours: float = 6.0
    alive_reserve_usd: float = 5000.0
    alive_volume_24h_usd: float = 100.0
    reserve_model: str = "constant_k"   # or "current"

    def validate(self) -> "Config":
        self.lookback = max(2, min(200, int(self.lookback)))
        # 0 disables the leg (a genuine buy-and-hold), it does not mean 0%.
        tp, sl = float(self.take_profit_pct), float(self.stop_loss_pct)
        self.take_profit_pct = 0.0 if tp <= 0 else max(1.0, min(10000.0, tp))
        self.stop_loss_pct = 0.0 if sl <= 0 else max(1.0, min(99.0, sl))
        self.hold_hours = max(1.0, min(24 * 60, float(self.hold_hours)))
        self.order_usd = max(1.0, min(1_000_000.0, float(self.order_usd)))
        self.fee_pct = max(0.0, min(10.0, float(self.fee_pct)))
        self.min_signal_volume_usd = max(0.0, float(self.min_signal_volume_usd))
        self.cooldown_hours = max(0.0, min(24 * 30, float(self.cooldown_hours)))
        self.stranded_haircut_pct = max(0.0, min(100.0, float(self.stranded_haircut_pct)))
        if self.reserve_model not in ("constant_k", "current"):
            self.reserve_model = "constant_k"
        return self


# ---------------------------------------------------------------- AMM math

def quote_reserve_usd(pool: dict, price_usd: float, model: str = "constant_k") -> float:
    """Estimated USD value of the quote side when the base token traded at
    ``price_usd``. ``reserve_in_usd`` is both sides; a balanced CPMM pool
    holds half its value on each side."""
    total = pool.get("reserve_in_usd") or 0.0
    if total <= 0:
        return 0.0
    quote_now = total / 2.0
    if model == "current":
        return quote_now
    price_now = pool.get("base_token_price_usd") or 0.0
    if price_now <= 0 or price_usd <= 0:
        return quote_now
    return quote_now * math.sqrt(price_usd / price_now)


def amm_buy_spot_value(order_usd: float, quote_reserve: float, fee_pct: float) -> float:
    """Spot value (USD, at the pre-trade price) of the tokens a buy of
    ``order_usd`` actually receives from a constant-product pool.

    Input after fee dx' moves the quote reserve x -> x+dx'; the tokens
    received were worth x*dx'/(x+dx') at the old price. A pool with no
    reserve fills nothing."""
    if quote_reserve <= 0 or order_usd <= 0:
        return 0.0
    dx = order_usd * (1.0 - fee_pct / 100.0)
    return quote_reserve * dx / (quote_reserve + dx)


def amm_sell_proceeds(spot_value_usd: float, quote_reserve: float, fee_pct: float) -> float:
    """USD a sale actually receives for tokens worth ``spot_value_usd`` at
    the pre-trade price. Mirror of the buy: you can never extract more
    than the quote reserve, however high the last printed price was."""
    if quote_reserve <= 0 or spot_value_usd <= 0:
        return 0.0
    v = spot_value_usd * (1.0 - fee_pct / 100.0)
    return quote_reserve * v / (quote_reserve + v)


# ------------------------------------------------------------------ signals

def clean_candles(raw) -> list:
    """CoinGecko OHLCV rows [ts,o,h,l,c,v] -> sorted, de-duplicated,
    positive-priced list of tuples."""
    seen = {}
    for row in raw or []:
        try:
            ts, o, h, l, c, v = int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])
        except (TypeError, ValueError, IndexError):
            continue
        if min(o, h, l, c) <= 0 or not all(map(math.isfinite, (o, h, l, c, v))):
            continue
        seen[ts] = (ts, o, max(h, o, c), min(l, o, c), c, max(v, 0.0))
    return [seen[t] for t in sorted(seen)]


def is_alive(pool: dict, cfg: Config) -> bool:
    """The screen a trader browsing today would implicitly apply: the pool
    still has reserve and still trades. This is the naive universe."""
    return ((pool.get("reserve_in_usd") or 0) >= cfg.alive_reserve_usd
            and (pool.get("volume_24h_usd") or 0) >= cfg.alive_volume_24h_usd)


def signal_indexes(candles: list, cfg: Config) -> list:
    """Breakout: a closed candle whose close exceeds the highest high of
    the previous ``lookback`` printed candles, on real volume. Uses only
    candles up to and including the signal candle -- no lookahead."""
    out = []
    for i in range(cfg.lookback, len(candles)):
        ts, o, h, l, c, v = candles[i]
        if v < cfg.min_signal_volume_usd:
            continue
        prior_high = max(x[2] for x in candles[i - cfg.lookback:i])
        if c > prior_high:
            out.append(i)
    return out


# ------------------------------------------------------------------- trades

@dataclass
class Trade:
    pool: str
    address: str
    alive_today: bool
    signal_ts: int
    entry_ts: int
    exit_ts: int
    entry_price: float
    exit_price: float
    reason: str
    stranded: bool
    gross_return_pct: float
    pnl_usd: float
    entry_cost_usd: float = 0.0
    exit_cost_usd: float = 0.0
    haircut_usd: float = 0.0


def _exit_scan(candles, start_idx, entry_ts, entry_price, cfg, *,
               check_first_candle, stop_first, gap_through_stop):
    """Walk candles from ``start_idx`` looking for stop / target / time
    exit. Returns (exit_ts, exit_price, reason, stranded, exit_idx)."""
    tp = entry_price * (1 + cfg.take_profit_pct / 100.0) if cfg.take_profit_pct else math.inf
    sl = entry_price * (1 - cfg.stop_loss_pct / 100.0) if cfg.stop_loss_pct else 0.0
    deadline = entry_ts + cfg.hold_hours * HOUR
    first = start_idx if check_first_candle else start_idx + 1
    last_in_window = None
    j = first
    while j < len(candles) and candles[j][0] < deadline:
        ts, o, h, l, c, v = candles[j]
        last_in_window = j
        hit_sl, hit_tp = l <= sl, h >= tp
        if hit_sl and (stop_first or not hit_tp):
            price = min(sl, o) if gap_through_stop else sl
            return ts, price, "stop_loss", False, j
        if hit_tp:
            return ts, tp, "take_profit", False, j
        j += 1
    # Time exit needs an actual print near the deadline.
    k = first
    while k < len(candles) and candles[k][0] < deadline:
        k += 1
    if k < len(candles) and candles[k][0] <= deadline + cfg.time_exit_grace_hours * HOUR:
        return candles[k][0], candles[k][1], "time_exit", False, k
    # No candle to exit on: the position is stranded at the last print.
    idx = last_in_window if last_in_window is not None else start_idx
    return candles[idx][0], candles[idx][4], "stranded_no_print", True, idx


def run_pool(pool: dict, cfg: Config, *, timing: bool, costs: bool, haircut: bool,
             data_end=None, stats=None) -> list:
    candles = pool["_candles"]
    trades = []
    busy_until = -1
    for i in signal_indexes(candles, cfg):
        sig = candles[i]
        if sig[0] <= busy_until:
            continue
        if timing:
            if i + 1 >= len(candles):
                continue
            entry = candles[i + 1]
            if entry[0] - sig[0] > cfg.max_entry_delay_hours * HOUR:
                continue  # no print to enter on; a real order does not fill
            entry_idx, entry_ts, entry_price = i + 1, entry[0], entry[1]
            exit_ts, exit_price, reason, stranded, _ = _exit_scan(
                candles, entry_idx, entry_ts, entry_price, cfg,
                check_first_candle=True, stop_first=True, gap_through_stop=True)
        else:
            entry_idx, entry_ts, entry_price = i, sig[0], sig[4]
            exit_ts, exit_price, reason, stranded, _ = _exit_scan(
                candles, entry_idx, entry_ts, entry_price, cfg,
                check_first_candle=False, stop_first=False, gap_through_stop=False)

        if stranded and data_end and entry_ts + cfg.hold_hours * HOUR > data_end:
            # Right-censoring, not death: the recording ended before this
            # position's deadline, so its outcome is unknown. Counting it
            # as stranded would manufacture losses; counting it at the last
            # print would manufacture returns. It is excluded and counted.
            if stats is not None:
                stats["censored"] = stats.get("censored", 0) + 1
            busy_until = 10**12
            continue
        gross = exit_price / entry_price - 1.0
        entry_cost = exit_cost = haircut_usd = 0.0
        if costs:
            got = amm_buy_spot_value(cfg.order_usd,
                                     quote_reserve_usd(pool, entry_price, cfg.reserve_model),
                                     cfg.fee_pct)
            entry_cost = cfg.order_usd - got
            spot_at_exit = got * (1.0 + gross)
            if stranded and haircut:
                haircut_usd = spot_at_exit * cfg.stranded_haircut_pct / 100.0
                spot_at_exit -= haircut_usd
            proceeds = amm_sell_proceeds(spot_at_exit,
                                         quote_reserve_usd(pool, exit_price, cfg.reserve_model),
                                         cfg.fee_pct)
            exit_cost = spot_at_exit - proceeds
            pnl = proceeds - cfg.order_usd
        else:
            spot_at_exit = cfg.order_usd * (1.0 + gross)
            if stranded and haircut:
                haircut_usd = spot_at_exit * cfg.stranded_haircut_pct / 100.0
                spot_at_exit -= haircut_usd
            pnl = spot_at_exit - cfg.order_usd

        trades.append(Trade(
            pool=pool.get("name") or "?", address=pool.get("address") or "",
            alive_today=is_alive(pool, cfg), signal_ts=sig[0],
            entry_ts=entry_ts, exit_ts=exit_ts, entry_price=entry_price,
            exit_price=exit_price, reason=reason, stranded=stranded,
            gross_return_pct=gross * 100.0, pnl_usd=pnl,
            entry_cost_usd=entry_cost, exit_cost_usd=exit_cost,
            haircut_usd=haircut_usd))
        # A stranded position is still a position: the capital is stuck in
        # that pool, so the pool produces no further trades.
        busy_until = (10**12 if stranded
                      else exit_ts + cfg.cooldown_hours * HOUR)
    return trades


# -------------------------------------------------------------------- stats

def bootstrap_ci(values, iterations=2000, seed=20261211, level=0.95):
    """Percentile bootstrap CI for the mean. Seeded, so a judge re-running
    the same snapshot gets the same interval."""
    if len(values) < 2:
        return (None, None)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(statistics.fmean(rng.choices(values, k=n)) for _ in range(iterations))
    lo = means[int((1 - level) / 2 * iterations)]
    hi = means[min(iterations - 1, int((1 + level) / 2 * iterations))]
    return (lo, hi)


def summarise(trades: list, cfg: Config) -> dict:
    pnls = [t.pnl_usd for t in trades]
    ordered = sorted(trades, key=lambda t: (t.exit_ts, t.address))
    curve, run = [], 0.0
    for t in ordered:
        run += t.pnl_usd
        curve.append([t.exit_ts, round(run, 2)])
    lo, hi = bootstrap_ci(pnls)
    reasons = {}
    for t in trades:
        reasons[t.reason] = reasons.get(t.reason, 0) + 1
    return {
        "trades": len(trades),
        "pools_traded": len({t.address for t in trades}),
        "total_pnl_usd": round(sum(pnls), 2),
        "expectancy_usd": round(statistics.fmean(pnls), 4) if pnls else None,
        "expectancy_pct_of_order": round(statistics.fmean(pnls) / cfg.order_usd * 100, 3) if pnls else None,
        "median_pnl_usd": round(statistics.median(pnls), 2) if pnls else None,
        "win_rate_pct": round(100 * sum(1 for p in pnls if p > 0) / len(pnls), 1) if pnls else None,
        "best_usd": round(max(pnls), 2) if pnls else None,
        "worst_usd": round(min(pnls), 2) if pnls else None,
        "ci95_expectancy_usd": [None if lo is None else round(lo, 4),
                                None if hi is None else round(hi, 4)],
        "reasons": reasons,
        "stranded": sum(1 for t in trades if t.stranded),
        "entry_costs_usd": round(sum(t.entry_cost_usd for t in trades), 2),
        "exit_costs_usd": round(sum(t.exit_cost_usd for t in trades), 2),
        "haircuts_usd": round(sum(t.haircut_usd for t in trades), 2),
        "equity_curve": curve,
    }


STAGES = [
    ("naive", "Naive — as usually published",
     "Only pools still alive today, fill at the signal close, no fee, no "
     "price impact, entry candle never checked, target first."),
    ("timing", "+ honest timing",
     "Signal from a closed candle, entry at the next open, entry candle "
     "checked, stop first, gaps through the stop fill at the open."),
    ("universe", "+ full cohort (survivorship removed)",
     "Every pool in the launch cohort, including the ones that are dead "
     "today. Nothing else changes."),
    ("execution", "+ fees & AMM price impact",
     "Pool fee plus constant-product impact on both legs, sized against "
     "each pool's real CoinGecko reserve."),
    ("honest", "+ stranded positions written down",
     "No candle to exit on means the last printed price is not money: an "
     "explicit haircut, adjustable in the UI."),
]


def run_all(pools: list, cfg: Config) -> dict:
    cfg = cfg.validate()
    for p in pools:
        if "_candles" not in p:
            p["_candles"] = clean_candles(p.get("ohlcv_hour"))
    alive = [p for p in pools if is_alive(p, cfg)]
    data_end = max((p["_candles"][-1][0] for p in pools if p["_candles"]), default=None)
    plan = {
        "naive":     (alive, dict(timing=False, costs=False, haircut=False)),
        "timing":    (alive, dict(timing=True,  costs=False, haircut=False)),
        "universe":  (pools, dict(timing=True,  costs=False, haircut=False)),
        "execution": (pools, dict(timing=True,  costs=True,  haircut=False)),
        "honest":    (pools, dict(timing=True,  costs=True,  haircut=True)),
    }
    stages, ledgers = [], {}
    prev = None
    for key, label, blurb in STAGES:
        universe, flags = plan[key]
        stats = {"censored": 0}
        trades = [t for p in universe
                  for t in run_pool(p, cfg, data_end=data_end, stats=stats, **flags)]
        ledgers[key] = trades
        s = summarise(trades, cfg)
        s["censored"] = stats["censored"]
        s.update(key=key, label=label, blurb=blurb, universe_pools=len(universe))
        if prev is not None and s["expectancy_usd"] is not None and prev["expectancy_usd"] is not None:
            s["delta_expectancy_usd"] = round(s["expectancy_usd"] - prev["expectancy_usd"], 4)
            s["delta_total_usd"] = round(s["total_pnl_usd"] - prev["total_pnl_usd"], 2)
        else:
            s["delta_expectancy_usd"] = s["delta_total_usd"] = None
        stages.append(s)
        prev = s

    honest, naive = stages[-1], stages[0]
    lo, hi = honest["ci95_expectancy_usd"]
    if honest["trades"] < 10:
        verdict = ("Not enough trades to judge",
                   f"Only {honest['trades']} honest trades. Any edge claim on this sample would be noise.")
    elif lo is not None and lo > 0:
        verdict = ("Edge survives honest accounting — on this cohort",
                   "The 95% bootstrap interval for expectancy is entirely above zero. "
                   "That is evidence about this cohort and these settings, not a promise.")
    elif hi is not None and hi < 0:
        verdict = ("No edge: expectancy is negative after honest accounting",
                   "The 95% bootstrap interval is entirely below zero.")
    else:
        verdict = ("Edge not proven",
                   "The 95% bootstrap interval for expectancy crosses zero. "
                   "This sample cannot distinguish the strategy from coin flips with fees.")
    return {
        "config": asdict(cfg),
        "universe": {
            "pools": len(pools), "alive_today": len(alive),
            "dead_today": len(pools) - len(alive),
            "alive_pct": round(100 * len(alive) / len(pools), 1) if pools else None,
            "candles": sum(len(p["_candles"]) for p in pools),
            "data_end_ts": data_end,
        },
        "stages": stages,
        "gap": {
            "expectancy_usd": (round(naive["expectancy_usd"] - honest["expectancy_usd"], 4)
                               if naive["expectancy_usd"] is not None and honest["expectancy_usd"] is not None else None),
        },
        "verdict": {"headline": verdict[0], "detail": verdict[1]},
        "_ledgers": ledgers,
    }


PRESETS = {
    "scalp_48h": ("Scalp — 48h, +25% / −12%", dict(
        hold_hours=48.0, take_profit_pct=25.0, stop_loss_pct=12.0)),
    "swing_7d": ("Swing — 7 days, +100% / −30%", dict(
        hold_hours=168.0, take_profit_pct=100.0, stop_loss_pct=30.0)),
    "hold_7d": ("Buy and hold — 7 days, no stop, no target", dict(
        hold_hours=168.0, take_profit_pct=0.0, stop_loss_pct=0.0)),
}


def preset_config(name: str, base: Config = None) -> Config:
    cfg = Config(**(base.__dict__ if base else {}))
    for k, v in PRESETS[name][1].items():
        setattr(cfg, k, v)
    return cfg.validate()
