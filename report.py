"""reports/latest.html — the Stock Radar page."""
import datetime as dt
import json
import os
from html import escape as e

import pandas as pd

import sdb
import track

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "reports")


def pct(x, d=1, sign=True):
    if x is None or pd.isna(x):
        return "<span class='muted'>—</span>"
    v = x * 100
    cls = "pos" if v > 0 else ("neg" if v < 0 else "")
    return f"<span class='{cls}'>{v:+.{d}f}%</span>" if sign else f"{v:.{d}f}%"


def money(x):
    cls = "pos" if x > 0 else ("neg" if x < 0 else "")
    return f"<span class='{cls}'>{'+' if x > 0 else ''}{x:,.0f}$</span>"


def stars(n):
    return "<span class='star'>" + "★" * int(n) + "</span><span class='muted'>" + "★" * (5 - int(n)) + "</span>"


def line_chart(series, labels=("Portfolio", "SPY"), colors=("#3ddc97", "#8b98a3")):
    """series: list of (label, a, b)."""
    if len(series) < 2:
        return "<p class='muted'>The chart will appear after a few days of data.</p>"
    W, H, P = 900, 220, 36
    vals = [v for _, a, b in series for v in (a, b)]
    lo, hi = min(vals), max(vals)
    hi = hi if hi > lo else lo + 1
    X = lambda i: P + (W - 2 * P) * i / (len(series) - 1)
    Y = lambda v: H - 22 - (H - 40) * (v - lo) / (hi - lo)
    paths = ""
    for k, col in ((1, colors[0]), (2, colors[1])):
        pts = " ".join(f"{X(i):.1f},{Y(s[k]):.1f}" for i, s in enumerate(series))
        paths += f"<polyline points='{pts}' fill='none' stroke='{col}' stroke-width='2'/>"
    ax = (f"<text x='4' y='{Y(hi) + 4:.0f}' class='ax'>{hi:,.0f}</text><text x='4' y='{Y(lo) + 4:.0f}' class='ax'>{lo:,.0f}</text>"
          f"<text x='{P}' y='{H - 4}' class='ax'>{e(series[0][0])}</text>"
          f"<text x='{W - P}' y='{H - 4}' class='ax' text-anchor='end'>{e(series[-1][0])}</text>")
    leg = "".join(f"<span><i style='background:{c}'></i>{l}</span>" for l, c in zip(labels, colors))
    return f"<svg viewBox='0 0 {W} {H}' class='chart'>{ax}{paths}</svg><div class='legend'>{leg}</div>"


def radar_table(rad, rows):
    h = ("<tr><th>#</th><th>Ticker</th><th style='text-align:left'>Name / sector</th><th>Price</th><th>Rank</th><th>Score</th><th>1 yr</th>"
         "<th>vs MA200</th><th>From high</th><th>Fwd P/E</th><th>Rev growth</th><th>ROE</th><th>Momentum · Trend · Quality · Growth · Value · Risk</th></tr>")
    body = ""
    for i, t in enumerate(rows, 1):
        if t not in rad.index:
            continue
        r = rad.loc[t]
        bars = "".join(f"<i style='height:{max(r[c], 0.04) * 22:.0f}px' title='{c} {r[c] * 100:.0f}'></i>"
                       for c in ("momentum", "trend", "quality", "growth", "value", "risk"))
        fpe = r.get("forwardPE")
        body += (f"<tr><td>{int(list(rad.index).index(t)) + 1}</td><td><b>{e(t)}</b></td>"
                 f"<td class='nm'>{e(str(r.get('shortName') or '')[:24])}<br><span class='muted'>{e(str(r.get('sector') or ''))}</span></td>"
                 f"<td>{r.price:,.2f}</td><td>{stars(r.stars)}</td><td><b>{r.score:.0f}</b></td><td>{pct(r.ret_1y, 0)}</td>"
                 f"<td>{pct(r.dist200, 0)}</td><td>{pct(r.dd, 0)}</td>"
                 f"<td>{'' if fpe is None or pd.isna(fpe) else f'{fpe:.1f}'}</td><td>{pct(r.get('revenueGrowth'), 0)}</td>"
                 f"<td>{pct(r.get('returnOnEquity'), 0, False) if pd.notna(r.get('returnOnEquity')) else '—'}</td><td class='bars'>{bars}</td></tr>")
    return f"<div class='scroll'><table>{h}{body}</table></div>"


def build(con, cfg, rad, px, plays, leap_list, day):
    os.makedirs(OUT, exist_ok=True)
    bench = cfg.get("benchmark", "SPY")
    # ---- today's daily option plays
    if plays:
        cards = ""
        for p in plays:
            col = "var(--green)" if p["right"] == "call" else "var(--red)"
            cards += (f"<div class='play'><div><b style='color:{col}'>{e(p['ticker'])} {'CALL' if p['right'] == 'call' else 'PUT'}</b> "
                      f"${p['strike']:g} · expires {p['expiry']} ({p['days']} days)</div>"
                      f"<div class='big'>${p['mid']:.2f} <span class='muted'>/ contract ${p['cost']:,}</span></div>"
                      f"<div class='muted'>delta {p['delta']:+.2f} · IV {p['iv'] * 100:.0f}% · breakeven ${p['breakeven']:,.2f} "
                      f"({pct(p['move_needed'])} at expiry) · OI {p['oi']:,} · spread {p['spread_pct']}%</div>"
                      f"<div class='why'>{e(p['reason'])}{' · <span class=muted>tracking a position opened earlier</span>' if p.get('already') else ''}</div></div>")
        plays_html = f"<div class='plays'>{cards}</div>"
    else:
        plays_html = "<p class='muted'>No tickers matched the criteria today (or the contracts were not liquid enough).</p>"
    rules = (f"Tracking rules: take profit +{cfg.get('daily_take_profit', .5) * 100:.0f}%, stop loss −{cfg.get('daily_stop_loss', .5) * 100:.0f}%, "
             f"max {cfg.get('daily_max_hold_days', 14)} days, or when 7 days remain to expiry. Entry price = mid price at the time of the idea.")
    # ---- tracked ideas
    def ideas_table(kind, limit=40):
        rows = con.execute("""SELECT date,ticker,side,strike,expiry,entry,COALESCE(exit_price,last),status,exit_reason,qty,reason
                              FROM ideas WHERE kind=? ORDER BY date DESC, id DESC LIMIT ?""", (kind, limit)).fetchall()
        if not rows:
            return "<p class='muted'>No positions yet.</p>"
        b = ""
        for d, t, side, k, ex, en, now, st, why, q, rs in rows:
            ch = (now / en - 1) if en else 0
            b += (f"<tr><td>{d}</td><td><b>{e(t)}</b> {'C' if side == 'call' else 'P'} {k:g}</td><td>{ex}</td><td>{q:g}</td>"
                  f"<td>${en:.2f}</td><td>${now:.2f}</td><td>{pct(ch, 0)}</td><td>{money((now - en) * 100 * q)}</td>"
                  f"<td class='muted'>{'open' if st == 'open' else e(why or '')}</td></tr>")
        return ("<div class='scroll'><table><tr><th>Entry date</th><th>Contract</th><th>Expiry</th><th>Qty</th><th>Entry</th>"
                f"<th>Now</th><th>%</th><th>P/L</th><th>Status</th></tr>{b}</table></div>")

    def stat_cards(kind, label):
        s = track.idea_stats(con, kind)
        if not s:
            return ""
        win = "" if s["win"] is None else f"{s['win']:.0f}% of closed trades won · "
        return (f"<div><span>{label}</span><b>{money(s['pl'])}</b><em>{s['n']} trades · {s['open']} open · "
                f"{win}cost ${s['cost']:,.0f} · {s['ret']:+.1f}%</em></div>")

    # ---- LEAP ideas
    lrows = ""
    for L in sorted(leap_list, key=lambda x: (-x["score"], -x["target"])):
        lrows += (f"<tr><td><b>{e(L['ticker'])}</b>{' ⭐' if L.get('watch') else ''}</td><td>{L['score']:.0f}</td><td>${L['underlying']:,.2f}</td>"
                  f"<td>{L['expiry']}</td><td>${L['strike']:g}</td><td>{L['delta']:.2f}</td><td>${L['mid']:.2f}</td>"
                  f"<td>${L['cost']:,}</td><td>${L['breakeven']:,.2f}</td><td>{pct(L['move_needed'])}</td>"
                  f"<td>{L['extrinsic_pct_yr']:.1f}%</td><td>{L['leverage']}×</td><td>{L['iv'] * 100:.0f}%</td><td>{L['spread_pct']}%</td></tr>")
    leap_html = ("<div class='scroll'><table><tr><th>Ticker</th><th>Score</th><th>Stock price</th><th>Expiry</th><th>Strike</th><th>Delta</th>"
                 "<th>Price</th><th>1 contract</th><th>Breakeven</th><th>Move needed</th><th>Time premium/yr</th><th>Leverage</th><th>IV</th>"
                 f"<th>Spread</th></tr>{lrows}</table></div>") if lrows else "<p class='muted'>Could not fetch the options chain today.</p>"
    # ---- portfolio
    pr = con.execute("SELECT date, value, bench FROM portfolio WHERE name='radar_top' ORDER BY date").fetchall()
    port_html = line_chart([(d, v, b) for d, v, b in pr], ("Radar Top 10", bench)) if pr else ""
    if pr:
        hold = json.loads(con.execute("SELECT holdings FROM portfolio WHERE name='radar_top' ORDER BY date DESC LIMIT 1").fetchone()[0])
        port_html = (f"<div class='kpis'><div><span>Radar Top {cfg.get('portfolio_top_n', 10)}</span><b>${pr[-1][1]:,.0f}</b>"
                     f"<em>{pct(pr[-1][1] / pr[0][1] - 1)} since {pr[0][0]}</em></div><div><span>{bench} same capital</span>"
                     f"<b>${pr[-1][2]:,.0f}</b><em>{pct(pr[-1][2] / pr[0][2] - 1)}</em></div><div><span>Holding</span>"
                     f"<b style='font-size:15px'>{', '.join(hold)}</b><em>rebalanced at the start of each month</em></div></div>" + port_html)
    # ---- scoreboard
    sb, nsnap = track.pick_scoreboard(con, px, bench)
    sb_rows = ""
    for h, g in sb.items():
        cells = "".join(f"<td>{'—' if not g[s] else pct(g[s][0] / 100) + f' <span class=muted>({g[s][1]:.0f}% win · n={g[s][2]})</span>'}</td>"
                        for s in (5, 4, 3, 2, 1))
        sb_rows += f"<tr><td>{h}</td>{cells}</tr>"
    sb_html = (f"<div class='scroll'><table><tr><th>After</th><th>★★★★★</th><th>★★★★</th><th>★★★</th><th>★★</th><th>★</th></tr>{sb_rows}</table></div>"
               f"<p class='note'>Each cell = average gain/loss <b>vs {bench}</b> for tickers at that rank, measured from the snapshot at the start of each month "
               f"({nsnap} so far). The table fills in over time; it needs 12+ months to be trustworthy.</p>")
    # ---- backtest
    bt = track.backtest_price_only(px, bench)
    bt_html = ""
    if bt:
        yrs = len(bt) / 12
        cagr = bt[-1][1] ** (1 / yrs) - 1 if yrs else 0
        bc = bt[-1][2] ** (1 / yrs) - 1 if yrs else 0
        bt_html = (f"<div class='kpis'><div><span>Top 20 momentum + trend</span><b>{pct(bt[-1][1] - 1, 0)}</b><em>{pct(cagr)}/yr</em></div>"
                   f"<div><span>{bench}</span><b>{pct(bt[-1][2] - 1, 0)}</b><em>{pct(bc)}/yr</em></div></div>"
                   + line_chart([(m, a * 100, b * 100) for m, a, b in bt], ("Top 20 (price 1 → 100)", bench))
                   + "<p class='note'>Price only (12-1 month momentum + above MA200), buy at the start of the month and hold 1 month. Uses the <b>current</b> list of tickers, "
                     "so results are inflated (past losers have already dropped out of the index and are missing). For reference only, not proof.</p>")
    top = list(rad.index[: cfg.get("radar_show", 40)])
    watch = [t for t in cfg.get("watchlist", []) if t in rad.index]
    stat = "".join(x for x in (stat_cards("daily", "Daily option plays (1 contract per trade)"),
                               stat_cards("leap", f"LEAP wallet (${cfg.get('leap_monthly_budget', 2000):,}/month)")) if x)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stock Radar</title>
<style>
:root{{--bg:#07090b;--panel:#0d1116;--line:#1b2127;--fg:#d7dee4;--muted:#7d8a95;--green:#3ddc97;--amber:#f5a524;--red:#ff6b5b}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 ui-monospace,Consolas,monospace}}
main{{max-width:1240px;margin:0 auto;padding:20px 16px 60px}}h1{{font-size:20px;margin:0 0 4px;color:var(--green);letter-spacing:.06em}}
h2{{font-size:13px;letter-spacing:.14em;color:var(--muted);margin:32px 0 10px;text-transform:uppercase}}
.muted{{color:var(--muted)}}.pos{{color:var(--green)}}.neg{{color:var(--red)}}.star{{color:var(--amber)}}
.scroll{{overflow-x:auto;border:1px solid var(--line);border-radius:6px}}table{{border-collapse:collapse;width:100%;font-size:12.5px}}
th,td{{padding:6px 9px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}}th{{color:var(--muted);font-weight:500;background:var(--panel)}}
td:first-child,th:first-child,td.nm{{text-align:left}}td.nm{{white-space:normal;min-width:150px}}
td.bars{{text-align:left}}td.bars i{{display:inline-block;width:9px;margin-right:2px;background:var(--green);vertical-align:bottom;opacity:.8}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin-bottom:10px}}.kpis div{{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:12px}}
.kpis div>span{{display:block;color:var(--muted);font-size:11px;letter-spacing:.08em;text-transform:uppercase}}.kpis div>b{{display:block;font-size:20px;margin:4px 0}}.kpis em{{font-style:normal;color:var(--muted);font-size:12px}}
.plays{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:10px}}.play{{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;display:grid;gap:4px}}
.play .big{{font-size:20px}}.play .why{{font-size:12.5px;border-top:1px solid var(--line);padding-top:6px;margin-top:2px}}
.note{{color:var(--muted);font-size:12.5px;max-width:900px}}.warn{{background:#1c1408;border:1px solid #5a4415;color:#f2d19b;border-radius:6px;padding:10px 14px;font-size:12.5px}}
.chart{{width:100%;height:auto;background:var(--panel);border:1px solid var(--line);border-radius:6px}}.chart .ax{{fill:var(--muted);font-size:11px}}
.legend{{display:flex;gap:14px;margin-top:6px;font-size:12px}}.legend i{{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}}
</style></head><body><main>
<h1>STOCK RADAR</h1>
<div class="muted">Data through the {day} session · updated {sdb.now_str()} · {len(rad):,} tickers scored</div>
<p class="warn">Personal research tool, not investment advice. Options can lose 100% of the money put in. Every idea below is
<b>price-locked when issued</b> and tracked against real prices afterward — check the scoreboard before trusting any signal.</p>
<div class="kpis">{stat}</div>
<h2>Today's option plays · 3–7 weeks</h2>{plays_html}<p class="note">{e(rules)}</p>
<h2>Option play tracking</h2>{ideas_table('daily')}
<h2>LEAP ideas · calls ≥ 12 months for high-scoring tickers</h2>{leap_html}
<p class="note">Delta 0.75 ≈ "stock replacement" (little time premium, moves almost like the stock); delta 0.50 is cheaper, more leveraged, and easier to lose entirely.
"Time premium/yr" = the part of the price that is not intrinsic value, divided by years to expiry — lower is better. ⭐ = ticker on your watchlist.</p>
<h2>Virtual LEAP wallet · buys the 2 best LEAPs each month</h2>{ideas_table('leap')}
<h2>Long-term radar · top {len(top)}</h2>{radar_table(rad, top)}
<h2>Your watchlist</h2>{radar_table(rad, watch)}
<p class="note">Score 0–100 = rank across the whole S&amp;P 500 + Nasdaq-100: 12-month momentum (25%), trend vs MA200 (15%),
quality ROE/profit margin (20%), revenue/earnings growth (20%), valuation forward P/E &amp; PEG (10%), volatility/drawdown risk (10%).
★★★★★ = top 5%.</p>
<h2>Virtual Radar Top 10 portfolio vs {bench}</h2>{port_html}
<h2>Radar scoreboard · do the star ranks really beat {bench}?</h2>{sb_html}
<h2>Backtest (price only)</h2>{bt_html}
</main></body></html>"""
    path = os.path.join(OUT, "latest.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path
