#!/usr/bin/env python3
"""HonestFill — run the web UI (default) or print the audit in a terminal.

    python3 app.py                 # http://127.0.0.1:8765
    python3 app.py --cli           # the five stages as a table
    python3 app.py --cli --order-usd 500 --lookback 24
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from honestfill import server, snapshot  # noqa: E402
from honestfill.engine import Config, preset_config, run_all  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    for name in ("lookback", "take_profit_pct", "stop_loss_pct", "hold_hours",
                 "order_usd", "fee_pct", "min_signal_volume_usd", "stranded_haircut_pct"):
        ap.add_argument("--" + name.replace("_", "-"), type=float, default=None)
    ap.add_argument("--reserve-model", choices=("constant_k", "current"), default=None)
    args = ap.parse_args()
    if not args.cli:
        return server.main(port=args.port, host=args.host)

    cfg = preset_config('swing_7d')
    for name, value in vars(args).items():
        if value is not None and hasattr(cfg, name):
            setattr(cfg, name, int(value) if name == "lookback" else value)
    snap = snapshot.load()
    out = run_all(snap["pools"], cfg.validate())
    u = out["universe"]
    print(f"Cohort: {u['pools']} {snap['cohort']['dex']} pools on {snap['cohort']['network']}, "
          f"created {snap['cohort']['created_from']} .. {snap['cohort']['created_to']}")
    print(f"Recorded {snap['recorded_at_utc']} · Data provided by CoinGecko")
    print(f"Alive today: {u['alive_today']}/{u['pools']} ({u['alive_pct']}%) · "
          f"{u['candles']:,} hourly candles · order ${cfg.order_usd:g}\n")
    print(f"{'accounting':44} {'pools':>6} {'trades':>7} {'expectancy':>12} {'delta':>10} {'total':>11} {'win%':>6}")
    for s in out["stages"]:
        d = "—" if s["delta_expectancy_usd"] is None else f"{s['delta_expectancy_usd']:+.2f}"
        e = "—" if s["expectancy_usd"] is None else f"{s['expectancy_usd']:+.2f}"
        print(f"{s['label'][:44]:44} {s['universe_pools']:>6} {s['trades']:>7} {e:>12} {d:>10} "
              f"{s['total_pnl_usd']:>+11.2f} {s['win_rate_pct'] or 0:>6}")
    h = out["stages"][-1]
    print(f"\nFlattery gap: ${out['gap']['expectancy_usd']} per trade")
    print(f"Honest 95% CI: {h['ci95_expectancy_usd']} · stranded {h['stranded']} · "
          f"fees+impact ${h['entry_costs_usd'] + h['exit_costs_usd']:,.2f}")
    print(f"Verdict: {out['verdict']['headline']}. {out['verdict']['detail']}")


if __name__ == "__main__":
    main()
