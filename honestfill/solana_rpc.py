"""Read-only Solana verification.

CoinGecko tells us what traded; the chain tells us the pools are real
accounts and who owns them. Two JSON-RPC calls, no wallet, no signing, no
transactions, ever: ``getSlot`` and ``getMultipleAccounts`` (batched at
the RPC's 100-account limit). A pool that is dead as a *market* usually
still exists as an *account* -- that distinction is worth showing,
because "dead" in this tool means nobody trades it, not that it vanished.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_RPC = "https://api.mainnet-beta.solana.com"


def _rpc(url, method, params, timeout=30):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "content-type": "application/json", "user-agent": "HonestFill/1.0"})
    # The public endpoint drops connections under load; retry transport
    # failures a couple of times, but never a 429.
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 or attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    if "error" in payload:
        raise RuntimeError(f"Solana RPC {method}: {payload['error']}")
    return payload["result"]


def verify_pools(addresses, rpc_url=None) -> dict:
    url = rpc_url or os.environ.get("SOLANA_RPC_URL", DEFAULT_RPC)
    slot = _rpc(url, "getSlot", [{"commitment": "finalized"}])
    accounts = {}
    for i in range(0, len(addresses), 25):
        chunk = addresses[i:i + 25]
        result = _rpc(url, "getMultipleAccounts",
                      [chunk, {"commitment": "finalized", "encoding": "base64",
                       "dataSlice": {"offset": 0, "length": 0}}])
        for addr, info in zip(chunk, result.get("value") or []):
            accounts[addr] = None if info is None else {
                "owner": info.get("owner"),
                "lamports": info.get("lamports"),
                "executable": info.get("executable"),
            }
    owners = {}
    for info in accounts.values():
        if info:
            owners[info["owner"]] = owners.get(info["owner"], 0) + 1
    return {
        "rpc": url, "slot": slot,
        "checked": len(addresses),
        "accounts_found": sum(1 for v in accounts.values() if v),
        "accounts_missing": sum(1 for v in accounts.values() if not v),
        "owners": owners,
        "accounts": accounts,
    }
