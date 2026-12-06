"""reports/latest.html — the Stock Radar page: one self-contained HTML file (no external requests)."""
import datetime as dt
import json
import os
from html import escape as e

import pandas as pd

import autotrade
import mylist
import paper
import sdb
import track

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "reports")

# --------------------------------------------------------------------------- plain-English glossary
# (group, key, label, short answer shown in the popover, longer note shown in the guide)
GLOSSARY = [
    ("Reading the radar", "score", "Score",
     "A 0–100 ranking of this stock against every other stock on the radar. 100 is the best.",
     "It blends six things: momentum, trend, quality, growth, value and risk. It is a ranking, not a forecast, and it says nothing about price targets."),
    ("Reading the radar", "stars", "Rank (stars)",
     "Stars group stocks by score: 5 stars is the top 5%, 4 is the next 10%, 3 the next 20%, 2 the next 30%, 1 the bottom 35%.",
     "Use stars as a quick filter. The Scoreboard on the Performance tab checks whether higher stars have actually beaten the market."),
    ("Reading the radar", "profile", "Strengths bars",
     "Six small bars per stock, left to right: momentum, trend, quality, growth, value, risk. Taller is better.",
     "Hover a bar to see its exact 0–100 value. They show why a score is high, for example strong growth but expensive value."),
    ("Reading the radar", "momentum", "Momentum",
     "How much the price rose over the past year, skipping the most recent month. Winners tend to keep winning for a while.",
     "Default weight 25% of the score. Compared against all other stocks, not against a fixed number."),
    ("Reading the radar", "trend", "Trend",
     "Is the price above its 200-day average, and is the 50-day average above the 200-day? Both are signs of a healthy uptrend.",
     "Default weight 15% of the score."),
    ("Reading the radar", "quality", "Quality",
     "How profitable the company is: return on equity and profit margin. Higher means it earns more from what it has.",
     "Default weight 20% of the score."),
    ("Reading the radar", "growth", "Growth",
     "How fast revenue and earnings are growing compared with a year earlier.",
     "Default weight 20% of the score."),
    ("Reading the radar", "value", "Value",
     "How cheap the stock is for what it earns, using forward P/E and the PEG ratio. Cheaper scores higher.",
     "Default weight 10% of the score. Fast growers often look expensive here and that is normal."),
    ("Reading the radar", "risk", "Risk",
     "How bumpy the ride has been: price swings over the past year and how far it sits below its 52-week high. Calmer scores higher.",
     "Default weight 10% of the score."),
    ("Reading the radar", "ret1y", "1 yr",
     "The stock's price change over the last 12 months.", ""),
    ("Reading the radar", "ma200", "vs MA200",
     "How far the price is above (+) or below (−) its 200-day moving average, which is the average close over roughly 10 months.",
     "Above the line usually means a long-term uptrend. Far above can mean stretched."),
    ("Reading the radar", "fromhigh", "From high",
     "How far the price is below its highest price of the past 52 weeks. 0% means it is at its high.",
     "A large drop can mean a bargain or a problem. This column only tells you how far it fell."),
    ("Reading the radar", "fpe", "Fwd P/E",
     "Price divided by the profit analysts expect over the next 12 months. Lower means cheaper relative to profit.",
     "A very high number means investors are paying up for growth. Compare within the same sector."),
    ("Reading the radar", "revgrowth", "Rev growth",
     "Latest reported revenue growth compared with the same period a year earlier.", ""),
    ("Reading the radar", "roe", "ROE",
     "Return on equity: yearly profit as a share of shareholders' money. Higher means the company uses capital well.",
     "Very high ROE can also come from heavy debt, so read it together with the other columns."),
    ("Reading the radar", "watch", "Watchlist (star icon)",
     "A star next to a ticker means it is on your watchlist in config.json. Those stocks are always checked, even if they rank low.", ""),

    ("Options", "option", "Option contract",
     "A contract that gives you the right to buy or sell 100 shares at a set price before a set date. You pay a premium up front.",
     "Prices on this page are per share. One contract controls 100 shares, so multiply by 100 for the cost."),
    ("Options", "call", "Call",
     "A bet that the stock goes up. It pays off if the price ends above your breakeven before the contract expires.", ""),
    ("Options", "put", "Put",
     "A bet that the stock goes down. It pays off if the price ends below your breakeven before the contract expires.", ""),
    ("Options", "leap", "LEAP",
     "A long-dated option that expires a year or more from now. It gives the idea time to work and loses value more slowly each day than a short-dated one.", ""),
    ("Options", "cost", "Cost (max loss)",
     "What one contract costs to open. For a bought option this is the most you can lose, which is the whole amount if the idea fails.", ""),
    ("Options", "strike", "Strike",
     "The fixed price in the contract. A call lets you buy at the strike, a put lets you sell at the strike.", ""),
    ("Options", "expiry", "Expiry",
     "The last day the contract is valid. After that it is worth nothing unless it has value left to exercise.", ""),
    ("Options", "breakeven", "Breakeven",
     "The stock price at expiry where you neither make nor lose money. Past it, you profit.", ""),
    ("Options", "move", "Move needed",
     "How far the stock must move from today's price to reach breakeven by expiry. Smaller is easier.", ""),
    ("Options", "delta", "Delta",
     "How much the option price moves when the stock moves $1. Around 0.75 behaves almost like owning the stock. Around 0.50 is cheaper but needs more movement.",
     "Calls have positive delta and puts have negative delta. Delta is also a rough hint of the chance the option finishes in profit."),
    ("Options", "iv", "IV (implied volatility)",
     "How big a price swing the options market expects. Higher IV makes options more expensive.", ""),
    ("Options", "oi", "Open interest",
     "How many contracts of this option are currently open. More means it is easier to buy and sell at a fair price.", ""),
    ("Options", "spread", "Spread",
     "The gap between the buy and sell price as a share of the price. A wide spread is a hidden cost, and under 10% is easier to trade.", ""),
    ("Options", "timepremium", "Time premium per year",
     "The part of the option's price that is not real value today, spread over the years left. Lower is better because you pay less for time.", ""),
    ("Options", "leverage", "Leverage",
     "How many times more the option moves than the stock, in percent. 3× means a 1% stock move changes the option about 3%, in both directions.", ""),
    ("Options", "style", "Style",
     "Stock replacement is the higher-delta pick, with less time premium and a more stock-like ride. Cheaper and riskier is the lower-delta pick, with more leverage and a bigger chance of losing it all.", ""),

    ("Tracking and testing", "locked", "Price-locked",
     "Every idea is saved with its price at the moment it appeared and is never edited. Later results are measured against that saved price, so nothing is rewritten with hindsight.", ""),
    ("Tracking and testing", "wallet", "Virtual wallet",
     "A pretend account that opens each idea at its saved price and follows real prices afterwards. No real money moves.", ""),
    ("Tracking and testing", "rules", "Take profit and stop loss",
     "Rules that close a pretend position automatically: sell after a set gain, cut after a set loss, or close it when the time limit or expiry is near. The exact numbers are shown under Today.", ""),
    ("Tracking and testing", "winrate", "Win rate",
     "Out of the positions that have already closed, the share that ended with a profit. Open positions are not counted.", ""),
    ("Tracking and testing", "portfolio", "Radar Top 10 portfolio",
     "A pretend portfolio that holds the ten highest-scoring stocks in equal parts and rebalances at the start of each month. It is compared with the same money in SPY, a fund that tracks the whole US market.", ""),
    ("Tracking and testing", "scoreboard", "Scoreboard",
     "Asks whether the star ranks actually worked: for each star level, how much did those stocks gain or lose compared with SPY after 1, 3, 6 and 12 months?",
     "It fills in slowly, one monthly snapshot at a time. Give it 12 or more months before trusting it."),
    ("Tracking and testing", "backtest", "Backtest",
     "A replay of the idea on past prices: each month buy the 20 stocks with the best momentum and trend, then hold for a month.",
     "It uses today's list of stocks, so firms that failed in the past are missing and results look better than real life would have. Treat it as a sanity check, not proof."),
    ("Tracking and testing", "spy", "SPY",
     "A fund that tracks the S&P 500. It is the yardstick: a strategy is only interesting if it beats just owning SPY.", ""),
] + paper.GLOSSARY
G = {k: (lab, short, more) for _, k, lab, short, more in GLOSSARY}


def term(key, text=None):
    """A dotted-underline word that opens its plain-English definition when clicked."""
    return f"<span class='term' role='button' tabindex='0' data-t='{key}'>{e(text or G[key][0])}</span>"


# --------------------------------------------------------------------------- small formatters
def _minus(s):
    return s.replace("-", "−")


def pct(x, d=1, sign=True, tone=True):
    if x is None or pd.isna(x):
        return "<span class='muted'>–</span>"
    v = x * 100
    if round(v, d) == 0:
        return f"<span>{0:.{d}f}%</span>"
    cls = ("pos" if v > 0 else "neg") if tone else ""
    txt = f"{v:+.{d}f}%" if sign else f"{v:.{d}f}%"
    return f"<span class='{cls}'>{_minus(txt)}</span>"


def money(x):
    if round(x) == 0:
        return "<span>$0</span>"
    cls = "pos" if x > 0 else "neg"
    return f"<span class='{cls}'>{'+' if x > 0 else '−'}${abs(x):,.0f}</span>"


def nice_date(s, weekday=False):
    try:
        d = dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return str(s)
    return f"{d:%a} " * weekday + f"{d:%b} {d.day}, {d.year}"


def nice_stamp(s):
    s = str(s)
    return f"{nice_date(s)} at {s[11:16]}" if len(s) >= 16 else s


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def stars(n):
    n = int(n)
    return f"<span class='stars' role='img' aria-label='{n} of 5 stars'><b>{'★' * n}</b>{'★' * (5 - n)}</span>"


def score_pill(v):
    hue = max(0, min(130, v * 1.3))
    return f"<span class='pill' style='--h:{hue:.0f}'>{v:.0f}</span>"


def line_chart(series, labels, fmt="{:,.0f}"):
    """series: list of (x_label, a, b). Two lines; the end values are labelled."""
    if len(series) < 2:
        return ("<div class='empty'><b>The chart needs a few more days.</b>"
                "<span>It draws itself once there are at least two daily results.</span></div>")
    W, H, L, R, T, B = 900, 270, 56, 74, 16, 30
    vals = [v for _, a, b in series for v in (a, b)]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.1 or 1
    lo, hi = lo - pad, hi + pad
    X = lambda i: L + (W - L - R) * i / (len(series) - 1)
    Y = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    grid = ""
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        grid += (f"<line x1='{L}' x2='{W - R}' y1='{Y(v):.1f}' y2='{Y(v):.1f}' class='grid'/>"
                 f"<text x='{L - 8}' y='{Y(v) + 4:.1f}' class='ax' text-anchor='end'>{fmt.format(v)}</text>")
    body = ""
    for k, cls in ((2, "s2"), (1, "s1")):
        pts = " ".join(f"{X(i):.1f},{Y(s[k]):.1f}" for i, s in enumerate(series))
        body += (f"<polyline points='{pts}' class='ln {cls}'/><circle cx='{X(len(series) - 1):.1f}' cy='{Y(series[-1][k]):.1f}' r='4.5' class='dot {cls}'/>"
                 f"<text x='{W - R + 10}' y='{Y(series[-1][k]) + 4:.1f}' class='end {cls}'>{fmt.format(series[-1][k])}</text>")
    xl = (f"<text x='{L}' y='{H - 8}' class='ax'>{e(str(series[0][0]))}</text>"
          f"<text x='{W - R}' y='{H - 8}' class='ax' text-anchor='end'>{e(str(series[-1][0]))}</text>")
    leg = (f"<span><i class='sw s1'></i>{e(labels[0])}</span><span><i class='sw s2'></i>{e(labels[1])}</span>")
    return (f"<figure class='chart'><svg viewBox='0 0 {W} {H}' role='img' aria-label='{e(labels[0])} compared with {e(labels[1])}'>"
            f"{grid}{body}{xl}</svg><figcaption class='legend'>{leg}</figcaption></figure>")


def tbl(head, rows, cls=""):
    return f"<div class='scroll'><table class='{cls}'><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>"


def section(title, lead, body, sid=""):
    return (f"<section class='block'{f' id={sid!r}' if sid else ''}><div class='bh'><h2>{title}</h2><p class='lead'>{lead}</p></div>{body}</section>")


# --------------------------------------------------------------------------- the radar tables
FACTORS = ("momentum", "trend", "quality", "growth", "value", "risk")


def radar_table(rad, rows, pos, uid):
    th = lambda label, key=None, sort=None, num=True, cls="": (
        f"<th{f' class={cls!r}' if cls else ''}{f' data-sort={sort!r}' if sort else ''}{' data-num' if (sort and num) else ''}>"
        f"{term(key, label) if key else e(label)}</th>")
    head = (th("#", sort="rank") + th("Stock", sort="name", num=False, cls="l") + th("Price", sort="price") + th("Rank", "stars", sort="score") +
            th("Score", "score", sort="score") + th("1 yr", "ret1y", sort="ret") + th("vs MA200", "ma200", sort="ma") +
            th("From high", "fromhigh", sort="dd") + th("Fwd P/E", "fpe", sort="pe") + th("Rev growth", "revgrowth", sort="rg") +
            th("ROE", "roe", sort="roe") + th("Strengths", "profile", cls="l"))
    body = ""
    for t in rows:
        if t not in rad.index:
            continue
        r = rad.loc[t]
        fpe, roe = r.get("forwardPE"), r.get("returnOnEquity")
        bars = "".join(f"<i style='height:{max(r[c], 0.06) * 100:.0f}%' title='{c.capitalize()} {r[c] * 100:.0f} of 100'></i>" for c in FACTORS)
        nm = str(r.get("shortName") or "")
        isw = " <span class='wl' title='On your watchlist'>★</span>" if t in WATCH_SET else ""
        sv = lambda v: "" if v is None or pd.isna(v) else f"{float(v):.6g}"
        body += (f"<tr data-q='{e((t + ' ' + nm + ' ' + str(r.get('sector') or '')).lower())}'>"
                 f"<td data-v='{pos[t]}' class='dim'>{pos[t]}</td>"
                 f"<td data-v='{e(t)}' class='l stock'><b>{e(t)}</b>{isw}<span class='nm'>{e(nm)}</span><span class='sec'>{e(str(r.get('sector') or ''))}</span></td>"
                 f"<td data-v='{sv(r.price)}'>{r.price:,.2f}</td><td data-v='{r.score:.2f}'>{stars(r.stars)}</td><td data-v='{r.score:.2f}'>{score_pill(r.score)}</td>"
                 f"<td data-v='{sv(r.ret_1y)}'>{pct(r.ret_1y, 0)}</td><td data-v='{sv(r.dist200)}'>{pct(r.dist200, 0)}</td>"
                 f"<td data-v='{sv(r.dd)}'>{pct(r.dd, 0, tone=False)}</td>"
                 f"<td data-v='{sv(fpe)}'>{'–' if fpe is None or pd.isna(fpe) else f'{fpe:.1f}'}</td>"
                 f"<td data-v='{sv(r.get('revenueGrowth'))}'>{pct(r.get('revenueGrowth'), 0)}</td>"
                 f"<td data-v='{sv(roe)}'>{pct(roe, 0, False, False) if pd.notna(roe) else '–'}</td>"
                 f"<td class='l'><span class='bars'>{bars}</span></td></tr>")
    return tbl(head, body, f"radar sortable' id='{uid}")


WATCH_SET = set()


# --------------------------------------------------------------------------- page assembly
def build(con, cfg, rad, px, plays, leap_list, day, mine=None):
    global WATCH_SET
    os.makedirs(OUT, exist_ok=True)
    bench = cfg.get("benchmark", "SPY")
    WATCH_SET = set(cfg.get("watchlist", []))
    pos = {t: i + 1 for i, t in enumerate(rad.index)}
    tp, sl = cfg.get("daily_take_profit", .5) * 100, cfg.get("daily_stop_loss", .5) * 100
    hold_days = cfg.get("daily_max_hold_days", 14)

    # ---- today's option ideas
    def play_card(p):
        call = p["right"] == "call"
        verb = "above" if call else "below"
        facts = [("Cost per contract", f"${p['cost']:,}", "cost", "most you can lose"),
                 ("Strike", f"${p['strike']:,g}", "strike", "price in the contract"),
                 ("Expires", nice_date(p["expiry"]), "expiry", f"in {p['days']} days"),
                 ("Breakeven", f"${p['breakeven']:,.2f}", "breakeven", "needs " + _minus("%+.1f%%" % (p["move_needed"] * 100)) + " from today")]
        fx = "".join(f"<div><dt>{term(k, a)}</dt><dd>{b}</dd><small>{c}</small></div>" for a, b, k, c in facts)
        more = "".join(f"<tr><th>{term(k, a)}</th><td>{b}</td></tr>" for a, b, k in (
            ("Option price (per share)", f"${p['mid']:.2f}", "option"), ("Delta", f"{p['delta']:+.2f}", "delta"),
            ("IV", f"{p['iv'] * 100:.0f}%", "iv"), ("Open interest", f"{p['oi']:,}", "oi"), ("Spread", f"{p['spread_pct']}%", "spread")))
        already = "<p class='note'>Already being tracked from an earlier day.</p>" if p.get("already") else ""
        return (f"<article class='play {'up' if call else 'down'}'><header><h3>{e(p['ticker'])}</h3>"
                f"<span class='dir'>{term('call' if call else 'put', 'Call: bet on a rise' if call else 'Put: bet on a fall')}</span></header>"
                f"<p class='plain'>Pays off if {e(p['ticker'])} finishes <b>{verb} ${p['breakeven']:,.2f}</b> by <b>{nice_date(p['expiry'])}</b>.</p>"
                f"<dl class='facts'>{fx}</dl><p class='why'>{e(p['reason'])}</p>{already}"
                f"<div class='acts'><button type='button' class='rh-pill sm trade' data-c='{e(p['contract'])}'>Trade this</button></div>"
                f"<details><summary>More contract details</summary><table class='kv'>{more}</table></details></article>")

    if plays:
        plays_html = f"<div class='plays'>{''.join(play_card(p) for p in plays)}</div>"
    else:
        plays_html = ("<div class='empty'><b>No short-term setups today.</b>"
                      "<span>Nothing matched the entry rules, or the contracts were too thinly traded. That is normal. Check back after the next close.</span></div>")
    rules = (f"Each idea is tracked with these {term('rules', 'rules')}: take profit at +{tp:.0f}%, stop loss at −{sl:.0f}%, "
             f"or close after {hold_days} days or when 7 days remain to expiry. The entry price is the midpoint price when the idea appeared "
             f"and it is {term('locked', 'locked')} from then on.")

    # ---- long-dated ideas (LEAPs)
    lrows, lcount = "", 0
    for L in sorted(leap_list, key=lambda x: (-x["score"], -x["target"])):
        cheap = L["delta"] < 0.65
        chip = f"<span class='chip {'warn' if cheap else 'calm'}'>{'Cheaper, riskier' if cheap else 'Stock replacement'}</span>"
        wl = " <span class='wl' title='On your watchlist'>★</span>" if L.get("watch") else ""
        lrows += (f"<tr{' class=more-row' if lcount >= 12 else ''}><td class='l'><b>{e(L['ticker'])}</b>{wl}</td><td>{score_pill(L['score'])}</td><td class='l'>{chip}</td>"
                  f"<td>${L['underlying']:,.2f}</td><td>{nice_date(L['expiry'])}</td><td>${L['strike']:,g}</td><td>${L['cost']:,}</td>"
                  f"<td>${L['breakeven']:,.2f}</td><td>{pct(L['move_needed'])}</td><td>{L['delta']:.2f}</td><td>{L['leverage']}×</td>"
                  f"<td>{L['extrinsic_pct_yr']:.1f}%</td><td>{L['iv'] * 100:.0f}%</td><td>{L['spread_pct']}%</td><td><button type='button' class='rh-pill sm trade' data-c='{e(L['contract'])}'>Trade</button></td></tr>")
        lcount += 1
    lhead = ("<th class='l'>Stock</th><th>" + term("score", "Score") + "</th><th class='l'>" + term("style") + "</th><th>Stock price</th><th>" +
             term("expiry", "Expires") + "</th><th>" + term("strike") + "</th><th>" + term("cost", "Cost per contract") + "</th><th>" +
             term("breakeven") + "</th><th>" + term("move") + "</th><th>" + term("delta") + "</th><th>" + term("leverage") + "</th><th>" +
             term("timepremium", "Time premium/yr") + "</th><th>" + term("iv", "IV") + "</th><th>" + term("spread") + "</th><th></th>")
    more_btn = (f"<button type='button' class='btn ghost showall' data-target='leaps' data-n='{lcount}'>Show all {lcount} options</button>" if lcount > 12 else "")
    leap_html = (f"<div class='collapsed' id='leaps-wrap'>{tbl(lhead, lrows, 'leaps')}{more_btn}</div>" if lrows else
                 "<div class='empty'><b>No long-dated options available.</b><span>The options data could not be fetched today. It will retry on the next run.</span></div>")

    # ---- my positions
    def ideas_table(kind, limit=40):
        rows = con.execute("""SELECT date,ticker,side,strike,expiry,entry,COALESCE(exit_price,last),status,exit_reason,qty,reason
                              FROM ideas WHERE kind=? ORDER BY date DESC, id DESC LIMIT ?""", (kind, limit)).fetchall()
        if not rows:
            return "<div class='empty'><b>No positions yet.</b><span>New ideas appear here the day they are issued and are followed until they close.</span></div>"
        b = ""
        for d, t, side, k, ex, en, now, st, why, q, rs in rows:
            ch = (now / en - 1) if en else 0
            status = "<span class='chip calm'>Open</span>" if st == "open" else f"<span class='chip'>{e(why or 'Closed')}</span>"
            b += (f"<tr><td class='l'>{nice_date(d)}</td><td class='l'><b>{e(t)}</b> {'call' if side == 'call' else 'put'} ${k:,g}</td>"
                  f"<td>{nice_date(ex)}</td><td>{q:g}</td><td>${en:.2f}</td><td>${now:.2f}</td><td>{pct(ch, 0)}</td>"
                  f"<td>{money((now - en) * 100 * q)}</td><td class='l'>{status}</td></tr>")
        h = ("<th class='l'>Opened</th><th class='l'>Position</th><th>Expires</th><th>Qty</th><th>Paid</th><th>Now</th><th>Change</th>"
             "<th>Profit or loss</th><th class='l'>Status</th>")
        return tbl(h, b, "ideas")

    def stat_tile(kind, label):
        s = track.idea_stats(con, kind)
        if not s:
            return ""
        win = f"{s['win']:.0f}% of closed positions won" if s["win"] is not None else "No positions closed yet"
        return (f"<div class='tile'><span class='k'>{label}</span><b class='v'>{money(s['pl'])}</b>"
                f"<span class='sub'>{plural(s['n'], 'position')}, {s['open']} open. {win}.</span>"
                f"<span class='sub'>Invested ${s['cost']:,.0f}, return " + _minus("%+.1f%%" % s["ret"]) + ".</span></div>")

    sd, sl_ = track.idea_stats(con, "daily"), track.idea_stats(con, "leap")
    tiles = "".join(x for x in (stat_tile("daily", "Short-term option wallet"),
                                stat_tile("leap", f"LEAP wallet (${cfg.get('leap_monthly_budget', 2000):,} a month)")) if x)
    if not tiles:
        tiles = "<div class='empty'><b>The wallets are empty.</b><span>They fill as ideas are issued.</span></div>"
    open_n = sum(s["open"] for s in (sd, sl_) if s)
    total_pl = sum(s["pl"] for s in (sd, sl_) if s)

    # ---- performance
    pr = con.execute("SELECT date, value, bench FROM portfolio WHERE name='radar_top' AND value IS NOT NULL AND bench IS NOT NULL ORDER BY date").fetchall()
    topn = cfg.get("portfolio_top_n", 10)
    if pr:
        hold = json.loads(con.execute("SELECT holdings FROM portfolio WHERE name='radar_top' ORDER BY date DESC LIMIT 1").fetchone()[0])
        r1, r2 = pr[-1][1] / pr[0][1] - 1, pr[-1][2] / pr[0][2] - 1
        port_html = (f"<div class='tiles two'><div class='tile'><span class='k'>Radar Top {topn}</span><b class='v'>${pr[-1][1]:,.0f}</b>"
                     f"<span class='sub'>{pct(r1)} since {nice_date(pr[0][0])}</span></div>"
                     f"<div class='tile'><span class='k'>{e(bench)}, same starting money</span><b class='v'>${pr[-1][2]:,.0f}</b>"
                     f"<span class='sub'>{pct(r2)}</span></div></div>"
                     f"<p class='note'>Currently holding {e(', '.join(hold))}. Rebalanced at the start of each month.</p>"
                     + line_chart([(nice_date(d), v, b) for d, v, b in pr], (f"Radar Top {topn}", bench), "${:,.0f}"))
    else:
        port_html = "<div class='empty'><b>No history yet.</b><span>The portfolio starts tracking from the next run.</span></div>"

    sb, nsnap = track.pick_scoreboard(con, px, bench)
    sb_rows = ""
    for h, g in sb.items():
        cells = ""
        for s in (5, 4, 3, 2, 1):
            if not g[s]:
                cells += "<td class='na'>–</td>"
                continue
            v = g[s][0]
            tone = "pos" if v > 0 else ("neg" if v < 0 else "")
            cells += f"<td class='heat {tone}'><b>{_minus(f'{v:+.1f}%')}</b><small>{g[s][1]:.0f}% beat it, {g[s][2]} stocks</small></td>"
        sb_rows += f"<tr><th class='l'>After {e(str(h))}</th>{cells}</tr>"
    sb_html = (tbl("<th class='l'>Time since picked</th>" + "".join(f"<th>{n} star{'s' * (n > 1)}</th>" for n in (5, 4, 3, 2, 1)), sb_rows, "score") +
               f"<p class='note'>Each cell is the average gain or loss <b>versus {e(bench)}</b> for stocks at that rank, measured from the snapshot at the start of each month "
               f"({plural(nsnap, 'snapshot')} so far). Green means those stocks beat the market. It fills in slowly and needs 12 or more months to be trustworthy.</p>")

    bt = track.backtest_price_only(px, bench)
    bt_html = ""
    if bt:
        yrs = len(bt) / 12
        cagr = bt[-1][1] ** (1 / yrs) - 1 if yrs else 0
        bc = bt[-1][2] ** (1 / yrs) - 1 if yrs else 0
        bt_html = (f"<div class='tiles two'><div class='tile'><span class='k'>Top 20 by momentum and trend</span><b class='v'>{pct(bt[-1][1] - 1, 0)}</b>"
                   f"<span class='sub'>{pct(cagr)} a year</span></div><div class='tile'><span class='k'>{e(bench)}</span><b class='v'>{pct(bt[-1][2] - 1, 0)}</b>"
                   f"<span class='sub'>{pct(bc)} a year</span></div></div>"
                   + line_chart([(m, a * 100, b * 100) for m, a, b in bt], ("Top 20 (starts at 100)", bench), "{:,.0f}")
                   + "<p class='note'>Price only: 12-1 month momentum plus above the 200-day line, bought at the start of each month and held for one month. "
                     "It uses today's list of stocks, so past losers that dropped out of the index are missing and the result is flattered. For reference only, not proof.</p>")
    else:
        bt_html = "<div class='empty'><b>Not enough price history for a backtest.</b></div>"

    # ---- radar tables
    top = list(rad.index[: cfg.get("radar_show", 40)])
    watch = [t for t in cfg.get("watchlist", []) if t in rad.index]
    best = rad.iloc[0]
    n_scored = len(rad)

    # ---- hero
    top5 = ", ".join(rad.index[:5])
    play_line = (f"{plural(len(plays), 'short-term option idea')} qualified today" if plays else "No short-term option setups qualified today")
    lead = (f"{n_scored:,} stocks were scored after the {nice_date(day, True)} close. The five highest are {e(top5)}. "
            f"{play_line}, and {plural(open_n, 'tracked position')} {'is' if open_n == 1 else 'are'} open.")
    if pr and len(pr) > 1:
        port_tile = (f"<div class='tile'><span class='k'>Radar Top {topn} vs {e(bench)}</span><b class='v'>{pct(r1)}</b>"
                     f"<span class='sub'>{e(bench)} is {pct(r2)} over the same days</span></div>")
    else:
        port_tile = (f"<div class='tile'><span class='k'>Radar Top {topn} vs {e(bench)}</span><b class='v muted'>Collecting data</b>"
                     f"<span class='sub'>Comparison starts after a few runs</span></div>")
    hero_tiles = (f"<div class='tile'><span class='k'>Highest score</span><b class='v'>{e(rad.index[0])} <span class='pill' style='--h:{min(130, best.score * 1.3):.0f}'>{best.score:.0f}</span></b>"
                  f"<span class='sub'>{e(str(best.get('shortName') or ''))}</span></div>"
                  f"<div class='tile'><span class='k'>Option ideas today</span><b class='v'>{len(plays)}</b><span class='sub'>{plural(len(leap_list), 'long-dated option')} on the LEAP list</span></div>"
                  f"<div class='tile'><span class='k'>Open positions</span><b class='v'>{open_n}</b><span class='sub'>Pretend profit or loss {money(total_pl)}</span></div>"
                  + port_tile)

    # ---- guide (glossary drawer)
    groups = {}
    for grp, k, lab, short, more in GLOSSARY:
        groups.setdefault(grp, []).append((k, lab, short, more))
    gl = ""
    for grp, items in groups.items():
        gl += f"<h3>{e(grp)}</h3><dl class='gl'>"
        for k, lab, short, more in items:
            gl += (f"<div id='g-{k}' class='ent' data-s='{e((lab + ' ' + short + ' ' + more).lower())}'><dt>{e(lab)}</dt>"
                   f"<dd>{e(short)}{f' <span class=more>{e(more)}</span>' if more else ''}</dd></div>")
        gl += "</dl>"
    glossary_json = json.dumps({k: [lab, short] for _, k, lab, short, _m in GLOSSARY}, ensure_ascii=False).replace("</", "<\\/")

    tabs = (("today", "Today"), ("trade", "Paper trading"), ("auto", "Auto trader"), ("mine", "My list"), ("mtrade", "My trader"), ("radar", "Radar"), ("performance", "Performance"), ("positions", "Track record"))
    nav = "".join(f"<button type='button' class='tab' role='tab' data-tab='{k}' aria-controls='p-{k}'>{v}</button>" for k, v in tabs)

    p_today = (section("Short-term option ideas", "Bets that play out over the next few weeks. Each card says what has to happen for it to pay off.", plays_html) +
               f"<p class='note'>{rules}</p>" +
               section("Long-dated option ideas (LEAPs)",
                       "For the highest-scoring stocks plus your watchlist. These expire a year or more away, so they have time to work. "
                       f"Each stock shows two choices, the {term('delta', 'delta')} 0.75 pick and the cheaper 0.50 pick.", leap_html) +
               f"<p class='note'>Star icon = on your watchlist. Time premium per year is the part of the price that is not real value today. Lower is better.</p>")
    p_pos = (section("How the pretend wallets are doing", "Nothing here uses real money. Each idea is opened at its saved price and followed with real prices.", f"<div class='tiles two'>{tiles}</div>") +
             section("Short-term option tracking", "Every short-term idea since the radar started, newest first.", ideas_table("daily")) +
             section("LEAP wallet", "Buys the two best LEAP ideas at the start of each month.", ideas_table("leap")))
    p_radar = section(
        "Long-term radar",
        f"Every stock in the S&amp;P 500 and Nasdaq-100, ranked by {term('score', 'score')}. Click a column heading to sort, or search by name, ticker or sector.",
        "<div class='tools'><div class='seg' role='group' aria-label='Which stocks'>"
        f"<button type='button' class='on' data-view='top'>Top {len(top)}</button><button type='button' data-view='watch'>My watchlist ({len(watch)})</button></div>"
        "<input id='q' type='search' placeholder='Search a name, ticker or sector' aria-label='Search stocks'><span id='count' class='muted'></span></div>"
        f"<div id='v-top'>{radar_table(rad, top, pos, 't-top')}</div><div id='v-watch' hidden>{radar_table(rad, watch, pos, 't-watch')}</div>"
        f"<p class='note'>The score ranks each stock against all {n_scored:,} others on {term('momentum', 'momentum')} (25%), {term('trend', 'trend')} (15%), "
        f"{term('quality', 'quality')} (20%), {term('growth', 'growth')} (20%), {term('value', 'value')} (10%) and {term('risk', 'risk')} (10%). "
        f"The {term('profile', 'strengths bars')} show those six in that order.</p>")
    p_perf = (section("Radar Top 10 portfolio", f"What would have happened if you held the ten top-ranked stocks, compared with just holding {term('spy', bench)}.", port_html) +
              section("Do the star ranks work?", "The honest test: did higher-ranked stocks actually beat the market afterwards?", sb_html) +
              section("Backtest on past prices", "A replay of a simple version of the idea on history.", bt_html))
    p_auto = autotrade.render(con, cfg, day, dict(e=e, pct=pct, money=money, nice_date=nice_date, tbl=tbl,
                                                  section=section, line_chart=line_chart))
    mine = mine or dict(rad_all=rad, custom=[], px_cols=set())
    hh = dict(e=e, pct=pct, money=money, nice_date=nice_date, tbl=tbl, section=section, line_chart=line_chart,
              score_pill=score_pill, stars=stars)
    p_mine = mylist.render(con, cfg, mine["rad_all"], mine["custom"], mine["px_cols"], hh, autotrade.my_setups)
    p_mtrade = autotrade.render(con, cfg, day, hh, ac=autotrade.MINE)
    p_trade = ("<div id='rh-root'><p class='rh-empty'>Loading the paper account. This needs JavaScript turned on.</p></div>")
    panels = "".join(f"<section class='panel' id='p-{k}' role='tabpanel' data-panel='{k}'>{c}</section>"
                     for k, c in (("today", p_today), ("trade", p_trade), ("auto", p_auto), ("mine", p_mine), ("mtrade", p_mtrade), ("radar", p_radar), ("performance", p_perf), ("positions", p_pos)))
    pdata = json.dumps(paper.build_data(con, day, plays, leap_list), separators=(",", ":")).replace("</", "<\\/")

    page = (TEMPLATE.replace("__CSS__", CSS + paper.CSS).replace("__JS__", JS).replace("__PJS__", paper.JS).replace("__PDATA__", pdata).replace("__GLOSS__", glossary_json)
            .replace("__LEAD__", lead).replace("__DAY__", e(nice_date(day, True))).replace("__UPDATED__", e(nice_stamp(sdb.now_str())))
            .replace("__TILES__", hero_tiles).replace("__NAV__", nav).replace("__PANELS__", panels).replace("__GUIDE__", gl))
    path = os.path.join(OUT, "latest.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path


# --------------------------------------------------------------------------- template, styles, behaviour
TEMPLATE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stock Radar</title><meta name="color-scheme" content="light dark">
<script>document.documentElement.classList.add('js');try{var t=localStorage.getItem('sr-theme');if(t)document.documentElement.setAttribute('data-theme',t)}catch(_){}</script>
<style>__CSS__</style></head><body>
<a class="skip" href="#main">Skip to content</a>
<header class="top"><div class="wrap bar">
  <div class="brand"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12 12 L19 7" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="12" cy="12" r="2" fill="currentColor"/></svg><span>Stock Radar</span></div>
  <div class="bar-r"><button type="button" class="btn ghost" id="theme" aria-label="Switch between light and dark">Theme</button><button type="button" class="btn" id="open-guide" aria-haspopup="dialog">Help</button></div>
</div></header>
<main id="main" class="wrap">
  <section class="hero" id="hero"><div class="hero-l">
    <h1>Today's read</h1><p class="when">__DAY__. Updated __UPDATED__.</p>
    <p class="briefing">__LEAD__</p>
    <p class="hint">Words with a dotted underline are clickable. Tap one for a plain-English explanation, or open <button type="button" class="linkish" data-open-guide>Help</button> for the full glossary.</p>
  </div><div class="tiles hero-t">__TILES__</div></section>
  <p class="warn">This is a personal research tool, not investment advice. Options can lose 100% of the money put in. Every idea is saved at the price it had when it appeared and tracked against real prices afterwards, so check the Performance tab before trusting any signal.</p>
  <nav class="tabs" role="tablist" aria-label="Sections">__NAV__</nav>
  __PANELS__
</main>
<footer class="wrap foot">Data from Yahoo Finance, refreshed every weekday after the US market close. Prices may be delayed or wrong, so verify before acting on anything.</footer>

<button type="button" class="fab" id="fab" aria-haspopup="dialog" aria-label="Open help"><span aria-hidden="true">?</span></button>
<div id="pop" class="pop" role="dialog" aria-label="Definition" hidden></div>
<div id="scrim" class="scrim" hidden></div>
<aside id="guide" class="guide" role="dialog" aria-modal="true" aria-labelledby="gt" hidden>
  <div class="gh"><h2 id="gt">Help and glossary</h2><button type="button" class="btn ghost" id="close-guide" aria-label="Close help">Close</button></div>
  <div class="gb">
    <div class="start"><h3>How to use this page</h3><ol>
      <li><b>Today</b> shows the short-term option ideas that qualified at the last close, and a list of long-dated ones.</li>
      <li><b>Paper trading</b> is a practice account that looks like Robinhood. Set your own starting cash, buy and sell the ideas, and test different methods in the Strategy lab.</li>
      <li><b>Radar</b> ranks about 500 large US stocks. Sort, search, and use the stars for a quick shortlist.</li>
      <li><b>Auto trader</b> is a pretend account that trades the radar's best short-term setups by itself, with fixed exit rules, so you can watch how a hands-off method does.</li>
      <li><b>My list</b> is where you add your own stocks. Each one gets the radar score and a plain-English read.</li>
      <li><b>My trader</b> is a second pretend account like the Auto trader, but it trades only the stocks on your list.</li>
      <li><b>Performance</b> answers the honest question: do the rankings actually beat just owning the market?</li>
      <li><b>Track record</b> follows every idea the radar itself issued, with fixed pretend money, so you can see whether they worked.</li></ol>
      <p class="note">Nothing here places a trade or touches real money. The page only reports, and you decide what to do with it.</p></div>
    <input id="gq" type="search" placeholder="Search the glossary, for example delta" aria-label="Search the glossary">
    <p id="gnone" class="muted" hidden>Nothing matches that. Try a shorter word.</p>
    <div id="gl">__GUIDE__</div>
  </div>
</aside>
<script>var GL=__GLOSS__;var PD=__PDATA__;</script><script>__JS__</script><script>__PJS__</script></body></html>"""

CSS = """
:root{--bg:#f4f6f8;--panel:#fff;--ink:#17212c;--muted:#5b6978;--line:#dce2e9;--soft:#eef2f6;--acc:#2354d4;--acc-ink:#fff;--pos:#12775a;--neg:#b3261e;--warn:#8a5300;--warnbg:#fff4de;
--c1:#2354d4;--c2:#8b97a5;--ph:55%;--pl:90%;--pt:26%;--shadow:0 12px 40px rgba(20,30,45,.18);
--serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;--sans:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
:root[data-theme=dark]{--bg:#0d1218;--panel:#151c24;--ink:#e7ecf1;--muted:#97a4b2;--line:#27323d;--soft:#1b242d;--acc:#78a0ff;--acc-ink:#0b1220;--pos:#4cc38a;--neg:#ff7d74;--warn:#f0b35a;--warnbg:#2a2113;
--c1:#78a0ff;--c2:#8795a4;--pl:22%;--pt:76%;--shadow:0 12px 40px rgba(0,0,0,.55)}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#0d1218;--panel:#151c24;--ink:#e7ecf1;--muted:#97a4b2;--line:#27323d;--soft:#1b242d;--acc:#78a0ff;--acc-ink:#0b1220;--pos:#4cc38a;--neg:#ff7d74;--warn:#f0b35a;--warnbg:#2a2113;
--c1:#78a0ff;--c2:#8795a4;--pl:22%;--pt:76%;--shadow:0 12px 40px rgba(0,0,0,.55)}}
*{box-sizing:border-box}html{scroll-behavior:smooth}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 var(--sans);font-variant-numeric:tabular-nums;-webkit-text-size-adjust:100%}
.wrap{max-width:1180px;margin:0 auto;padding:0 20px}
.skip{position:absolute;left:-999px;top:8px;background:var(--acc);color:var(--acc-ink);padding:8px 12px;border-radius:6px;z-index:100}.skip:focus{left:8px}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px;border-radius:4px}
h1,h2,h3{font-family:var(--serif);font-weight:600;letter-spacing:-.01em;margin:0}
.muted{color:var(--muted)}.pos{color:var(--pos)}.neg{color:var(--neg)}.l{text-align:left}
.top{position:sticky;top:0;z-index:30;background:color-mix(in srgb,var(--bg) 88%,transparent);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
.bar{display:flex;align-items:center;justify-content:space-between;height:56px}.bar-r{display:flex;gap:8px}
.brand{display:flex;align-items:center;gap:10px;font-family:var(--serif);font-size:19px;font-weight:600}.brand svg{color:var(--acc)}
.btn{font:inherit;font-size:14px;font-weight:600;padding:7px 14px;border-radius:8px;border:1px solid var(--acc);background:var(--acc);color:var(--acc-ink);cursor:pointer}
.btn.ghost{background:transparent;color:var(--ink);border-color:var(--line)}.btn:hover{filter:brightness(1.06)}.btn.ghost:hover{background:var(--soft)}
.linkish{font:inherit;color:var(--acc);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline}
.hero{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:28px;padding:34px 0 18px;align-items:start}
.hero h1{font-size:34px;line-height:1.15}.when{margin:6px 0 14px;color:var(--muted)}
.briefing{font-family:var(--serif);font-size:21px;line-height:1.45;margin:0 0 14px;max-width:34em}
.hint{margin:0;color:var(--muted);font-size:14px;max-width:44em}
.tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.tiles.two{margin-bottom:12px}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:3px}
.tile .k{color:var(--muted);font-size:13.5px}.tile .v{font-family:var(--serif);font-size:28px;line-height:1.2;font-weight:600}.tile .sub{color:var(--muted);font-size:13px}
.warn{background:var(--warnbg);color:var(--warn);border:1px solid color-mix(in srgb,var(--warn) 35%,transparent);border-radius:8px;padding:10px 14px;font-size:13.5px;margin:10px 0 22px}
.tabs{display:flex;gap:2px;border-bottom:1px solid var(--line);position:sticky;top:56px;z-index:20;background:var(--bg);overflow-x:auto}
.tab{font:inherit;font-weight:600;color:var(--muted);background:none;border:0;border-bottom:3px solid transparent;padding:12px 16px;cursor:pointer;white-space:nowrap}
.tab:hover{color:var(--ink)}.tab[aria-selected=true]{color:var(--ink);border-bottom-color:var(--acc)}
.js .panel{display:none}.js .panel.on{display:block}.panel{padding-top:8px}
.block{margin:28px 0}.bh{margin-bottom:12px}.bh h2{font-size:23px}.lead{margin:4px 0 0;color:var(--muted);max-width:50em}
.note{color:var(--muted);font-size:13.5px;max-width:56em;margin:10px 0}
.empty{background:var(--panel);border:1px dashed var(--line);border-radius:12px;padding:20px;display:flex;flex-direction:column;gap:4px}.empty span{color:var(--muted)}
.term{border-bottom:1.5px dotted var(--acc);cursor:help;white-space:nowrap}.term:hover{background:color-mix(in srgb,var(--acc) 12%,transparent)}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:9px 12px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--line)}th.l,td.l{text-align:left}
thead th{position:sticky;top:0;background:var(--soft);font-weight:600;font-size:13px;color:var(--muted);vertical-align:bottom}
tbody tr:last-child td,tbody tr:last-child th{border-bottom:0}tbody tr:hover{background:color-mix(in srgb,var(--acc) 5%,transparent)}
.dim{color:var(--muted)}
.sortable th[data-sort]{cursor:pointer;user-select:none}.sortable th[data-sort]::after{content:" ↕";opacity:.35;font-size:11px}
.sortable th[aria-sort=ascending]::after{content:" ↑";opacity:1;color:var(--acc)}.sortable th[aria-sort=descending]::after{content:" ↓";opacity:1;color:var(--acc)}
td.stock{white-space:normal;min-width:190px;line-height:1.3}td.stock b{font-size:15px}.stock .nm{display:block;font-size:13px;color:var(--ink)}.stock .sec{display:block;font-size:12px;color:var(--muted)}
.wl{color:#d49a00;font-size:13px}
.stars{letter-spacing:1px;font-size:13px;color:var(--line);white-space:nowrap}.stars b{color:#d49a00;font-weight:400}
.pill{display:inline-block;min-width:34px;text-align:center;padding:1px 8px;border-radius:999px;font-weight:700;background:hsl(var(--h) var(--ph) var(--pl));color:hsl(var(--h) 60% var(--pt))}
:root[data-theme=dark] .pill{--ph:40%}@media(prefers-color-scheme:dark){:root:not([data-theme=light]) .pill{--ph:40%}}
.bars{display:inline-flex;gap:3px;align-items:flex-end;height:24px}.bars i{display:block;width:7px;background:var(--acc);opacity:.75;border-radius:2px 2px 0 0;min-height:2px}
.chip{display:inline-block;padding:1px 10px;border-radius:999px;font-size:12.5px;font-weight:600;background:var(--soft);color:var(--muted)}
.chip.calm{background:color-mix(in srgb,var(--pos) 14%,transparent);color:var(--pos)}.chip.warn{background:var(--warnbg);color:var(--warn)}
.tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:9px;overflow:hidden;background:var(--panel)}
.seg button{font:inherit;font-weight:600;border:0;background:none;color:var(--muted);padding:8px 14px;cursor:pointer}.seg button.on{background:var(--acc);color:var(--acc-ink)}
#q,#gq{font:inherit;padding:8px 12px;border:1px solid var(--line);border-radius:9px;background:var(--panel);color:var(--ink);min-width:240px;flex:1;max-width:340px}
.plays{display:grid;grid-template-columns:repeat(auto-fill,minmax(310px,1fr));gap:14px}
.play{background:var(--panel);border:1px solid var(--line);border-left:5px solid var(--pos);border-radius:12px;padding:16px;display:flex;flex-direction:column;gap:10px}
.play.down{border-left-color:var(--neg)}.play header{display:flex;justify-content:space-between;align-items:baseline;gap:10px}.play h3{font-size:24px}
.dir{font-weight:600;font-size:14px;color:var(--pos)}.play.down .dir{color:var(--neg)}
.plain{margin:0;font-size:15.5px}.why{margin:0;color:var(--muted);font-size:13.5px;padding-top:8px;border-top:1px solid var(--line)}
.facts{display:grid;grid-template-columns:1fr 1fr;gap:10px 14px;margin:0}.facts div{display:flex;flex-direction:column}
.facts dt{font-size:13px;color:var(--muted)}.facts dd{margin:0;font-size:18px;font-weight:650}.facts small{font-size:12px;color:var(--muted)}
details summary{cursor:pointer;color:var(--acc);font-weight:600;font-size:13.5px}.kv{margin-top:8px;font-size:13.5px}.kv th{text-align:left;color:var(--muted);font-weight:500;padding:5px 0}.kv td{padding:5px 0}
.heat b{display:block}.heat small{color:var(--muted);font-size:11.5px}.heat.pos{background:color-mix(in srgb,var(--pos) 11%,transparent)}.heat.neg{background:color-mix(in srgb,var(--neg) 11%,transparent)}.na{color:var(--muted)}
.chart{margin:12px 0 0;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:12px 12px 8px}.chart svg{width:100%;height:auto;display:block}
.grid{stroke:var(--line);stroke-width:1}.ax{fill:var(--muted);font-size:12px}.ln{fill:none;stroke-width:2.4;stroke-linejoin:round;stroke-linecap:round}
.s1{stroke:var(--c1)}.s2{stroke:var(--c2)}.dot.s1{fill:var(--c1);stroke:none}.dot.s2{fill:var(--c2);stroke:none}.end{font-size:13px;font-weight:700}.end.s1{fill:var(--c1);stroke:none}.end.s2{fill:var(--c2);stroke:none}
.legend{display:flex;gap:18px;font-size:13px;color:var(--muted);padding:4px 6px}.sw{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle;background:var(--c1)}.sw.s2{background:var(--c2)}
.js .collapsed .more-row{display:none}.showall{margin:10px 0 0}
body:not([data-tab=today]) #hero{display:none}body:not([data-tab=today]) .panel{padding-top:18px}
.leaps td:first-child,.leaps th:first-child,.ideas td:first-child,.ideas th:first-child{position:sticky;left:0;background:var(--panel);z-index:1}
.leaps thead th:first-child,.ideas thead th:first-child{background:var(--soft);z-index:2}
.radar td:nth-child(2),.radar th:nth-child(2){position:sticky;left:0;background:var(--panel);z-index:1}.radar thead th:nth-child(2){background:var(--soft);z-index:2}
@media(min-width:900px){.leaps td:first-child,.leaps th:first-child,.ideas td:first-child,.ideas th:first-child,.radar td:nth-child(2),.radar th:nth-child(2){position:static}}
.foot{color:var(--muted);font-size:12.5px;padding:26px 20px 90px}
.fab{position:fixed;right:20px;bottom:20px;width:52px;height:52px;border-radius:50%;border:0;background:var(--acc);color:var(--acc-ink);font:700 24px var(--serif);cursor:pointer;box-shadow:var(--shadow);z-index:40}
.pop{position:fixed;z-index:60;width:min(320px,calc(100vw - 24px));background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px;box-shadow:var(--shadow)}
.pop b{font-family:var(--serif);font-size:17px}.pop p{margin:6px 0 10px;font-size:14px}.pop button{font:inherit;font-size:13.5px;font-weight:600;color:var(--acc);background:none;border:0;padding:0;cursor:pointer}
.scrim{position:fixed;inset:0;background:rgba(10,15,22,.45);z-index:70}
.guide{position:fixed;top:0;right:0;bottom:0;width:min(460px,100vw);background:var(--bg);border-left:1px solid var(--line);z-index:80;display:flex;flex-direction:column;box-shadow:var(--shadow)}
.guide[hidden],.scrim[hidden],.pop[hidden]{display:none}
.gh{display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid var(--line)}.gh h2{font-size:21px}
.gb{overflow-y:auto;padding:16px 18px 40px}.gb h3{font-size:17px;margin:22px 0 6px}.start{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:6px 16px 12px}.start h3{margin-top:10px}.start ol{padding-left:20px;margin:6px 0}.start li{margin:6px 0}
.gl{margin:0}.ent{padding:10px 0;border-bottom:1px solid var(--line)}.ent dt{font-weight:650}.ent dd{margin:2px 0 0;color:var(--muted);font-size:14px}.more{display:block;margin-top:4px;font-size:13px}
.ent.flash{background:color-mix(in srgb,var(--acc) 14%,transparent);border-radius:8px;padding-left:8px}
.ent[hidden]{display:none}#gq{max-width:none;width:100%;margin:16px 0 4px}
@media(max-width:820px){.hero{grid-template-columns:1fr;gap:18px;padding-top:22px}.hero h1{font-size:28px}.briefing{font-size:19px}.tile .v{font-size:24px}}
@media(max-width:520px){.wrap{padding:0 14px}.tiles{gap:8px}.tab{padding:11px 12px}.plays{grid-template-columns:1fr}.fab{right:14px;bottom:14px}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*{transition:none!important;animation:none!important}}
"""

JS = r"""
(function(){
var d=document,root=d.documentElement,$=function(s,c){return(c||d).querySelector(s)},$$=function(s,c){return Array.prototype.slice.call((c||d).querySelectorAll(s))};
/* theme */
function dark(){var t=root.getAttribute('data-theme');return t?t==='dark':window.matchMedia('(prefers-color-scheme: dark)').matches}
$('#theme').addEventListener('click',function(){var n=dark()?'light':'dark';root.setAttribute('data-theme',n);try{localStorage.setItem('sr-theme',n)}catch(_){}});
/* tabs */
var tabs=$$('.tab'),panels=$$('.panel');
function show(k,push){if(!$('#p-'+k))k='today';d.body.setAttribute('data-tab',k);tabs.forEach(function(t){var on=t.dataset.tab===k;t.setAttribute('aria-selected',on);t.tabIndex=on?0:-1});panels.forEach(function(p){p.classList.toggle('on',p.dataset.panel===k)});if(push){try{history.replaceState(null,'','#'+k)}catch(_){}}}
tabs.forEach(function(t){t.addEventListener('click',function(){show(t.dataset.tab,true);closePop()})});
show((location.hash||'#today').slice(1));
window.addEventListener('hashchange',function(){show(location.hash.slice(1))});
$$('.showall').forEach(function(b){b.addEventListener('click',function(){var w=b.closest('.collapsed');if(w){w.classList.remove('collapsed');b.remove()}})});
/* popover */
var pop=$('#pop'),popFor=null;
function closePop(){pop.hidden=true;popFor=null}
function openTerm(el){var g=GL[el.dataset.t];if(!g)return;if(popFor===el){closePop();return}
pop.textContent='';var b=d.createElement('b');b.textContent=g[0];var p=d.createElement('p');p.textContent=g[1];var m=d.createElement('button');m.type='button';m.textContent='Open in the glossary';m.addEventListener('click',function(){var k=el.dataset.t;closePop();openGuide(k)});
pop.appendChild(b);pop.appendChild(p);pop.appendChild(m);pop.hidden=false;popFor=el;
var r=el.getBoundingClientRect(),w=pop.offsetWidth,h=pop.offsetHeight,x=Math.min(Math.max(12,r.left),innerWidth-w-12),y=r.bottom+8;if(y+h>innerHeight-12)y=Math.max(12,r.top-h-8);pop.style.left=x+'px';pop.style.top=y+'px'}
d.addEventListener('click',function(ev){var t=ev.target.closest('.term');if(t){ev.stopPropagation();openTerm(t);return}if(!ev.target.closest('#pop'))closePop()});
d.addEventListener('keydown',function(ev){var t=ev.target.closest&&ev.target.closest('.term');if(t&&(ev.key==='Enter'||ev.key===' ')){ev.preventDefault();openTerm(t)}if(ev.key==='Escape'){closePop();closeGuide()}});
window.addEventListener('scroll',closePop,{passive:true});
/* guide */
var guide=$('#guide'),scrim=$('#scrim'),lastFocus=null;
function openGuide(key){lastFocus=d.activeElement;guide.hidden=false;scrim.hidden=false;$('#gq').value='';filter('');$('#close-guide').focus();if(key){var el=$('#g-'+key);if(el){el.scrollIntoView({block:'center'});el.classList.add('flash');setTimeout(function(){el.classList.remove('flash')},1800)}}}
function closeGuide(){if(guide.hidden)return;guide.hidden=true;scrim.hidden=true;if(lastFocus&&lastFocus.focus)lastFocus.focus()}
['open-guide','fab'].forEach(function(i){$('#'+i).addEventListener('click',function(){openGuide()})});
$$('[data-open-guide]').forEach(function(b){b.addEventListener('click',function(){openGuide()})});
$('#close-guide').addEventListener('click',closeGuide);scrim.addEventListener('click',closeGuide);
function filter(q){q=q.trim().toLowerCase();var n=0;$$('.ent').forEach(function(e){var ok=!q||e.dataset.s.indexOf(q)>-1;e.hidden=!ok;if(ok)n++});$$('#gl h3').forEach(function(h){var s=h.nextElementSibling,any=s&&$$('.ent:not([hidden])',s).length>0;h.hidden=!any;if(s)s.hidden=!any});$('#gnone').hidden=n>0}
$('#gq').addEventListener('input',function(){filter(this.value)});
/* radar: view toggle, search, sort */
var views={top:$('#v-top'),watch:$('#v-watch')},cur='top';
function visTable(){return $('table',views[cur])}
function count(){var t=visTable();if(!t)return;var rows=$$('tbody tr',t),n=rows.filter(function(r){return !r.hidden}).length;$('#count').textContent=n+' of '+rows.length+' shown'}
function applyQ(){var q=$('#q').value.trim().toLowerCase();$$('tbody tr',visTable()).forEach(function(r){r.hidden=q&&r.dataset.q.indexOf(q)<0});count()}
$$('.seg button').forEach(function(b){b.addEventListener('click',function(){cur=b.dataset.view;$$('.seg button').forEach(function(x){x.classList.toggle('on',x===b)});views.top.hidden=cur!=='top';views.watch.hidden=cur!=='watch';applyQ()})});
$('#q').addEventListener('input',applyQ);
$$('table.sortable').forEach(function(t){var ths=$$('thead th',t);ths.forEach(function(th,i){if(!th.dataset.sort)return;th.tabIndex=0;
function go(){var asc=th.getAttribute('aria-sort')!=='ascending';ths.forEach(function(x){x.removeAttribute('aria-sort')});th.setAttribute('aria-sort',asc?'ascending':'descending');
var num=th.hasAttribute('data-num'),body=$('tbody',t),rows=$$('tr',body);
rows.sort(function(a,b){var x=a.children[i].dataset.v,y=b.children[i].dataset.v;if(num){x=x===''?null:parseFloat(x);y=y===''?null:parseFloat(y);if(x===null&&y===null)return 0;if(x===null)return 1;if(y===null)return -1;return asc?x-y:y-x}return asc?x.localeCompare(y):y.localeCompare(x)});
rows.forEach(function(r){body.appendChild(r)})}
th.addEventListener('click',function(ev){if(ev.target.closest('.term'))return;go()});th.addEventListener('keydown',function(ev){if(ev.key==='Enter'&&!ev.target.closest('.term'))go()})})});
count();
})();
"""
