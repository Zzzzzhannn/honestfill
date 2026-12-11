"""Recorded snapshots: the app must be judgeable without an API key, and
a backtest audit that changes its numbers every time you reload it is not
an audit. A snapshot pins the cohort, the candles, the reserves and the
moment they were observed, and says so in the UI."""
from __future__ import annotations

import gzip
import json
import os

DEFAULT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "recorded_snapshot.json.gz")


def load(path=None) -> dict:
    path = path or os.environ.get("HONESTFILL_SNAPSHOT") or DEFAULT
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def save(snapshot: dict, path=None) -> str:
    path = path or DEFAULT
    os.makedirs(os.path.dirname(path), exist_ok=True)
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "wt", encoding="utf-8") as f:
        json.dump(snapshot, f, separators=(",", ":"), ensure_ascii=False)
    return path
