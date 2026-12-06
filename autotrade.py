"""Auto trader: an automatic paper account that trades the radar's best short-dated option setups.

Every weekday run:
  1. mark each open position and close it if an exit rule fires,
  2. rank today's setups by estimated chance of finishing in profit and open up to 5 new positions.
Prices are the daily mid price of each contract. A buy pays half the bid/ask spread, a sell gives it up.
"""
import datetime as dt
import logging
import math
import re

import pandas as pd

import leaps
import signals

log = logging.getLogger("radar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_trades (id INTEGER PRIMARY KEY AUTOINCREMENT, open_date TEXT, ticker TEXT, contract TEXT,
  right TEXT, expiry TEXT, strike REAL, qty INTEGER, entry REAL, underlying REAL, pop REAL, reason TEXT,
  status TEXT DEFAULT 'open', last REAL, last_date TEXT, peak REAL, miss INTEGER DEFAULT 0,
  close_date TEXT, exit REAL, exit_reason TEXT, pl REAL, UNIQUE(open_date, contract));
CREATE TABLE IF NOT EXISTS auto_marks (trade_id INTEGER, date TEXT, mid REAL, PRIMARY KEY(trade_id, date));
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


class Acct:
    """One paper account. The default one trades the whole radar; MINE trades only the stocks on the user's own list."""

    def __init__(self, name, prefix, pre, title, lead, rules_extra, empty, defaults):
        self.name, self.prefix, self.pre = name, prefix, pre
        self.title, self.lead, self.rules_extra, self.empty, self.defaults = title, lead, rules_extra, empty, defaults

    def q(self, sql):
        if self.prefix == "auto":
            return sql
        return sql.replace("auto_trades", f"{self.prefix}_trades").replace("auto_equity", f"{self.prefix}_equity") \
                  .replace("auto_marks", f"{self.prefix}_marks")


AUTO = Acct("auto", "auto", "at", "Auto trader",
            "trades the radar's best short-term setups by itself", "",
            "<div class='empty'><b>It starts on the next run.</b><span>The first trades appear after the next weekday update.</span></div>", {})
MINE = Acct("mine", "my", "mt", "My trader",
            "trades only the stocks on your list, using three kinds of setups",
            "On your stocks it looks for three kinds of setups: pullbacks inside an uptrend (calls), bounces inside a downtrend (puts), "
            "and strong uptrends sitting near their 52-week high (calls). It then buys whichever contracts have the best estimated chance of "
            "finishing in profit. ",
            "<div class='empty'><b>Nothing to trade yet.</b><span>Add stocks on the My list tab. Trading starts on the first weekday update after "
            "the list is saved.</span></div>",
            dict(auto_new_per_day=3, auto_max_open=8))
_CUR = AUTO


def _use(ac):
    global _CUR
    _CUR = ac


def K(cfg, key):
    ac = _CUR
    if ac.prefix != "auto" and f"{ac.prefix}_{key[5:]}" in cfg:
        return cfg[f"{ac.prefix}_{key[5:]}"]
    if key in ac.defaults:
        return ac.defaults[key]
    return cfg.get(key, DEFAULTS[key]) if ac.prefix == "auto" else DEFAULTS[key]


class _C:
    """Connection wrapper: sends this account's queries to its own tables."""

    def __init__(self, con, ac):
        self._c, self._ac = con, ac

    def execute(self, sql, *a):
        return self._c.execute(self._ac.q(sql), *a)

    def executescript(self, sql):
        return self._c.executescript(self._ac.q(sql))

    def __getattr__(self, n):
        return getattr(self._c, n)


def my_setups(rad):
    """The three setups used on the user's own list: uptrend pullbacks, downtrend bounces, and strong uptrends near their highs."""
    base = signals.daily_setups(rad, 10)
    r = rad
    mom = r[(r.dist200 > 0) & (r.golden == 1) & (r.mom_6 > 0.10) & (r.dd > -0.10) & r.rsi.between(52, 72)
            & r.dist_ema20.between(0, 0.06) & (r.score >= 50)].copy()
    mom = mom[~mom.index.isin(base.index)]
    mom["right"], mom["strength"] = "call", mom.mom_6
    mom["reason"] = [f"Strong uptrend near its 52-week high (+{x.mom_6 * 100:.0f}% over 6 months), RSI {x.rsi:.0f}"
                     for x in mom.itertuples()]
    return pd.concat([base, mom.nlargest(10, "strength")]) if len(mom) else base


def init(con):
    con.executescript(SCHEMA)
    # trades opened before price history was kept: their one known price is the opening day's
    con.execute("""INSERT OR IGNORE INTO auto_marks SELECT id, open_date, last FROM auto_trades
                   WHERE last_date = open_date AND last IS NOT NULL
                   AND id NOT IN (SELECT trade_id FROM auto_marks)""")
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


def run(con, prov, rad, px, cfg, day, ac=None):
    """Run one day of the auto trader. Safe to call twice for the same day."""
    ac = ac or AUTO
    _use(ac)
    con = _C(con, ac)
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
        sdb.meta_set(con, ac.prefix + "_start_day", day)
        sdb.meta_set(con, ac.prefix + "_bench_shares", K(cfg, "auto_start_cash") / bpx)
    bshares = float(sdb.meta_get(con, ac.prefix + "_bench_shares", K(cfg, "auto_start_cash") / bpx))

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
            con.execute("INSERT OR REPLACE INTO auto_marks VALUES(?,?,?)", (tr["id"], day, mid))
        else:
            con.execute("UPDATE auto_trades SET last=?, last_date=?, peak=?, miss=? WHERE id=?",
                        (mid, day, peak, tr["miss"], tr["id"]))
            con.execute("INSERT OR REPLACE INTO auto_marks VALUES(?,?,?)", (tr["id"], day, mid))

    # ---- 2. open today's new positions
    n_open = con.execute("SELECT COUNT(*) FROM auto_trades WHERE status='open'").fetchone()[0]
    held_t = {r[0] for r in con.execute("SELECT ticker FROM auto_trades WHERE status='open'")}
    pos_value = sum(r[0] * 100 * r[1] for r in con.execute("SELECT last, qty FROM auto_trades WHERE status='open'"))
    equity = cash + pos_value
    cands = []
    setups = signals.daily_setups(rad, 10) if ac is AUTO else my_setups(rad)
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
            cur = con.execute("""INSERT INTO auto_trades(open_date,ticker,contract,right,expiry,strike,qty,entry,underlying,pop,
                           reason,last,last_date,peak) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (day, t, c["contract"], s.right, c["expiry"], c["strike"], qty, entry, float(s.price), pop,
                         note, c["mid"], day, c["mid"]))
            con.execute("INSERT OR REPLACE INTO auto_marks VALUES(?,?,?)", (cur.lastrowid, day, c["mid"]))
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
    log.info(ac.title + " %s: %d opened, %d closed, %d open, equity %.0f", day, opened, closed, n_open, cash + pos_value)


# ------------------------------------------------------------------------------------------------ report page
import json


def _setup(t):
    r = t["reason"]
    return ("Downtrend bounce" if r.startswith("Downtrend") else "Uptrend pullback" if r.startswith("Uptrend")
            else "Near 52-week high" if r.startswith("Strong uptrend") else "Top radar score")


def _label(t):
    return f"{t['ticker']} ${t['strike']:g} {'Call' if t['right'] == 'call' else 'Put'}"



CSS = """
<style>
#at-root .at-new{display:flex;flex-wrap:wrap;align-items:center;gap:10px 14px;background:var(--warnbg);color:var(--ink);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin-bottom:14px}
#at-root .at-new[hidden]{display:none}
#at-root .at-new .t{flex:1 1 320px;font-size:15px}
#at-root .at-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 10px}
#at-root .at-bar .btn{padding:5px 12px}
#at-root .at-bar .btn.on{background:var(--acc);color:var(--acc-ink);border-color:var(--acc)}
#at-root .at-bar input{font:inherit;font-size:14px;padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--ink);min-width:150px}
#at-root .at-bar .n{color:var(--muted);font-size:13.5px;margin-left:auto}
#at-root .linkish{font-weight:600;text-align:left;text-decoration:none;color:var(--ink)}
#at-root .linkish:hover{color:var(--acc);text-decoration:underline}
#at-root tr.fresh td:first-child{box-shadow:inset 3px 0 0 var(--acc)}
#at-root .badge{display:inline-block;font-size:11.5px;font-weight:600;border:1px solid var(--line);border-radius:6px;padding:0 6px;margin-left:6px;background:var(--soft);color:var(--muted)}
#at-root tr.fresh .badge.new{background:var(--acc);color:var(--acc-ink);border-color:var(--acc)}
#at-root .badge.new{display:none}#at-root tr.fresh .badge.new{display:inline-block}
#at-root details.rules{margin-top:6px}#at-root details.rules summary{cursor:pointer;font-weight:600}
dialog.at-dlg{background:var(--panel);color:var(--ink);border:1px solid var(--line);border-radius:14px;padding:0;width:min(580px,94vw);max-height:90vh;box-shadow:var(--shadow)}
dialog.at-dlg::backdrop{background:rgba(0,0,0,.5)}
.at-dlg .in{padding:18px 20px 20px;overflow:auto;max-height:90vh}
.at-dlg h3{font-size:22px;margin:0 0 2px}.at-dlg h4{margin:16px 0 4px;font-size:15px}
.at-dlg .x{float:right}
.at-dlg ul{margin:4px 0;padding-left:18px}.at-dlg li{margin:3px 0}
.at-dlg .big{font-size:15.5px}
.at-dlg svg{width:100%;height:auto;display:block;margin:6px 0}
.at-dlg .ln{fill:none;stroke:var(--acc);stroke-width:2.2}.at-dlg .pt{fill:var(--acc)}
.at-dlg .ref{stroke-width:1.2;stroke-dasharray:5 4}.at-dlg text{font-size:11.5px;fill:var(--muted)}
.at-dlg table{width:100%;border-collapse:collapse;font-size:14px}.at-dlg td,.at-dlg th{padding:3px 6px;text-align:right;border-bottom:1px solid var(--line)}
.at-dlg td:first-child,.at-dlg th:first-child{text-align:left}
</style>
"""

JS = """
<script>(function(){
var R=document.getElementById('at-root');if(!R)return;
var D=JSON.parse(document.getElementById('at-data').textContent);
var KEY='sr-auto-seen',seen=null;
try{seen=localStorage.getItem(KEY)}catch(_){}
function $(s,c){return (c||R).querySelector(s)}function $$(s,c){return [].slice.call((c||R).querySelectorAll(s))}
function usd(x){return (x<0?'\\u2212':'')+'$'+Math.abs(Math.round(x)).toLocaleString('en-US')}
function nd(s){var p=s.split('-'),m=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];return m[+p[1]-1]+' '+(+p[2])+', '+p[0]}
var ban=$('#at-new');
if(!seen){try{localStorage.setItem(KEY,D.latest)}catch(_){}}
else if(seen<D.latest&&ban){
  var b=0,s=0,base=D.start;
  D.days.forEach(function(x){if(x[0]<=seen){base=x[3]}else{b+=x[1];s+=x[2]}});
  var now=D.days[D.days.length-1][3],diff=now-base;
  var parts=[];if(b)parts.push(b+' bought');if(s)parts.push(s+' sold');
  $('#at-new-t').innerHTML='<b>Since you last looked ('+nd(seen)+'):</b> '+(parts.length?parts.join(', '):'no trades')+'. Account value is now <b>'+usd(now)+'</b>, '+(Math.round(diff)===0?'unchanged':(diff>0?'up ':'down ')+usd(Math.abs(diff)))+'.';
  ban.hidden=false;
  $$('tr[data-d]').forEach(function(r){if(r.dataset.d>seen)r.classList.add('fresh')});
  $('#at-see').onclick=function(){$('#at-log').scrollIntoView({behavior:'smooth'})};
  $('#at-ok').onclick=function(){ban.hidden=true;$$('tr.fresh').forEach(function(r){r.classList.remove('fresh')});try{localStorage.setItem(KEY,D.latest)}catch(_){}};
}
/* trade log filters */
var flt='all',q=$('#at-q');
function apply(){var n=0,text=(q.value||'').trim().toLowerCase();
  $$('#at-log tr.ev').forEach(function(r){var ok=(flt==='all'||r.dataset.a===flt)&&(!text||r.dataset.q.indexOf(text)>-1);r.hidden=!ok;if(ok)n++});
  $('#at-count').textContent=n+' of '+D.events+' entries'}
$$('.at-f').forEach(function(b){b.onclick=function(){flt=b.dataset.f;$$('.at-f').forEach(function(x){x.classList.toggle('on',x===b)});apply()}});
q.oninput=apply;apply();
/* trade detail */
var dlg=document.getElementById('at-dlg');
R.addEventListener('click',function(ev){var t=ev.target.closest('[data-t]');if(!t)return;var tpl=document.getElementById('at-tpl-'+t.dataset.t);if(!tpl)return;
  dlg.innerHTML='<div class="in"><button type="button" class="btn ghost x" id="at-x">Close</button>'+tpl.innerHTML+'</div>';
  if(dlg.showModal)dlg.showModal();else dlg.setAttribute('open','')});
dlg.addEventListener('click',function(ev){if(ev.target===dlg||ev.target.id==='at-x'){dlg.close?dlg.close():dlg.removeAttribute('open')}});
})();</script>
"""


def _price_chart(t, pts, cfg):
    """Small SVG: what the contract was worth each day, with the buy price and the two sell lines."""
    up = t["entry"] * (1 + K(cfg, "auto_take_profit"))
    dn = t["entry"] * (1 - K(cfg, "auto_stop_loss"))
    vals = [v for _, v in pts] + [up, dn, t["entry"]]
    lo, hi = min(vals), max(vals)
    pad = (hi - lo) * 0.08 or 0.1
    lo, hi = lo - pad, hi + pad
    W, H, L, R, T, B = 520, 170, 8, 112, 10, 22
    n = len(pts)
    X = lambda i: L + (W - L - R) * (i / (n - 1) if n > 1 else 0.5)
    Y = lambda v: T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    svg = f"<svg viewBox='0 0 {W} {H}' role='img' aria-label='Price of the contract day by day'>"
    for v, col, txt in ((up, "var(--pos)", f"Take profit ${up:.2f}"), (t["entry"], "var(--muted)", f"Paid ${t['entry']:.2f}"),
                        (dn, "var(--neg)", f"Stop loss ${dn:.2f}")):
        svg += (f"<line x1='{L}' x2='{W - R}' y1='{Y(v):.1f}' y2='{Y(v):.1f}' class='ref' stroke='{col}'/>"
                f"<text x='{W - R + 6}' y='{Y(v) + 4:.1f}'>{txt}</text>")
    if n > 1:
        svg += "<polyline class='ln' points='" + " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(pts)) + "'/>"
    svg += "".join(f"<circle class='pt' r='3.5' cx='{X(i):.1f}' cy='{Y(v):.1f}'/>" for i, (_, v) in enumerate(pts))
    svg += f"<text x='{L}' y='{H - 6}'>{pts[0][0][5:]}</text>"
    if n > 1:
        svg += f"<text x='{W - R}' y='{H - 6}' text-anchor='end'>{pts[-1][0][5:]}</text>"
    return svg + "</svg>"


def _detail(t, pts, cfg, h):
    e, money, pct, nice = h["e"], h["money"], h["pct"], h["nice_date"]
    qty, cost = t["qty"], t["entry"] * 100 * t["qty"]
    right = t["right"]
    be = t["strike"] + t["entry"] if right == "call" else t["strike"] - t["entry"]
    up = t["entry"] * (1 + K(cfg, "auto_take_profit"))
    dn = t["entry"] * (1 - K(cfg, "auto_stop_loss"))
    latest = (dt.date.fromisoformat(t["open_date"]) + dt.timedelta(days=K(cfg, "auto_max_hold_days")))
    latest = min(latest, dt.date.fromisoformat(t["expiry"]) - dt.timedelta(days=K(cfg, "auto_exit_days_before_expiry")))
    if t["status"] == "closed":
        status = f"Sold. {money(t['pl'])} ({pct(t['exit'] / t['entry'] - 1)})"
    else:
        status = f"Open. Now worth ${t['last']:.2f} per share, {pct(t['last'] / t['entry'] - 1)} vs what it paid"
    steps = [f"<li><b>{nice(t['open_date'])}: bought</b> {qty} contract{'s' if qty != 1 else ''} at ${t['entry']:.2f} "
             f"(${cost:,.0f} in total). The stock was ${t['underlying']:,.2f}.</li>"]
    if t["status"] == "closed":
        steps.append(f"<li><b>{nice(t['close_date'])}: sold</b> at ${t['exit']:.2f} (${t['exit'] * 100 * qty:,.0f}). "
                     f"Reason: {e(t['exit_reason'])}.</li>")
    else:
        steps.append(f"<li><b>Still open.</b> It sells by itself, no later than about {nice(latest.isoformat())}.</li>")
    rows = "".join(f"<tr><td>{nice(d)}</td><td>${v:.2f}</td><td>{pct(v / t['entry'] - 1)}</td></tr>" for d, v in reversed(pts))
    return (f"<h3>{e(_label(t))}</h3><div class='muted'>Expires {nice(t['expiry'])}</div>"
            f"<p class='big'><b>{status}</b></p>"
            f"<h4>Why it was picked</h4><div>{e(t['reason'])}</div>"
            f"<h4>What happened</h4><ul>{''.join(steps)}</ul>"
            f"<h4>The plan</h4><div>Sells if the price reaches <b>${up:.2f}</b> (+{K(cfg, 'auto_take_profit') * 100:.0f}%) "
            f"or drops to <b>${dn:.2f}</b> (−{K(cfg, 'auto_stop_loss') * 100:.0f}%). "
            f"To make money at expiry the stock must finish {'above' if right == 'call' else 'below'} ${be:,.2f}.</div>"
            f"<h4>Price of the contract, day by day</h4>{_price_chart(t, pts, cfg)}"
            f"<table><thead><tr><th>Day</th><th>Worth</th><th>Change</th></tr></thead><tbody>{rows}</tbody></table>")


def render(con, cfg, day, h, ac=None):
    """HTML for the Auto trader tab. h = helper functions from report.py."""
    ac = ac or AUTO
    _use(ac)
    con = _C(con, ac)
    init(con)
    e, pct, money, nice = h["e"], h["pct"], h["money"], h["nice_date"]
    start_cash = float(K(cfg, "auto_start_cash"))
    cols = [c[1] for c in con.execute("PRAGMA table_info(auto_trades)")]
    trades = [dict(zip(cols, r)) for r in con.execute("SELECT * FROM auto_trades ORDER BY open_date DESC, id DESC")]
    eq = con.execute("SELECT date, cash, positions, equity, bench, n_open FROM auto_equity ORDER BY date").fetchall()
    rules = (f"<details class='rules'><summary>The rules it follows</summary><div class='note'>Each weekday it opens up to "
             f"{K(cfg, 'auto_new_per_day')} new positions (never more than {K(cfg, 'auto_max_open')} open at once), about "
             f"{K(cfg, 'auto_pct_per_trade') * 100:.0f}% of the account in each. {ac.rules_extra}It only looks at contracts that expire in "
             f"{K(cfg, 'auto_min_days')} to {K(cfg, 'auto_max_days')} days, are liquid, and have a spread under "
             f"{K(cfg, 'auto_max_spread')}%, and it picks the ones with the best estimated chance of finishing in profit. It sells at "
             f"<b>+{K(cfg, 'auto_take_profit') * 100:.0f}%</b> (take profit), <b>−{K(cfg, 'auto_stop_loss') * 100:.0f}%</b> (stop loss), "
             f"back at its entry price after a +{K(cfg, 'auto_lock_at') * 100:.0f}% peak, after {K(cfg, 'auto_max_hold_days')} days, or "
             f"{K(cfg, 'auto_exit_days_before_expiry')} days before expiry. Buys pay half the bid/ask spread and sells give up half. "
             f"Prices are once-a-day mid prices, so real trading would do a bit worse. It is an experiment for reference, "
             f"not advice.</div></details>")
    sec = h["section"]
    if not eq:
        return sec(ac.title, f"Starts with ${start_cash:,.0f} of pretend money and {ac.lead}.", ac.empty + rules)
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
    chart = h["line_chart"]([(nice(d), eqv, b) for d, _, _, eqv, b, _ in eq], (ac.title, cfg.get("benchmark", "SPY")), "${:,.0f}")

    # ---- price history per trade, for the detail view
    marks = {}
    for tid, d, mid in con.execute("SELECT trade_id, date, mid FROM auto_marks ORDER BY date"):
        marks.setdefault(tid, []).append((d, mid))
    for t in trades:
        pts = marks.get(t["id"]) or [(t["last_date"] or t["open_date"], t["last"] or t["entry"])]
        marks[t["id"]] = pts

    def link(t):
        return f"<button type='button' class='linkish' data-t='{t['id']}'>{e(_label(t))}</button>"

    # ---- open positions
    rows = ""
    for t in openp:
        pl = (t["last"] - t["entry"]) * 100 * t["qty"]
        up, dn = t["entry"] * (1 + K(cfg, "auto_take_profit")), t["entry"] * (1 - K(cfg, "auto_stop_loss"))
        rows += (f"<tr><td class='l'>{link(t)}<div class='muted'>{e(_setup(t))}</div></td>"
                 f"<td class='l'>{nice(t['open_date'])}</td><td>{nice(t['expiry'])}</td><td>{t['qty']}</td>"
                 f"<td>${t['entry']:.2f}</td><td>${t['last']:.2f}</td><td>{pct(t['last'] / t['entry'] - 1)}</td><td>{money(pl)}</td>"
                 f"<td class='l muted'>sell at ${up:.2f} or ${dn:.2f}</td></tr>")
    open_html = (h["tbl"]("<th class='l'>Position</th><th class='l'>Opened</th><th>Expires</th><th>Contracts</th><th>Paid</th><th>Now</th>"
                          "<th>Change</th><th>P/L</th><th class='l'>It sells at</th>", rows)
                 if rows else "<div class='empty'><b>Nothing open right now.</b><span>New positions appear when a setup qualifies.</span></div>")

    # ---- trade log: every buy and sell in order, with the cash left after each
    events = []
    for t in trades:
        events.append((t["open_date"], 1, t["id"], "buy", t))
        if t["status"] == "closed":
            events.append((t["close_date"], 0, t["id"], "sell", t))
    events.sort(key=lambda x: (x[0], x[1], x[2]))  # on one day, sales come before purchases, as in the run
    cash, log_rows = start_cash, []
    for d, _, _, kind, t in events:
        if kind == "buy":
            amt = t["entry"] * 100 * t["qty"]
            cash -= amt
            what = "<b>Bought</b>"
            why = f"{e(_setup(t))}. Estimated {t['pop'] * 100:.0f}% chance of profit."
            price, tot = t["entry"], f"−${amt:,.0f}"
        else:
            amt = t["exit"] * 100 * t["qty"]
            cash += amt
            what = "<b>Sold</b>"
            why = f"{e(t['exit_reason'])}. {money(t['pl'])} ({pct(t['exit'] / t['entry'] - 1)})"
            price, tot = t["exit"], f"+${amt:,.0f}"
        log_rows.append(f"<tr class='ev' data-a='{kind}' data-d='{d}' data-q='{e((t['ticker'] + ' ' + _label(t)).lower())}'>"
                        f"<td class='l'>{nice(d)}<span class='badge new'>New</span></td><td class='l'>{what}</td><td class='l'>{link(t)}</td>"
                        f"<td>{t['qty']}</td><td>${price:.2f}</td><td>{tot}</td><td>${cash:,.0f}</td><td class='l muted'>{why}</td></tr>")
    log_rows.reverse()
    bar = ("<div class='at-bar'><button type='button' class='btn ghost at-f on' data-f='all'>Everything</button>"
           "<button type='button' class='btn ghost at-f' data-f='buy'>Bought</button>"
           "<button type='button' class='btn ghost at-f' data-f='sell'>Sold</button>"
           "<input id='at-q' type='search' placeholder='Search a ticker' aria-label='Search a ticker'>"
           "<span class='n' id='at-count'></span></div>")
    log_html = (bar + h["tbl"]("<th class='l'>Date</th><th class='l'>What</th><th class='l'>Position</th><th>Contracts</th><th>Price</th>"
                               "<th>Money</th><th>Cash after</th><th class='l'>Why / result</th>", "".join(log_rows))
                if log_rows else "<div class='empty'><b>No trades yet.</b><span>Every buy and sell will be listed here.</span></div>")

    # ---- daily journal: one line per run
    nb, ns = {}, {}
    for t in trades:
        nb[t["open_date"]] = nb.get(t["open_date"], 0) + 1
        if t["status"] == "closed":
            ns[t["close_date"]] = ns.get(t["close_date"], 0) + 1
    jrows, prev = [], start_cash
    days = []
    for d, c, pv, eqv, b, n_open in eq:
        jrows.append(f"<tr><td class='l'>{nice(d, True)}</td><td>{nb.get(d, 0)}</td><td>{ns.get(d, 0)}</td><td>{n_open}</td>"
                     f"<td>${eqv:,.0f}</td><td>{money(eqv - prev)}</td><td>{pct(eqv / start_cash - 1)}</td>"
                     f"<td>{pct(b / eq[0][4] - 1)}</td></tr>")
        days.append([d, nb.get(d, 0), ns.get(d, 0), round(eqv, 2)])
        prev = eqv
    jrows.reverse()
    journal_html = h["tbl"]("<th class='l'>Day</th><th>Bought</th><th>Sold</th><th>Open after</th><th>Account value</th><th>Change that day</th>"
                            "<th>Total so far</th><th>" + e(cfg.get("benchmark", "SPY")) + " so far</th>", "".join(jrows[:120]))

    # ---- hidden detail pages, one per trade
    tpls = "".join(f"<template id='at-tpl-{t['id']}'>{_detail(t, marks[t['id']], cfg, h)}</template>" for t in trades)
    data = json.dumps({"latest": d1[0], "start": start_cash, "days": days, "events": len(events)}).replace("</", "<\\/")
    banner = ("<div class='at-new' id='at-new' hidden><span class='t' id='at-new-t'></span>"
              "<button type='button' class='btn ghost' id='at-see'>See the log</button>"
              "<button type='button' class='btn' id='at-ok'>Got it</button></div>")
    html = ("<div id='at-root'>" + CSS + banner
            + sec(ac.title, f"Starts with ${start_cash:,.0f} of pretend money and {ac.lead}. "
                  f"Last updated {nice(d1[0])}.", tiles + chart + rules)
            + sec("Open positions", "What it holds now and when it plans to sell. Click a name for the full story.", open_html)
            + "<div id='at-log'>" + sec("Trade log", "Every buy and sell, newest first, with the cash left after each one.", log_html) + "</div>"
            + sec("Daily journal", "One line for each day the trader ran.", journal_html)
            + tpls + f"<script type='application/json' id='at-data'>{data}</script>"
            + "<dialog id='at-dlg' class='at-dlg' aria-label='Trade details'></dialog>" + JS + "</div>")
    html = html.replace("sr-auto-seen", f"sr-{ac.name}-seen")
    return html if ac.pre == "at" else re.sub(r"(?<=[#.'\" ])at-(?=[a-z])", ac.pre + "-", html)
