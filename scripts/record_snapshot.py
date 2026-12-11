#!/usr/bin/env python3
"""Record a fresh launch cohort from CoinGecko + verify it on Solana.

    COINGECKO_API_KEY=... python3 scripts/record_snapshot.py \
        --dex pumpswap --min-age-hours 336 --pages 10

The key comes from the environment and is never printed or stored. The
snapshot contains public market data only.
"""
import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from honestfill import coingecko, snapshot, solana_rpc  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--network", default="solana")
    ap.add_argument("--dex", default="pumpswap")
    ap.add_argument("--min-age-hours", type=int, default=336)
    ap.add_argument("--max-age-hours", type=int, default=4320)
    ap.add_argument("--pages", type=int, default=10)
    ap.add_argument("--out", default=None)
    ap.add_argument("--skip-solana", action="store_true")
    args = ap.parse_args()

    client = coingecko.CoinGecko()
    started = dt.datetime.now(dt.timezone.utc)
    pools = coingecko.fetch_cohort(client, pages=args.pages, network=args.network,
                                   dex=args.dex, min_age_hours=args.min_age_hours,
                                   max_age_hours=args.max_age_hours)
    coingecko.attach_candles(client, pools, network=args.network)

    verification = None
    if not args.skip_solana and args.network == "solana":
        try:
            verification = solana_rpc.verify_pools([p["address"] for p in pools])
            for p in pools:
                p["onchain_account"] = verification["accounts"].get(p["address"])
            verification = {k: v for k, v in verification.items() if k != "accounts"}
        except Exception as e:
            verification = {"error": f"{type(e).__name__}: {e}"[:300]}

    created = sorted(p["pool_created_at"] for p in pools if p.get("pool_created_at"))
    snap = {
        "schema": 1,
        "recorded_at_utc": started.isoformat(timespec="seconds"),
        "finished_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": "CoinGecko onchain API (keyed, Analyst plan) + Solana JSON-RPC read-only",
        "attribution": "Data provided by CoinGecko",
        "cohort": {
            "network": args.network, "dex": args.dex,
            "min_age_hours": args.min_age_hours, "max_age_hours": args.max_age_hours,
            "pages_requested": args.pages, "sort": "pool_created_at_desc",
            "rule": ("Consecutive pools by creation time, at least "
                     f"{args.min_age_hours} hours old when recorded. No reserve, "
                     "volume or quality filter."),
            "created_from": created[0] if created else None,
            "created_to": created[-1] if created else None,
            "pools": len(pools),
        },
        "coingecko_calls": client.calls,
        "solana_verification": verification,
        "pools": pools,
    }
    path = snapshot.save(snap, args.out)
    candles = sum(len(p.get("ohlcv_hour") or []) for p in pools)
    print(f"wrote {path}")
    print(f"pools={len(pools)} candles={candles} calls={client.calls} "
          f"window={snap['cohort']['created_from']}..{snap['cohort']['created_to']}")
    print(f"solana={verification}")


if __name__ == "__main__":
    main()
