import gzip
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from honestfill import snapshot  # noqa: E402
from honestfill.coingecko import CoinGecko, parse_pool  # noqa: E402
from honestfill.engine import Config, run_all  # noqa: E402
from honestfill.server import config_from, money, signed  # noqa: E402

# Shape copied from a real megafilter response (values trimmed).
ROW = {
    "id": "solana_ABC", "type": "pool",
    "attributes": {
        "name": "WIF / SOL", "address": "ABC",
        "pool_created_at": "2026-11-26T09:19:27Z",
        "reserve_in_usd": "34864.1", "base_token_price_usd": "0.0000123",
        "fdv_usd": "123000", "volume_usd": {"h24": "59304.5"},
        "transactions": {"h24": {"buys": 41, "sells": 38}}},
    "relationships": {
        "dex": {"data": {"id": "pumpswap"}},
        "base_token": {"data": {"id": "solana_TOK"}},
        "quote_token": {"data": {"id": "solana_SOL"}}}}
INCLUDED = {
    "solana_TOK": {"attributes": {"address": "TOK", "symbol": "WIF", "name": "wif",
                                  "coingecko_coin_id": None}},
    "solana_SOL": {"attributes": {"address": "So111", "symbol": "SOL",
                                  "name": "Wrapped SOL",
                                  "coingecko_coin_id": "wrapped-solana"}}}


class Parser(unittest.TestCase):
    def test_pool_row(self):
        p = parse_pool(ROW, INCLUDED)
        self.assertEqual(p["dex"], "pumpswap")
        self.assertAlmostEqual(p["reserve_in_usd"], 34864.1)
        self.assertAlmostEqual(p["volume_24h_usd"], 59304.5)
        self.assertEqual(p["base_token"]["symbol"], "WIF")
        self.assertEqual(p["quote_token"]["coingecko_coin_id"], "wrapped-solana")
        self.assertEqual(p["tx_24h"], {"buys": 41, "sells": 38})

    def test_missing_reserve_is_none_not_zero_or_crash(self):
        row = json.loads(json.dumps(ROW))
        row["attributes"]["reserve_in_usd"] = None
        row["attributes"]["volume_usd"] = {}
        p = parse_pool(row, {})
        self.assertIsNone(p["reserve_in_usd"])
        self.assertEqual(p["volume_24h_usd"], 0.0)
        self.assertIsNone(p["base_token"]["address"])

    def test_key_comes_from_environment_and_never_a_url(self):
        c = CoinGecko(api_key="test-key-not-real", plan="analyst")
        self.assertIn("pro-api.coingecko.com", c.base)
        self.assertIn("x-cg-pro-api-key", c._headers)
        self.assertNotIn("test-key-not-real", c.base)
        d = CoinGecko(api_key="x", plan="demo")
        self.assertIn("x-cg-demo-api-key", d._headers)

    def test_no_key_explains_itself(self):
        old = os.environ.pop("COINGECKO_API_KEY", None)
        try:
            with self.assertRaises(RuntimeError) as ctx:
                CoinGecko()
            self.assertIn("recorded", str(ctx.exception))
        finally:
            if old is not None:
                os.environ["COINGECKO_API_KEY"] = old


class SnapshotAndUI(unittest.TestCase):
    def test_snapshot_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json.gz")
            snapshot.save({"pools": [{"name": "A / SOL"}], "n": 1}, path)
            self.assertEqual(snapshot.load(path)["n"], 1)
            with gzip.open(path, "rt") as f:
                self.assertNotIn("api_key", f.read().lower())

    def test_query_config_is_clamped_and_typed(self):
        cfg = config_from({"lookback": ["24"], "order_usd": ["500"],
                           "reserve_model": ["current"], "fee_pct": ["nonsense"]})
        self.assertEqual(cfg.lookback, 24)
        self.assertEqual(cfg.order_usd, 500.0)
        self.assertEqual(cfg.reserve_model, "current")
        self.assertEqual(cfg.fee_pct, Config().fee_pct)

    def test_money_formatting(self):
        self.assertEqual(money(1234.5), "$1,234.50")
        self.assertEqual(signed(-3), "−$3.00")
        self.assertEqual(signed(None), "—")

    def test_recorded_snapshot_if_present_is_coherent(self):
        if not os.path.exists(snapshot.DEFAULT):
            self.skipTest("no recorded snapshot in this checkout")
        snap = snapshot.load()
        self.assertEqual(snap["attribution"], "Data provided by CoinGecko")
        self.assertGreater(len(snap["pools"]), 50)
        self.assertTrue(all(p["address"] for p in snap["pools"]))
        out = run_all([dict(p) for p in snap["pools"]], Config())
        stages = {s["key"]: s for s in out["stages"]}
        # The honest universe is the whole cohort; the naive one is a subset.
        self.assertEqual(stages["honest"]["universe_pools"], len(snap["pools"]))
        self.assertLessEqual(stages["naive"]["universe_pools"], len(snap["pools"]))
        # Costs can only hurt the same trades.
        self.assertLessEqual(stages["execution"]["total_pnl_usd"],
                             stages["universe"]["total_pnl_usd"] + 0.01)
        self.assertLessEqual(stages["honest"]["total_pnl_usd"],
                             stages["execution"]["total_pnl_usd"] + 0.01)


if __name__ == "__main__":
    unittest.main()
