"""Auto trader: an automatic paper account that trades the radar's best short-dated option setups.

Every weekday run:
  1. mark each open position and close it if an exit rule fires,
  2. rank today's setups by estimated chance of finishing in profit and open up to 5 new positions.
Prices are the daily mid price of each contract. A buy pays half the bid/ask spread, a sell gives it up.
"""
import datetime as dt
import logging
import math

import leaps
import signals

log = logging.getLogger("radar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, open_date TEXT, ticker TEXT, contract TEXT,
  right TEXT, expiry TEXT, strike REAL, qty INTEGER, entry REAL, underlying REAL, pop REAL, reason TEXT,
  status TEXT DEFAULT 'open', last REAL, last_date TEXT, peak REAL, miss INTEGER DEFAULT 0,
  close_date TEXT, exit REAL, exit_reason TEXT, pl REAL, UNIQUE(open_date, contract));
CREATE TABLE IF NOT EXISTS auto_equity (date TEXT PRIMARY KEY, cash REAL, positions REAL, equity REAL, bench REAL,
  n_open INTEGER);
"""

DEFAULTS = dict(
    auto_start_cash=10000,        # pretend dollars at the start
    auto_new_per_day=5,           # most new positions opened in one day
    auto_max_open=10,             # most positions held at once
    auto_pct_per_trade=0.10,      # share of the account put into one position
    auto_min_days=10,             # contracts must expire in 10 to 30 days
    auto_max_days=30,
    auto_target_delta=0.55,       # a bit in the money: costs more, but finishes in profit more often
    auto_min_oi=200,
    auto_max_spread=8,            # percent
    auto_take_profit=0.60,
    auto_stop_loss=0.40,
    auto_lock_at=0.30,            # after a +30% peak, sell if it falls back to the entry price
    auto_max_hold_days=12,
    auto_exit_days_before_expiry=3,
)


def K(cfg, key):
    return cfg.get(key, DEFAULTS[key])


def init(con):
    con.executescript(SCHEMA)
    con.commit()


def _N(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def chance_of_profit(S, breakeven, iv, days, right, r=0.04):
    """Chance the stock ends past the breakeven at expiry (lognormal, no skill assumed)."""
    T = max(days, 1) / 365
    z = (math.log(breakeven / S) - (r - iv * iv / 2) * T) / (iv * math.sqrt(T))
    return 1 - _N(z) if right == "call" else _N(z)


def _fill(mid, spread_pct, side):
    half = (spread_pct or 0) / 200
    return mid * (1 + half) if side == "buy" else mid * (1 - half)


def _mark(prov, cache, tr, S, day):
    """(mid, spread%) for an open trade today; (None, None) if the contract cannot be found."""
    key = (tr["ticker"], tr["expiry"], tr["right"])
    if key not in cache:
        try:
            cache[key] = prov.chain(*key)
        except Exception as ex:
            log.warning("auto: chain %s failed: %s", key, ex)
            cache[key] = None
    ch = cache[key]
    if ch is None:
        return None, None
    row = ch[ch.contractSymbol == tr["contract"]]
    if row.empty:
        return None, None
    return leaps.mid_price(row.iloc[0].to_dict())


def run(con, prov, rad, px, cfg, day):
    """Run one day of the auto trader. Safe to call twice for the same day."""
    init(con)
    if con.execute("SELECT 1 FROM auto_equity WHERE date=?", (day,)).fetchone():
        return
    today = dt.date.fromisoformat(day)
    bench = cfg.get("benchmark", "SPY")
    bpx = float(px[bench].dropna().iloc[-1])
    last = con.execute("SELECT date, cash, equity, bench FROM auto_equity ORDER BY date DESC LIMIT 1").fetchone()
    if last and last[0] > day:
        return
    cash = last[1] if last else float(K(cfg, "auto_start_cash"))
    import sdb
    if not last:
        sdb.meta_set(con, "auto_start_day", day)
        sdb.meta_set(con, "auto_bench_shares", K(cfg, "auto_start_cash") / bpx)
    bshares = float(sdb.meta_get(con, "auto_bench_shares", K(cfg, "auto_start_cash") / bpx))

    # ---- 1. mark open positions and apply the exit rules
    cache, closed = {}, 0
    cols = [c[1] for c in con.execute("PRAGMA table_info(auto_trades)")]
    for row in con.execute("SELECT * FROM auto_trades WHERE status='open'").fetchall():
        tr = dict(zip(cols, row))
        S = float(px[tr["ticker"]].dropna().iloc[-1]) if tr["ticker"] in px.columns else tr["underlying"]
        dte = (dt.date.fromisoformat(tr["expiry"]) - today).days
        held = (today - dt.date.fromisoformat(tr["open_date"])).days
        spread = None
        if dte <= 0:  # expired: worth its intrinsic value
            mid = max(S - tr["strike"], 0) if tr["right"] == "call" else max(tr["strike"] - S, 0)
        else:
            mid, spread = _mark(prov, cache, tr, S, day)
            if mid is None:
                tr["miss"] += 1
                mid = tr["last"]
        peak = max(tr["peak"] or 0, mid)
        ret = mid / tr["entry"] - 1
        why = None
        if dte <= 0:
            why = "Expired"
        elif dte <= K(cfg, "auto_exit_days_before_expiry"):
            why = "Closed before expiry"
        elif ret >= K(cfg, "auto_take_profit"):
            why = "Take profit"
        elif ret <= -K(cfg, "auto_stop_loss"):
            why = "Stop loss"
        elif peak / tr["entry"] - 1 >= K(cfg, "auto_lock_at") and mid <= tr["entry"]:
            why = "Gave back the gain (breakeven stop)"
        elif held >= K(cfg, "auto_max_hold_days"):
            why = "Time stop"
        elif tr["miss"] >= 3:
            why = "No price found"
        if why:
            fill = mid if dte <= 0 else _fill(mid, spread if spread is not None else 0, "sell")
            pl = (fill - tr["entry"]) * 100 * tr["qty"]
            cash += fill * 100 * tr["qty"]
            con.execute("""UPDATE auto_trades SET status='closed', close_date=?, exit=?, exit_reason=?, pl=?, last=?,
                           last_date=?, peak=?, miss=? WHERE id=?""",
                        (day, fill, why, pl, mid, day, peak, tr["miss"], tr["id"]))
            closed += 1
        else:
            con.execute("UPDATE auto_trades SET last=?, last_date=?, peak=?, miss=? WHERE id=?",
                        (mid, day, peak, tr["miss"], tr["id"]))

    # ---- 2. open today's new positions
    n_open = con.execute("SELECT COUNT(*) FROM auto_trades WHERE status='open'").fetchone()[0]
    held_t = {r[0] for r in con.execute("SELECT ticker FROM auto_trades WHERE status='open'")}
    pos_value = sum(r[0] * 100 * r[1] for r in con.execute("SELECT last, qty FROM auto_trades WHERE status='open'"))
    equity = cash + pos_value
    cands = []
    setups = signals.daily_setups(rad, 10)
    # pullback setups come first; if fewer than the daily quota qualify, top-scoring stocks in an uptrend fill the gap
    extra = rad[(rad.dist200 > 0) & (rad.mom_6 > 0) & ~rad.index.isin(list(setups.index))].head(12).copy()
    extra["right"] = "call"
    extra["reason"] = [f"Radar score {x.score:.0f}, in an uptrend (+{x.mom_6 * 100:.0f}% over 6 months)" for x in extra.itertuples()]
    pool = list(setups.iterrows())
    for t, s in pool + ([] if len(setups) >= K(cfg, "auto_new_per_day") * 2 else list(extra.iterrows())):
        if t in held_t:
            continue
        try:
            c = leaps.pick_contract(prov, t, float(s.price), today, s.right, K(cfg, "auto_min_days"),
                                    K(cfg, "auto_max_days"), K(cfg, "auto_target_delta"),
                                    cfg.get("risk_free_rate", 0.04), K(cfg, "auto_min_oi"), K(cfg, "auto_max_spread"),
                                    "nearest")
        except Exception as ex:
            log.warning("auto: %s failed: %s", t, ex)
            c = None
        if not c:
            continue
        entry = _fill(c["mid"], c["spread_pct"], "buy")
        be = c["strike"] + entry if s.right == "call" else c["strike"] - entry
        pop = chance_of_profit(float(s.price), be, c["iv"], c["days"], s.right, cfg.get("risk_free_rate", 0.04))
        cands.append((pop, t, s, c, entry, be))
    cands.sort(key=lambda x: -x[0])
    opened = 0
    for pop, t, s, c, entry, be in cands:
        if opened >= K(cfg, "auto_new_per_day") or n_open >= K(cfg, "auto_max_open"):
            break
        budget = min(cash, equity * K(cfg, "auto_pct_per_trade"))
        qty = int(budget // (entry * 100))
        if qty < 1:
            continue
        move = be / float(s.price) - 1
        note = (f"{s.reason}. Estimated {pop * 100:.0f}% chance to finish in profit; "
                f"needs {'+' if move > 0 else '−'}{abs(move) * 100:.1f}% from today by {c['expiry']}.")
        try:
            con.execute("""INSERT INTO auto_trades(open_date,ticker,contract,right,expiry,strike,qty,entry,underlying,pop,
                           reason,last,last_date,peak) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (day, t, c["contract"], s.right, c["expiry"], c["strike"], qty, entry, float(s.price), pop,
                         note, c["mid"], day, c["mid"]))
        except Exception:  # same contract opened earlier today
            continue
        cash -= entry * 100 * qty
        equity -= (entry - c["mid"]) * 100 * qty  # the spread you pay on the way in
        n_open += 1
        opened += 1

    pos_value = sum(r[0] * 100 * r[1] for r in con.execute("SELECT last, qty FROM auto_trades WHERE status='open'"))
    con.execute("INSERT OR REPLACE INTO auto_equity VALUES(?,?,?,?,?,?)",
                (day, cash, pos_value, cash + pos_value, bshares * bpx, n_open))
    con.commit()
    log.info("auto trader %s: %d opened, %d closed, %d open, equity %.0f", day, opened, closed, n_open, cash + pos_value)


# ------------------------------------------------------------------------------------------------ report page
def _setup(t):
    r = t["reason"]
    return "Downtrend bounce" if r.startswith("Downtrend") else "Uptrend pullback" if r.startswith("Uptrend") else "Top radar score"


def _label(t):
    return f"{t['ticker']} ${t['strike']:g} {'Call' if t['right'] == 'call' else 'Put'}"


def render(con, cfg, day, h):
    """HTML for the Auto trader tab. h = helper functions from report.py."""
    init(con)
    e, pct, money, nice = h["e"], h["pct"], h["money"], h["nice_date"]
    start_cash = float(K(cfg, "auto_start_cash"))
    cols = [c[1] for c in con.execute("PRAGMA table_info(auto_trades)")]
    trades = [dict(zip(cols, r)) for r in con.execute("SELECT * FROM auto_trades ORDER BY open_date DESC, id DESC")]
    eq = con.execute("SELECT date, cash, positions, equity, bench, n_open FROM auto_equity ORDER BY date").fetchall()
    rules = (f"<div class='note'><b>The rules it follows.</b> Each weekday it opens up to {K(cfg, 'auto_new_per_day')} new "
             f"positions (never more than {K(cfg, 'auto_max_open')} open at once), about {K(cfg, 'auto_pct_per_trade') * 100:.0f}% "
             f"of the account in each. It only looks at contracts that expire in {K(cfg, 'auto_min_days')} to {K(cfg, 'auto_max_days')} days, "
             f"are liquid, and have a spread under {K(cfg, 'auto_max_spread')}%, and it picks the ones with the best estimated chance of "
             f"finishing in profit. It sells at <b>+{K(cfg, 'auto_take_profit') * 100:.0f}%</b> (take profit), "
             f"<b>−{K(cfg, 'auto_stop_loss') * 100:.0f}%</b> (stop loss), back at its entry price after a "
             f"+{K(cfg, 'auto_lock_at') * 100:.0f}% peak, after {K(cfg, 'auto_max_hold_days')} days, or {K(cfg, 'auto_exit_days_before_expiry')} days "
             f"before expiry. Buys pay half the bid/ask spread and sells give up half. Prices are once-a-day mid prices, so real "
             f"trading would do a bit worse. It is an experiment for reference, not advice.</div>")
    if not eq:
        return h["section"]("Auto trader", f"Starts with ${start_cash:,.0f} of pretend money and trades the radar's best short-term setups by itself.",
                            "<div class='empty'><b>It starts on the next run.</b><span>The first trades appear after the next weekday update.</span></div>" + rules)
    d0, d1 = eq[0], eq[-1]
    ret = d1[3] / start_cash - 1
    bret = d1[4] / eq[0][4] - 1
    closed = [t for t in trades if t["status"] == "closed"]
    openp = [t for t in trades if t["status"] == "open"]
    wins = [t for t in closed if t["pl"] > 0]
    open_pl = sum((t["last"] - t["entry"]) * 100 * t["qty"] for t in openp)
    real_pl = sum(t["pl"] for t in closed)
    win_txt = f"{len(wins)} of {len(closed)} closed trades won ({len(wins) / len(closed) * 100:.0f}%)" if closed else "No trades closed yet"
    tiles = (f"<div class='tiles'>"
             f"<div class='tile'><span class='k'>Account value</span><b class='v'>${d1[3]:,.0f}</b>"
             f"<span class='sub'>{pct(ret)} since {nice(d0[0])}, from ${start_cash:,.0f}</span></div>"
             f"<div class='tile'><span class='k'>{e(cfg.get('benchmark', 'SPY'))} over the same days</span><b class='v'>{pct(bret)}</b>"
             f"<span class='sub'>${start_cash * (1 + bret):,.0f} if you had just bought the index</span></div>"
             f"<div class='tile'><span class='k'>Locked-in profit and loss</span><b class='v'>{money(real_pl)}</b>"
             f"<span class='sub'>{win_txt}</span></div>"
             f"<div class='tile'><span class='k'>Open positions</span><b class='v'>{len(openp)}</b>"
             f"<span class='sub'>{money(open_pl)} on paper. Cash left: ${d1[1]:,.0f}</span></div></div>")
    chart = h["line_chart"]([(nice(d), eqv, b) for d, _, _, eqv, b, _ in eq], ("Auto trader", cfg.get("benchmark", "SPY")), "${:,.0f}")

    def tick(t):
        up = t["entry"] * (1 + K(cfg, "auto_take_profit"))
        dn = t["entry"] * (1 - K(cfg, "auto_stop_loss"))
        return up, dn

    rows = ""
    for t in openp:
        pl = (t["last"] - t["entry"]) * 100 * t["qty"]
        up, dn = tick(t)
        rows += (f"<tr><td class='l' title='{e(t['reason'])}'><b>{e(_label(t))}</b><div class='muted'>{e(_setup(t))}</div></td>"
                 f"<td class='l'>{nice(t['open_date'])}</td><td>{nice(t['expiry'])}</td><td>{t['qty']}</td>"
                 f"<td>${t['entry']:.2f}</td><td>${t['last']:.2f}</td><td>{pct(t['last'] / t['entry'] - 1)}</td><td>{money(pl)}</td>"
                 f"<td>{t['pop'] * 100:.0f}%</td><td class='l muted'>sell at ${up:.2f} or ${dn:.2f}</td></tr>")
    open_html = (h["tbl"]("<th class='l'>Position</th><th class='l'>Opened</th><th>Expires</th><th>Contracts</th><th>Paid</th><th>Now</th>"
                          "<th>Change</th><th>P/L</th><th>Win chance</th><th class='l'>Exit plan</th>", rows)
                 if rows else "<div class='empty'><b>Nothing open right now.</b><span>New positions appear when a setup qualifies.</span></div>")
    rows = ""
    for t in closed[:60]:
        rows += (f"<tr><td class='l'><b>{e(_label(t))}</b></td><td class='l'>{nice(t['open_date'])}</td><td class='l'>{nice(t['close_date'])}</td><td>{t['qty']}</td>"
                 f"<td>${t['entry']:.2f}</td><td>${t['exit']:.2f}</td><td>{pct(t['exit'] / t['entry'] - 1)}</td>"
                 f"<td>{money(t['pl'])}</td><td class='l'>{e(t['exit_reason'])}</td></tr>")
    closed_html = (h["tbl"]("<th class='l'>Position</th><th class='l'>Opened</th><th class='l'>Closed</th><th>Contracts</th><th>Paid</th><th>Sold</th>"
                            "<th>Change</th><th>P/L</th><th class='l'>Why it sold</th>", rows)
                   if rows else "<div class='empty'><b>No closed trades yet.</b><span>Trades close when an exit rule fires.</span></div>")
    today_new = [t for t in trades if t["open_date"] == d1[0]]
    new_html = ""
    if today_new:
        new_html = "<ul class='plain'>" + "".join(
            f"<li><b>{e(_label(t))}</b>, {t['qty']} contract{'s' if t['qty'] != 1 else ''} at ${t['entry']:.2f} "
            f"(${t['entry'] * 100 * t['qty']:,.0f}). {e(t['reason'])}</li>" for t in today_new) + "</ul>"
    sec = h["section"]
    return (sec("Auto trader", f"Starts with ${start_cash:,.0f} of pretend money and trades the radar's best short-term setups by itself. "
                f"Last updated {nice(d1[0])}.", tiles + chart + rules)
            + (sec("Opened on the latest run", "The picks with the best estimated chance of finishing in profit.", new_html) if new_html else "")
            + sec("Open positions", "What it holds now and when it plans to sell.", open_html)
            + sec("Closed trades", "Every sale with the reason, newest first.", closed_html))
