"""CoinGecko onchain data: the cohort and its candles.

Two endpoints do all the work, and the choice of the first one is the
whole methodological point:

* ``GET /onchain/pools/megafilter`` with ``pool_created_hour_min`` and
  ``sort=pool_created_at_desc`` returns pools *by when they were created*,
  not by whether they are worth looking at today. Trending / top-volume
  lists cannot be used to build an honest universe: by construction they
  only contain survivors. Megafilter is an Analyst-plan endpoint.
* ``GET /onchain/networks/solana/pools/{address}/ohlcv/hour`` returns the
  pool's own hourly candles, including for pools that no longer trade.
  A dead pool's history is still there; most backtests simply never ask.

The API key is read from the environment only, sent as a header, and never
written to disk, logs or URLs. A 429 is a hard stop: we raise instead of
retrying around a rate limit.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

PRO_BASE = "https://pro-api.coingecko.com/api/v3"
DEMO_BASE = "https://api.coingecko.com/api/v3"


class RateLimited(RuntimeError):
    pass


class CoinGecko:
    def __init__(self, api_key=None, plan=None, pause=0.6, timeout=40):
        self.key = api_key if api_key is not None else os.environ.get("COINGECKO_API_KEY", "")
        self.plan = (plan or os.environ.get("COINGECKO_API_PLAN", "analyst")).lower()
        self.pause = pause
        self.timeout = timeout
        self.calls = 0
        if not self.key:
            raise RuntimeError(
                "COINGECKO_API_KEY is not set. HonestFill ships a recorded "
                "snapshot so the app runs without a key; a key is only "
                "needed to record a fresh cohort (see README).")

    @property
    def base(self):
        return DEMO_BASE if self.plan == "demo" else PRO_BASE

    @property
    def _headers(self):
        name = "x-cg-demo-api-key" if self.plan == "demo" else "x-cg-pro-api-key"
        return {name: self.key, "accept": "application/json",
                "user-agent": "HonestFill/1.0 (open-source backtest audit)"}

    def get(self, path, params=None):
        url = self.base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers=self._headers)
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()[:200].decode("utf-8", "replace")
            if e.code == 429:
                raise RateLimited(f"CoinGecko returned 429 for {path}; stopping, not retrying. {body}")
            raise RuntimeError(f"CoinGecko HTTP {e.code} for {path}: {body}")
        finally:
            if self.pause:
                time.sleep(self.pause)
        return payload

    # ------------------------------------------------------------- cohort
    def cohort_page(self, page, *, network="solana", dex="pumpswap",
                    min_age_hours=336, max_age_hours=4320):
        return self.get("/onchain/pools/megafilter", dict(
            page=page, networks=network, dexes=dex,
            pool_created_hour_min=min_age_hours,
            pool_created_hour_max=max_age_hours,
            sort="pool_created_at_desc",
            include="base_token,quote_token,dex"))

    def pool_ohlcv_hour(self, address, network="solana", limit=1000):
        return self.get(f"/onchain/networks/{network}/pools/{address}/ohlcv/hour",
                        dict(aggregate=1, limit=limit, currency="usd"))


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_pool(row: dict, included: dict) -> dict:
    a = row.get("attributes") or {}
    rel = row.get("relationships") or {}

    def token(kind):
        ref = ((rel.get(kind) or {}).get("data") or {}).get("id")
        attrs = (included.get(ref) or {}).get("attributes") or {}
        return {"address": attrs.get("address"), "symbol": attrs.get("symbol"),
                "name": attrs.get("name"), "coingecko_coin_id": attrs.get("coingecko_coin_id")}

    tx = ((a.get("transactions") or {}).get("h24") or {})
    return {
        "name": a.get("name"),
        "address": a.get("address"),
        "dex": ((rel.get("dex") or {}).get("data") or {}).get("id"),
        "pool_created_at": a.get("pool_created_at"),
        "reserve_in_usd": _float(a.get("reserve_in_usd")),
        "base_token_price_usd": _float(a.get("base_token_price_usd")),
        "fdv_usd": _float(a.get("fdv_usd")),
        "volume_24h_usd": _float((a.get("volume_usd") or {}).get("h24")) or 0.0,
        "tx_24h": {"buys": tx.get("buys"), "sells": tx.get("sells")},
        "base_token": token("base_token"),
        "quote_token": token("quote_token"),
    }


def fetch_cohort(client: CoinGecko, *, pages=10, network="solana", dex="pumpswap",
                 min_age_hours=336, max_age_hours=4320, progress=print) -> list:
    """Consecutive pools by creation time, newest first within the age
    window. No reserve, volume or quality filter is applied -- applying
    one here would reintroduce exactly the bias this tool measures."""
    pools, seen = [], set()
    for page in range(1, pages + 1):
        payload = client.cohort_page(page, network=network, dex=dex,
                                     min_age_hours=min_age_hours,
                                     max_age_hours=max_age_hours)
        included = {x["id"]: x for x in payload.get("included") or []}
        rows = payload.get("data") or []
        if not rows:
            break
        for row in rows:
            p = parse_pool(row, included)
            if p["address"] and p["address"] not in seen:
                seen.add(p["address"])
                pools.append(p)
        if progress:
            progress(f"megafilter page {page}: {len(pools)} pools so far")
    return pools


def attach_candles(client: CoinGecko, pools: list, *, network="solana", progress=print) -> list:
    for n, p in enumerate(pools, 1):
        try:
            payload = client.pool_ohlcv_hour(p["address"], network=network)
            p["ohlcv_hour"] = (payload.get("data") or {}).get("attributes", {}).get("ohlcv_list") or []
        except RateLimited:
            raise
        except Exception as e:                      # recorded, not hidden
            p["ohlcv_hour"] = []
            p["ohlcv_error"] = f"{type(e).__name__}: {e}"[:200]
        if progress and (n % 25 == 0 or n == len(pools)):
            progress(f"ohlcv {n}/{len(pools)}")
    return pools
