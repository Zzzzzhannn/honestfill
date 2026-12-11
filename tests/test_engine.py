import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from honestfill.engine import (  # noqa: E402
    Config, amm_buy_spot_value, amm_sell_proceeds, bootstrap_ci,
    clean_candles, is_alive, quote_reserve_usd, run_all, run_pool,
    signal_indexes)

H = 3600


def candles(rows):
    """rows: (hour, o, h, l, c, v)"""
    return [[h * H, o, hi, lo, c, v] for h, o, hi, lo, c, v in rows]


def flat_then_breakout(after, volume=5000.0):
    rows = [(i, 1.0, 1.02, 0.98, 1.0, volume) for i in range(12)]
    rows.append((12, 1.0, 1.10, 1.0, 1.08, volume))   # breakout close
    return candles(rows + after)


def pool(rows, reserve=20000.0, vol24=5000.0, price=1.0, name="T / SOL", addr="A1"):
    p = {"name": name, "address": addr, "reserve_in_usd": reserve,
         "volume_24h_usd": vol24, "base_token_price_usd": price,
         "ohlcv_hour": rows}
    p["_candles"] = clean_candles(rows)
    return p


class AmmMath(unittest.TestCase):
    def test_buy_matches_constant_product(self):
        # x=1000 quote, y=1000 base (price 1). Buy 100, no fee:
        # y' = k/(x+100) = 1e6/1100, received = 1000-909.09 = 90.909
        self.assertAlmostEqual(amm_buy_spot_value(100, 1000, 0), 1000 - 1e6 / 1100, places=9)

    def test_sell_never_extracts_more_than_reserve(self):
        self.assertLess(amm_sell_proceeds(10**9, 500, 0), 500)
        self.assertAlmostEqual(amm_sell_proceeds(100, 1000, 0), 1000 * 100 / 1100)

    def test_fee_reduces_both_legs(self):
        self.assertLess(amm_buy_spot_value(100, 1000, 0.25), amm_buy_spot_value(100, 1000, 0))
        self.assertLess(amm_sell_proceeds(100, 1000, 0.25), amm_sell_proceeds(100, 1000, 0))

    def test_empty_pool_fills_nothing(self):
        self.assertEqual(amm_buy_spot_value(100, 0, 0.25), 0.0)
        self.assertEqual(amm_sell_proceeds(100, 0, 0.25), 0.0)

    def test_round_trip_loses_money_at_flat_price(self):
        got = amm_buy_spot_value(100, 600, 0.25)
        back = amm_sell_proceeds(got, 600, 0.25)
        self.assertLess(back, 100)
        self.assertGreater(back, 70)  # sane, not a black hole

    def test_quote_side_is_half_of_coingecko_reserve(self):
        p = {"reserve_in_usd": 4000.0, "base_token_price_usd": 2.0}
        self.assertEqual(quote_reserve_usd(p, 2.0, "current"), 2000.0)

    def test_constant_k_rescale(self):
        # Price was 4x today's -> quote reserve was sqrt(4)=2x, if k held.
        p = {"reserve_in_usd": 4000.0, "base_token_price_usd": 1.0}
        self.assertAlmostEqual(quote_reserve_usd(p, 4.0, "constant_k"), 4000.0)
        self.assertAlmostEqual(quote_reserve_usd(p, 0.25, "constant_k"), 1000.0)


class CandlesAndSignals(unittest.TestCase):
    def test_clean_sorts_dedupes_and_drops_junk(self):
        rows = [[7200, 1, 1, 1, 1, 5], [3600, 1, 1, 1, 1, 5],
                [7200, 2, 2, 2, 2, 5], [10800, 0, 1, 1, 1, 5],
                ["x", 1, 1, 1, 1, 1], [14400, float("nan"), 1, 1, 1, 1]]
        out = clean_candles(rows)
        self.assertEqual([c[0] for c in out], [3600, 7200])
        self.assertEqual(out[1][4], 2.0)

    def test_signal_needs_breakout_and_volume(self):
        cfg = Config()
        good = clean_candles(flat_then_breakout([]))
        self.assertEqual(signal_indexes(good, cfg), [12])
        thin = clean_candles(flat_then_breakout([], volume=10.0))
        self.assertEqual(signal_indexes(thin, cfg), [])

    def test_no_lookahead_signal_unchanged_by_future(self):
        cfg = Config()
        base = flat_then_breakout([(13, 1.08, 1.09, 1.07, 1.08, 5000)])
        wild = flat_then_breakout([(13, 9.0, 99.0, 0.01, 50.0, 5000),
                                   (14, 50.0, 60.0, 40.0, 55.0, 5000)])
        self.assertIn(12, signal_indexes(clean_candles(base), cfg))
        self.assertIn(12, signal_indexes(clean_candles(wild), cfg))
        # And a future moon candle cannot create a signal in the past:
        self.assertEqual([i for i in signal_indexes(clean_candles(wild), cfg) if i < 12], [])


class Timing(unittest.TestCase):
    def test_naive_fills_at_signal_close_honest_at_next_open(self):
        rows = flat_then_breakout([(13, 1.20, 1.21, 1.19, 1.20, 5000),
                                   (14, 1.20, 1.21, 1.19, 1.20, 5000),
                                   (61, 1.20, 1.21, 1.19, 1.20, 5000)])
        cfg = Config()
        naive = run_pool(pool(rows), cfg, timing=False, costs=False, haircut=False)
        honest = run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False)
        self.assertEqual(naive[0].entry_price, 1.08)
        self.assertEqual(honest[0].entry_price, 1.20)   # the gap is not yours
        self.assertGreater(naive[0].pnl_usd, honest[0].pnl_usd)

    def test_entry_candle_stop_is_checked_only_when_honest(self):
        # Entry candle crashes through the stop and recovers by the close.
        rows = flat_then_breakout([(13, 1.08, 1.10, 0.80, 1.09, 5000),
                                   (14, 1.09, 1.40, 1.09, 1.38, 5000),
                                   (62, 1.38, 1.39, 1.37, 1.38, 5000)])
        cfg = Config()
        honest = run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False)
        self.assertEqual(honest[0].reason, "stop_loss")
        self.assertLess(honest[0].pnl_usd, 0)

    def test_both_print_stop_first_when_honest_target_first_when_naive(self):
        rows = flat_then_breakout([(13, 1.08, 1.08, 1.08, 1.08, 5000),
                                   (14, 1.08, 1.60, 0.70, 1.10, 5000)])
        cfg = Config()
        honest = run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False)
        naive = run_pool(pool(rows), cfg, timing=False, costs=False, haircut=False)
        self.assertEqual(honest[0].reason, "stop_loss")
        self.assertEqual(naive[0].reason, "take_profit")

    def test_gap_through_stop_fills_at_open_not_at_stop(self):
        rows = flat_then_breakout([(13, 1.08, 1.09, 1.07, 1.08, 5000),
                                   (14, 0.60, 0.65, 0.55, 0.60, 5000)])
        cfg = Config(stop_loss_pct=12.0)
        honest = run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False)
        self.assertEqual(honest[0].exit_price, 0.60)
        self.assertLess(honest[0].pnl_usd, -12.0)  # worse than the stop promised

    def test_no_print_to_enter_on_means_no_trade(self):
        rows = flat_then_breakout([(40, 2.0, 2.1, 1.9, 2.0, 5000)])
        cfg = Config()
        self.assertEqual(run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False), [])


class DeadPools(unittest.TestCase):
    def _dead(self):
        # Breaks out, drifts, then simply stops printing.
        rows = flat_then_breakout([(13, 1.08, 1.12, 1.05, 1.10, 4000),
                                   (14, 1.10, 1.13, 1.06, 1.11, 900)])
        return pool(rows, reserve=900.0, vol24=0.0, price=1.11, name="DEAD / SOL", addr="D1")

    def test_dead_pool_is_not_alive_but_stays_in_universe(self):
        cfg = Config()
        self.assertFalse(is_alive(self._dead(), cfg))
        alive = pool(flat_then_breakout([(13, 1.08, 1.4, 1.08, 1.38, 9000),
                                         (300, 1.38, 1.39, 1.37, 1.38, 9000)]), addr="L1")
        out = run_all([alive, self._dead()], cfg)
        self.assertEqual(out["universe"]["pools"], 2)
        self.assertEqual(out["universe"]["alive_today"], 1)
        stages = {s["key"]: s for s in out["stages"]}
        self.assertEqual(stages["naive"]["universe_pools"], 1)
        self.assertEqual(stages["honest"]["universe_pools"], 2)
        self.assertGreater(stages["honest"]["trades"], stages["timing"]["trades"])

    def test_stranded_position_is_haircut_not_marked_at_last_print(self):
        cfg = Config(stranded_haircut_pct=85.0)
        no_hair = run_pool(self._dead(), cfg, timing=True, costs=True, haircut=False)
        hair = run_pool(self._dead(), cfg, timing=True, costs=True, haircut=True)
        self.assertTrue(hair[0].stranded)
        self.assertEqual(hair[0].reason, "stranded_no_print")
        self.assertGreater(hair[0].haircut_usd, 0)
        self.assertLess(hair[0].pnl_usd, no_hair[0].pnl_usd)

    def test_position_open_at_recording_end_is_censored_not_stranded(self):
        cfg = Config(hold_hours=168.0, take_profit_pct=0.0, stop_loss_pct=0.0)
        stats = {}
        trades = run_pool(self._dead(), cfg, timing=True, costs=True, haircut=True,
                          data_end=20 * H, stats=stats)
        self.assertEqual(trades, [])
        self.assertEqual(stats["censored"], 1)

    def test_zero_disables_stop_and_target(self):
        cfg = Config(take_profit_pct=0.0, stop_loss_pct=0.0, hold_hours=48.0).validate()
        rows = flat_then_breakout([(13, 1.08, 3.0, 0.2, 1.10, 5000),
                                   (61, 1.10, 1.11, 1.09, 1.10, 5000)])
        t = run_pool(pool(rows), cfg, timing=True, costs=False, haircut=False)
        self.assertEqual(t[0].reason, "time_exit")

    def test_costs_are_visible_and_negative(self):
        rows = flat_then_breakout([(13, 1.08, 1.40, 1.08, 1.38, 9000)])
        cfg = Config()
        free = run_pool(pool(rows, reserve=2000.0), cfg, timing=True, costs=False, haircut=False)
        paid = run_pool(pool(rows, reserve=2000.0), cfg, timing=True, costs=True, haircut=False)
        self.assertGreater(paid[0].entry_cost_usd, 0)
        self.assertGreater(paid[0].exit_cost_usd, 0)
        self.assertLess(paid[0].pnl_usd, free[0].pnl_usd)


class Stats(unittest.TestCase):
    def test_bootstrap_is_seeded_and_brackets_mean(self):
        vals = [5.0, -3.0, 12.0, -8.0, 2.0, 0.5, -1.0, 7.0] * 4
        a, b = bootstrap_ci(vals), bootstrap_ci(vals)
        self.assertEqual(a, b)
        self.assertLessEqual(a[0], sum(vals) / len(vals))
        self.assertGreaterEqual(a[1], sum(vals) / len(vals))

    def test_bootstrap_tiny_sample(self):
        self.assertEqual(bootstrap_ci([1.0]), (None, None))
        self.assertEqual(bootstrap_ci([]), (None, None))

    def test_verdict_never_promises_on_tiny_sample(self):
        rows = flat_then_breakout([(13, 1.08, 1.40, 1.08, 1.38, 9000)])
        out = run_all([pool(rows)], Config())
        self.assertIn("Not enough", out["verdict"]["headline"])

    def test_config_clamps_hostile_input(self):
        cfg = Config(lookback=10**9, order_usd=-5, stranded_haircut_pct=500,
                     reserve_model="whatever").validate()
        self.assertLessEqual(cfg.lookback, 200)
        self.assertGreaterEqual(cfg.order_usd, 1)
        self.assertEqual(cfg.stranded_haircut_pct, 100.0)
        self.assertEqual(cfg.reserve_model, "constant_k")

    def test_equity_curve_ends_at_total(self):
        rows = flat_then_breakout([(13, 1.08, 1.40, 1.08, 1.38, 9000)])
        out = run_all([pool(rows), pool(rows, addr="B2", name="U / SOL")], Config())
        s = out["stages"][-1]
        self.assertAlmostEqual(s["equity_curve"][-1][1], s["total_pnl_usd"], places=2)
        self.assertTrue(math.isfinite(s["expectancy_usd"]))


if __name__ == "__main__":
    unittest.main()
