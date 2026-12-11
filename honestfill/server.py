"""Local web UI. Standard library only, charts are hand-drawn SVG, no CDN,
no tracking, no wallet. Everything on the page is recomputed from the
snapshot on each request, so changing a setting really changes the answer.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import statistics
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import snapshot as snapshot_mod
from .engine import PRESETS, Config, is_alive, preset_config, run_all, run_pool

SNAP = None
POOLS = None


def load():
    global SNAP, POOLS
    if SNAP is None:
        SNAP = snapshot_mod.load()
        POOLS = SNAP["pools"]
    return SNAP, POOLS


FIELDS = [
    ("lookback", "Breakout lookback (candles)", "int"),
    ("take_profit_pct", "Take profit %", "float"),
    ("stop_loss_pct", "Stop loss %", "float"),
    ("hold_hours", "Max hold (hours)", "float"),
    ("order_usd", "Order size USD", "float"),
    ("fee_pct", "Pool fee % / leg", "float"),
    ("min_signal_volume_usd", "Min signal-candle volume USD", "float"),
    ("stranded_haircut_pct", "Stranded haircut %", "float"),
    ("alive_reserve_usd", "“Alive” reserve ≥ USD", "float"),
    ("alive_volume_24h_usd", "“Alive” 24h volume ≥ USD", "float"),
]


def config_from(query: dict) -> Config:
    # Default view: the 7-day swing, because every bias is visible at that
    # horizon. The scalp and buy-and-hold rows are on the same page, and the
    # scalp is the one where survivorship does not flatter the result.
    cfg = preset_config("swing_7d")
    for name, _label, kind in FIELDS:
        raw = (query.get(name) or [None])[0]
        if raw not in (None, ""):
            try:
                setattr(cfg, name, int(float(raw)) if kind == "int" else float(raw))
            except ValueError:
                pass
    model = (query.get("reserve_model") or [None])[0]
    if model:
        cfg.reserve_model = model
    return cfg.validate()


def money(x, digits=2):
    if x is None:
        return "—"
    sign = "−" if x < 0 else ""
    return f"{sign}${abs(x):,.{digits}f}"


def signed(x, digits=2):
    if x is None:
        return "—"
    return ("+" if x > 0 else "−" if x < 0 else "") + f"${abs(x):,.{digits}f}"


def esc(x):
    return html.escape(str(x if x is not None else "—"))


def cls(x):
    return "pos" if (x or 0) > 0 else "neg" if (x or 0) < 0 else ""


def when(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%d %b %H:%M")


# ------------------------------------------------------------------- charts

def equity_svg(stages, width=1080, height=340):
    series = [(s, c) for s, c in zip(stages, ("#f5c451", "#8b93a7", "#5b8def", "#b07fe8", "#ff6b5e"))
              if s["equity_curve"]]
    if not series:
        return "<p class=muted>No trades under these settings.</p>"
    xs = [p[0] for s, _ in series for p in s["equity_curve"]]
    ys = [p[1] for s, _ in series for p in s["equity_curve"]] + [0.0]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if x1 == x0:
        x1 = x0 + 3600
    pad = max((y1 - y0) * 0.12, 5)
    y0, y1 = y0 - pad, y1 + pad
    L, R, T, B = 78, 18, 16, 34

    def X(t):
        return L + (t - x0) / (x1 - x0) * (width - L - R)

    def Y(v):
        return T + (y1 - v) / (y1 - y0) * (height - T - B)

    out = [f'<svg viewBox="0 0 {width} {height}" role="img" '
           f'aria-label="Cumulative profit and loss by accounting stage">']
    for i in range(5):
        v = y0 + (y1 - y0) * i / 4
        out.append(f'<line x1="{L}" x2="{width-R}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" class="grid"/>'
                   f'<text x="{L-8}" y="{Y(v)+4:.1f}" class="tick" text-anchor="end">{money(v,0)}</text>')
    out.append(f'<line x1="{L}" x2="{width-R}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" class="zero"/>')
    for i in range(5):
        t = x0 + (x1 - x0) * i / 4
        out.append(f'<text x="{X(t):.1f}" y="{height-10}" class="tick" text-anchor="middle">'
                   f'{dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%d %b")}</text>')
    for s, colour in series:
        pts, prev_y = [f"{X(x0):.1f},{Y(0):.1f}"], Y(0)
        for t, v in s["equity_curve"]:
            pts.append(f"{X(t):.1f},{prev_y:.1f}")
            prev_y = Y(v)
            pts.append(f"{X(t):.1f},{prev_y:.1f}")
        width_px = 3.2 if s["key"] in ("naive", "honest") else 1.6
        dash = "" if s["key"] in ("naive", "honest") else ' stroke-dasharray="5 4" opacity=".75"'
        out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{colour}" '
                   f'stroke-width="{width_px}" stroke-linejoin="round"{dash}/>')
    out.append("</svg>")
    legend = "".join(
        f'<span><i style="background:{c}"></i>{esc(s["label"].split(" —")[0])} '
        f'<b class="{cls(s["total_pnl_usd"])}">{signed(s["total_pnl_usd"],0)}</b> '
        f'<span class=muted>({s["trades"]} trades)</span></span>' for s, c in series)
    return "".join(out) + f'<div class="legend">{legend}</div>'


def expectancy_bars(stages, order_usd):
    vals = [abs(s["expectancy_usd"] or 0) for s in stages]
    scale = max(vals + [1.0])
    rows = []
    for s in stages:
        v = s["expectancy_usd"] or 0
        w = abs(v) / scale * 46
        left = 50 if v >= 0 else 50 - w
        colour = "#35c48d" if v >= 0 else "#ff6b5e"
        rows.append(
            f'<div class="bar-row"><div class="bar-label">{esc(s["label"])}</div>'
            f'<div class="bar-track"><div class="bar-mid"></div>'
            f'<div class="bar" style="left:{left:.1f}%;width:{max(w,0.4):.1f}%;background:{colour}"></div></div>'
            f'<div class="bar-val {cls(v)}">{signed(v)}<span class=muted> / trade</span></div></div>')
    return "".join(rows)


# --------------------------------------------------------------------- page

CSS = """
:root{color-scheme:dark}*{box-sizing:border-box}
body{margin:0;background:#0b0e14;color:#e8ebf2;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif}
.wrap{max-width:1140px;margin:0 auto;padding:34px 22px 70px}
h1{font-size:40px;margin:0;letter-spacing:-.02em}h1 span{color:#f5c451}
.tag{font-size:18px;color:#c6ccda;max-width:820px;margin:10px 0 4px}
h2{font-size:21px;margin:38px 0 6px;letter-spacing:-.01em}h3{font-size:15px;margin:20px 0 6px}
.muted{color:#8b93a7}.small{font-size:13px}.pos{color:#35c48d}.neg{color:#ff6b5e}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:14px;margin:22px 0}
.card{background:#121722;border:1px solid #222a3d;border-radius:14px;padding:18px}
.card .k{font-size:12px;text-transform:uppercase;letter-spacing:.09em;color:#8b93a7}
.card .v{font-size:30px;font-weight:700;margin:4px 0;letter-spacing:-.02em}
.card.naive{border-color:#5a4a1e}.card.honest{border-color:#5e2b26}.card.gap{background:#1a1408;border-color:#f5c451}
.panel{background:#121722;border:1px solid #222a3d;border-radius:14px;padding:20px;margin:14px 0}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:#8b93a7;font-size:12px;text-transform:uppercase;letter-spacing:.07em;padding:8px 10px;border-bottom:1px solid #222a3d}
td{padding:10px;border-bottom:1px solid #1a2132;vertical-align:top}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
svg{width:100%;height:auto}.grid{stroke:#1c2436}.zero{stroke:#46506a;stroke-width:1.4}
.tick{fill:#8b93a7;font-size:12px}
.legend{display:flex;flex-wrap:wrap;gap:16px;font-size:13px;margin-top:10px}
.legend i{display:inline-block;width:18px;height:3px;vertical-align:middle;margin-right:6px;border-radius:2px}
.bar-row{display:grid;grid-template-columns:300px 1fr 150px;gap:14px;align-items:center;padding:7px 0}
.bar-track{position:relative;height:18px;background:#0b0e14;border-radius:5px}
.bar-mid{position:absolute;left:50%;top:0;bottom:0;width:1px;background:#46506a}
.bar{position:absolute;top:3px;height:12px;border-radius:3px}
.bar-val{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
form{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:12px}
label{font-size:12px;color:#8b93a7;display:block}input,select{width:100%;margin-top:4px;background:#0b0e14;
 border:1px solid #2a3349;color:#e8ebf2;border-radius:8px;padding:9px 10px;font-size:14px}
button{background:#f5c451;color:#161200;border:0;border-radius:9px;padding:11px 20px;font-weight:700;cursor:pointer;font-size:14px}
.verdict{border-left:4px solid #ff6b5e;background:#171019;padding:16px 20px;border-radius:0 12px 12px 0}
code{background:#0b0e14;padding:1px 6px;border-radius:5px;font-size:13px}
a{color:#f5c451}.scroll{overflow-x:auto}ul{padding-left:20px}li{margin:5px 0}
.pill{display:inline-block;padding:1px 8px;border-radius:20px;font-size:11px;border:1px solid #2a3349;color:#aeb6c8}
footer{margin-top:46px;border-top:1px solid #222a3d;padding-top:18px;color:#8b93a7;font-size:13px}
@media(max-width:760px){.bar-row{grid-template-columns:1fr}h1{font-size:30px}}
"""


def render(cfg: Config) -> str:
    snap, pools = load()
    out = run_all(pools, cfg)
    stages = out["stages"]
    naive, honest = stages[0], stages[-1]
    u, c = out["universe"], snap["cohort"]
    sol = snap.get("solana_verification") or {}
    ledger = sorted(out["_ledgers"]["honest"], key=lambda t: t.exit_ts)

    sensitivity = []
    for size in (25.0, 100.0, 500.0, 2000.0):
        c2 = Config(**{**cfg.__dict__, "order_usd": size})
        trades = [t for p in pools for t in run_pool(p, c2, timing=True, costs=True, haircut=True, data_end=out["universe"]["data_end_ts"])]
        pnls = [t.pnl_usd for t in trades]
        sensitivity.append((size, len(pnls),
                            statistics.fmean(pnls) if pnls else None,
                            (statistics.fmean(pnls) / size * 100) if pnls else None,
                            sum(t.entry_cost_usd + t.exit_cost_usd for t in trades) / len(pnls) if pnls else None))

    horizon_rows = ""
    for pname, (plabel, _over) in PRESETS.items():
        r = run_all(pools, preset_config(pname, cfg))
        st = {x["key"]: x for x in r["stages"]}
        q = "&".join(f"{k}={v}" for k, v in PRESETS[pname][1].items())
        horizon_rows += (
            f'<tr><td><a href="/?{q}"><b>{esc(plabel)}</b></a>'
            f'<div class="muted small">{esc(r["verdict"]["headline"])}</div></td>'
            f'<td class="num {cls(st["naive"]["expectancy_usd"])}">{signed(st["naive"]["expectancy_usd"])}'
            f'<div class="muted small">{st["naive"]["trades"]} trades</div></td>'
            f'<td class="num {cls(st["timing"]["delta_expectancy_usd"])}">{signed(st["timing"]["delta_expectancy_usd"])}</td>'
            f'<td class="num {cls(st["universe"]["delta_expectancy_usd"])}">{signed(st["universe"]["delta_expectancy_usd"])}</td>'
            f'<td class="num {cls(st["execution"]["delta_expectancy_usd"])}">{signed(st["execution"]["delta_expectancy_usd"])}</td>'
            f'<td class="num {cls(st["honest"]["delta_expectancy_usd"])}">{signed(st["honest"]["delta_expectancy_usd"])}</td>'
            f'<td class="num {cls(st["honest"]["expectancy_usd"])}"><b>{signed(st["honest"]["expectancy_usd"])}</b>'
            f'<div class="muted small">{st["honest"]["trades"]} trades · {st["honest"]["stranded"]} stranded · '
            f'{st["honest"]["censored"]} censored</div></td></tr>')

    stage_rows = ""
    for s in stages:
        delta = "—" if s["delta_expectancy_usd"] is None else signed(s["delta_expectancy_usd"])
        lo, hi = s["ci95_expectancy_usd"]
        stage_rows += (
            f'<tr><td><b>{esc(s["label"])}</b><div class="muted small">{esc(s["blurb"])}</div></td>'
            f'<td class=num>{s["universe_pools"]}</td><td class=num>{s["trades"]}</td>'
            f'<td class="num {cls(s["expectancy_usd"])}"><b>{signed(s["expectancy_usd"])}</b>'
            f'<div class="muted small">95% CI {signed(lo)} … {signed(hi)}</div></td>'
            f'<td class="num {cls(s["delta_expectancy_usd"])}">{delta}</td>'
            f'<td class="num {cls(s["total_pnl_usd"])}">{signed(s["total_pnl_usd"])}</td>'
            f'<td class=num>{s["win_rate_pct"] if s["win_rate_pct"] is not None else "—"}%</td>'
            f'<td class=num>{s["stranded"]}</td></tr>')

    ledger_rows = "".join(
        f'<tr><td>{esc(t.pool)}<div class="muted small"><code>{esc(t.address[:8])}…</code> '
        f'{"<span class=pill>alive today</span>" if t.alive_today else "<span class=pill>dead today</span>"}</div></td>'
        f'<td class=num>{when(t.entry_ts)}</td><td class=num>{when(t.exit_ts)}</td>'
        f'<td>{esc(t.reason.replace("_"," "))}</td>'
        f'<td class="num {cls(t.gross_return_pct)}">{t.gross_return_pct:+.1f}%</td>'
        f'<td class=num>{money(t.entry_cost_usd + t.exit_cost_usd)}</td>'
        f'<td class=num>{money(t.haircut_usd) if t.haircut_usd else "—"}</td>'
        f'<td class="num {cls(t.pnl_usd)}"><b>{signed(t.pnl_usd)}</b></td></tr>'
        for t in ledger[:60])

    sens_rows = "".join(
        f'<tr><td class=num>{money(s,0)}</td><td class=num>{n}</td>'
        f'<td class="num {cls(e)}">{signed(e)}</td>'
        f'<td class="num {cls(p)}">{p:+.2f}%</td><td class=num>{money(cost)}</td></tr>'
        if e is not None else f'<tr><td class=num>{money(s,0)}</td><td colspan=4 class=muted>no trades</td></tr>'
        for s, n, e, p, cost in sensitivity)

    controls = "".join(
        f'<div><label>{esc(label)}<input name="{name}" value="{getattr(cfg, name)}" '
        f'inputmode="decimal"></label></div>' for name, label, _ in FIELDS)
    sel = lambda v: " selected" if cfg.reserve_model == v else ""  # noqa: E731

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>HonestFill — the backtest you published vs the trades you would have got</title>
<style>{CSS}</style></head><body><div class="wrap">
<div class="muted small">SOLANA DEX BACKTEST AUDIT · DATA PROVIDED BY COINGECKO</div>
<h1>Honest<span>Fill</span></h1>
<p class="tag">Every DEX backtest is flattered by four quiet assumptions: the pools you can
still see, the fill you never got, the price impact you did not pay, and the exit that never
printed. HonestFill runs one strategy five times, removing one assumption at a time, and
prices each one in dollars.</p>
<p class="muted small">Cohort: <b>{u['pools']} {esc(c['dex'])} pools on {esc(c['network'])}</b>
created {esc(c['created_from'])} → {esc(c['created_to'])} (consecutive by creation time, at
least {c['min_age_hours']//24} days old, no reserve or volume filter) · {u['candles']:,} hourly
candles · recorded {esc(snap['recorded_at_utc'])} · {esc(snap['source'])}
{f"· Solana slot {sol.get('slot'):,}, {sol.get('accounts_found')}/{sol.get('checked')} pool accounts found on chain" if sol.get('slot') else ""}</p>

<div class="cards">
 <div class="card"><div class="k">Still alive today</div><div class="v">{u['alive_today']} / {u['pools']}</div>
  <div class="muted small">{u['alive_pct']}% pass the screen a trader browsing today would apply
  (reserve ≥ {money(cfg.alive_reserve_usd,0)}, 24h volume ≥ {money(cfg.alive_volume_24h_usd,0)}).
  The other {u['dead_today']} are invisible to a normal backtest.</div></div>
 <div class="card naive"><div class="k">Naive expectancy</div>
  <div class="v {cls(naive['expectancy_usd'])}">{signed(naive['expectancy_usd'])}</div>
  <div class="muted small">per {money(cfg.order_usd,0)} trade · {naive['trades']} trades ·
  {naive['win_rate_pct']}% win rate · {signed(naive['total_pnl_usd'])} total</div></div>
 <div class="card honest"><div class="k">Honest expectancy</div>
  <div class="v {cls(honest['expectancy_usd'])}">{signed(honest['expectancy_usd'])}</div>
  <div class="muted small">per {money(cfg.order_usd,0)} trade · {honest['trades']} trades ·
  {honest['win_rate_pct']}% win rate · {signed(honest['total_pnl_usd'])} total</div></div>
 <div class="card gap"><div class="k">The flattery gap</div>
  <div class="v">{money(out['gap']['expectancy_usd'])}</div>
  <div class="muted small">per trade of imaginary edge —
  {abs((out['gap']['expectancy_usd'] or 0) / cfg.order_usd * 100):.1f}% of every order,
  before you have made a single real decision.</div></div>
</div>

<div class="verdict"><b>{esc(out['verdict']['headline'])}.</b>
<span class="muted">{esc(out['verdict']['detail'])} Honest 95% bootstrap interval:
{signed(honest['ci95_expectancy_usd'][0])} … {signed(honest['ci95_expectancy_usd'][1])} per trade
over {honest['trades']} trades. This tool does not predict profit and will not tell you a
strategy works because a small sample happened to go up.</span></div>

<h2>Where the imaginary edge goes</h2>
<p class="muted">Identical signal, identical candles. Each row removes exactly one assumption,
so the delta column is that assumption's price. Deltas are per trade, because the honest
universe legitimately contains more trades than the survivor-only one.</p>
<div class="panel">{expectancy_bars(stages, cfg.order_usd)}</div>
<div class="panel scroll"><table><tr><th>Accounting</th><th class=num>Pools</th><th class=num>Trades</th>
<th class=num>Expectancy / trade</th><th class=num>Δ this assumption</th><th class=num>Total P&amp;L</th>
<th class=num>Win rate</th><th class=num>Stranded</th></tr>{stage_rows}</table></div>

<h2>Horizon decides which bias kills you</h2>
<p class="muted">The same cohort and the same breakout signal at three horizons, all shown —
including the one where survivorship does <i>not</i> flatter the result. Short horizons are eaten
by fees and price impact; long horizons are eaten by the pools that died while you held them.
Click a row to load that strategy into the whole page. Deltas are dollars per
{money(cfg.order_usd,0)} trade. Positions whose deadline falls after the recording ends are
censored — excluded and counted, never marked at the last print.</p>
<div class="panel scroll"><table><tr><th>Strategy</th><th class=num>Naive</th><th class=num>Δ timing</th>
<th class=num>Δ dead pools</th><th class=num>Δ fee+impact</th><th class=num>Δ stranded</th>
<th class=num>Honest</th></tr>{horizon_rows}</table></div>

<h2>Equity curves, same strategy</h2>
<p class="muted">Cumulative P&amp;L at a fixed {money(cfg.order_usd,0)} per trade, by exit time.
The gold line is the backtest people publish. The red line is the same rules with the dead
pools left in and the fills paid for.</p>
<div class="panel">{equity_svg(stages)}</div>

<h2>Change the strategy — the audit reruns</h2>
<p class="muted">Breakout: a closed hourly candle closes above the highest high of the previous
N printed candles, on at least the volume below. One position per pool, 24h cooldown, a stranded
position blocks its pool for good.</p>
<div class="panel"><form method="get">{controls}
<div><label>Historical reserve model<select name="reserve_model">
<option value="constant_k"{sel('constant_k')}>constant-k rescaled (default)</option>
<option value="current"{sel('current')}>today's reserve, raw</option></select></label></div>
<div style="align-self:end"><button type="submit">Rerun audit</button></div></form></div>

<h2>Order size is a strategy parameter, not a detail</h2>
<p class="muted">Same honest rules, only the notional changes. In pools this thin, expectancy
as a percentage of the order is not scale-free — a backtest that does not state its size has
not stated its result.</p>
<div class="panel scroll"><table><tr><th class=num>Order</th><th class=num>Trades</th>
<th class=num>Expectancy</th><th class=num>% of order</th><th class=num>Fee + impact / trade</th></tr>
{sens_rows}</table></div>

<h2>Honest trade ledger</h2>
<p class="muted">First {min(60, len(ledger))} of {len(ledger)} trades.
<a href="/ledger.csv">Download the full ledger as CSV</a> · <a href="/api/run">JSON</a>.
Dead pools are labelled, not deleted.</p>
<div class="panel scroll"><table><tr><th>Pool</th><th class=num>Entry (UTC)</th><th class=num>Exit</th>
<th>Reason</th><th class=num>Price move</th><th class=num>Fee+impact</th><th class=num>Haircut</th>
<th class=num>P&amp;L</th></tr>{ledger_rows}</table></div>

<h2>What this does not know</h2>
<div class="panel"><ul>
<li><b>Historical reserves are estimated, not observed.</b> CoinGecko publishes a pool's current
<code>reserve_in_usd</code> (both sides combined; the quote side of a balanced constant-product
pool is half). We rescale it to trade time with constant-product arithmetic,
<code>x_then = x_now · √(P_then/P_now)</code>, which is exact only if liquidity was never added
or removed and fees never accrued. Switch the model above to see the raw-reserve answer.</li>
<li><b>Hourly candles are not ticks.</b> When a stop and a target print in the same candle we
assume the stop, and a gap through the stop fills at the open. Both are conventions, stated
here rather than buried.</li>
<li><b>The stranded haircut is an assumption with a dial on it</b> ({cfg.stranded_haircut_pct:g}%
by default), not a measurement. A dead AMM pool can usually still be sold into — for whatever
its remaining quote reserve is worth, which the impact model already charges.</li>
<li><b>The timing delta is often near zero in hourly data, and that is a finding, not a bug.</b>
CoinGecko's next hourly open usually equals the previous close, so moving the fill from the signal
close to the next open changes little until a pool gaps or stops printing — which is exactly when
the buy-and-hold row shows it costing real money. At minute resolution, or with a latency model,
this line would grow.</li>
<li><b>One cohort, one DEX, one week of launches.</b> {u['pools']} pools is enough to price the
biases and far too few to certify a strategy. Record your own cohort with
<code>scripts/record_snapshot.py</code>.</li>
<li><b>No MEV, no priority fees, no failed transactions, no token taxes or freeze authority.</b>
Real fills on Solana are worse than the honest line, not better.</li>
<li><b>Pool fee is a setting</b> ({cfg.fee_pct:g}% per leg): CoinGecko's megafilter does not
publish the fee tier for these pools.</li>
</ul></div>

<footer>Data provided by <a href="https://www.coingecko.com/en/api">CoinGecko</a> ·
pool accounts verified read-only against Solana JSON-RPC · no wallet, no signing, no
transactions · snapshot recorded {esc(snap['recorded_at_utc'])}, so these numbers reproduce
exactly offline · MIT licensed. Not financial advice; a measurement instrument.</footer>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype="text/html; charset=utf-8"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urlparse(self.path)
        cfg = config_from(parse_qs(parsed.query))
        snap, pools = load()
        if parsed.path == "/api/run":
            out = run_all(pools, cfg)
            out.pop("_ledgers")
            out["snapshot"] = {k: snap[k] for k in ("recorded_at_utc", "source", "cohort")}
            out["attribution"] = "Data provided by CoinGecko"
            return self._send(json.dumps(out, indent=2), "application/json")
        if parsed.path == "/ledger.csv":
            out = run_all(pools, cfg)
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["stage", "pool", "address", "alive_today", "signal_utc", "entry_utc",
                        "exit_utc", "entry_price", "exit_price", "reason", "stranded",
                        "gross_return_pct", "entry_cost_usd", "exit_cost_usd", "haircut_usd", "pnl_usd"])
            iso = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()  # noqa: E731
            for stage, trades in out["_ledgers"].items():
                for t in sorted(trades, key=lambda x: x.exit_ts):
                    w.writerow([stage, t.pool, t.address, t.alive_today, iso(t.signal_ts),
                                iso(t.entry_ts), iso(t.exit_ts), t.entry_price, t.exit_price,
                                t.reason, t.stranded, round(t.gross_return_pct, 4),
                                round(t.entry_cost_usd, 4), round(t.exit_cost_usd, 4),
                                round(t.haircut_usd, 4), round(t.pnl_usd, 4)])
            return self._send(buf.getvalue(), "text/csv; charset=utf-8")
        if parsed.path in ("/", "/index.html"):
            return self._send(render(cfg))
        self.send_error(404)


def main(port=8765, host="127.0.0.1"):
    load()
    print(f"HonestFill on http://{host}:{port}  (Ctrl-C to stop)")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
