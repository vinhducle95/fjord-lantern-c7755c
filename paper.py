"""Paper trading for the Stock Radar page.

Server side: remembers every option contract the page offers, marks each one every run, and hands the history to the
browser. Browser side (JS below): a Robinhood-style paper account and a strategy lab. Everything the user types is kept
in their own browser (localStorage); nothing is sent anywhere.
"""
import datetime as dt
import logging

import leaps

log = logging.getLogger("radar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS contracts (contract TEXT PRIMARY KEY, ticker TEXT, side TEXT, expiry TEXT, strike REAL,
  first_date TEXT, last_seen TEXT, delta REAL, iv REAL, score REAL, source TEXT, spread REAL);
CREATE TABLE IF NOT EXISTS cmarks (contract TEXT, date TEXT, price REAL, underlying REAL, PRIMARY KEY(contract, date));
"""


def init(con):
    con.executescript(SCHEMA)
    if not con.execute("SELECT 1 FROM contracts LIMIT 1").fetchone():  # first run: pick up the ideas tracked so far
        con.execute("""INSERT OR IGNORE INTO contracts(contract,ticker,side,expiry,strike,first_date,last_seen,delta,iv,score,source,spread)
                       SELECT contract,ticker,side,expiry,strike,MIN(date),MAX(COALESCE(last_date,date)),AVG(delta),AVG(iv),NULL,kind,NULL
                       FROM ideas GROUP BY contract""")
        con.execute("INSERT OR IGNORE INTO cmarks SELECT contract,date,entry,underlying FROM ideas")
        con.execute("INSERT OR IGNORE INTO cmarks SELECT i.contract,m.date,m.price,m.underlying FROM marks m JOIN ideas i ON i.id=m.idea_id")
    con.commit()


def record_offers(con, day, plays, leap_list):
    """Save today's price for every contract the page offers, so it can be traded and followed from now on."""
    init(con)
    n = 0
    for src, items in (("daily", plays), ("leap", leap_list)):
        for c in items:
            con.execute("""INSERT INTO contracts(contract,ticker,side,expiry,strike,first_date,last_seen,delta,iv,score,source,spread)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(contract) DO UPDATE SET last_seen=excluded.last_seen, delta=excluded.delta, iv=excluded.iv,
                             score=excluded.score, spread=excluded.spread""",
                        (c["contract"], c["ticker"], c["right"], c["expiry"], c["strike"], day, day, c.get("delta"), c.get("iv"),
                         c.get("score"), src, c.get("spread_pct")))
            con.execute("INSERT OR REPLACE INTO cmarks VALUES(?,?,?,?)", (c["contract"], day, float(c["mid"]), c.get("underlying")))
            n += 1
    con.commit()
    return n


def mark_all(con, prov, day, px, cfg):
    """Mark every contract seen recently to today's mid. One option chain is fetched per ticker and expiry."""
    init(con)
    today = dt.date.fromisoformat(day)
    keep_short, keep_long = cfg.get("paper_track_days_short", 45), cfg.get("paper_track_days_long", 400)
    limit = cfg.get("paper_max_marks", 300)
    have = {r[0] for r in con.execute("SELECT contract FROM cmarks WHERE date=?", (day,))}
    cache, done, failed = {}, 0, 0
    for contract, t, side, exp, K, seen in con.execute("SELECT contract,ticker,side,expiry,strike,last_seen FROM contracts").fetchall():
        if contract in have:
            continue
        expd, seend = dt.date.fromisoformat(exp), dt.date.fromisoformat(seen)
        if (today - seend).days > (keep_long if (expd - seend).days > 120 else keep_short):
            continue
        S = float(px[t].dropna().iloc[-1]) if t in px.columns else None
        if expd < today:  # expired: record what it was worth once, then stop
            lastd = con.execute("SELECT MAX(date) FROM cmarks WHERE contract=?", (contract,)).fetchone()[0]
            if S is None or (lastd and lastd >= exp):
                continue
            m = max(S - K, 0) if side == "call" else max(K - S, 0)
        else:
            if done >= limit:
                break
            key = (t, exp, side)
            if key not in cache:
                try:
                    cache[key] = prov.chain(t, exp, side)
                except Exception as e:
                    log.warning("paper chain %s %s failed: %s", t, exp, e)
                    cache[key] = None
            ch = cache[key]
            row = None if ch is None else ch[ch.contractSymbol == contract]
            if row is None or row.empty:
                failed += 1
                continue
            m, _ = leaps.mid_price(row.iloc[0].to_dict())
            done += 1
        if m is None:
            continue
        con.execute("INSERT OR REPLACE INTO cmarks VALUES(?,?,?,?)", (contract, day, float(m), S))
    con.commit()
    log.info("paper: %d contracts marked, %d not found in the chain", done, failed)


def build_data(con, day, plays, leap_list):
    """Everything the browser needs: each contract with its price history, the radar's own ideas, and today's offers."""
    init(con)
    cutoff = (dt.date.fromisoformat(day) - dt.timedelta(days=30)).isoformat()
    cons = {}
    for c, t, side, exp, K, first, seen, delta, iv, score, src, sp in con.execute(
            "SELECT contract,ticker,side,expiry,strike,first_date,last_seen,delta,iv,score,source,spread FROM contracts").fetchall():
        if exp < cutoff:
            continue
        h = con.execute("SELECT date,price,underlying FROM cmarks WHERE contract=? ORDER BY date", (c,)).fetchall()
        if not h:
            continue
        cons[c] = dict(t=t, s=side, k=K, x=exp, d=delta, sc=score, src=src, sp=sp or 0,
                       h=[[a, round(b, 4), (round(u, 2) if u else None)] for a, b, u in h[-400:]])
    ideas = [[d, k, c] for d, k, c in con.execute("SELECT date,kind,contract FROM ideas ORDER BY date,id") if c in cons]
    return {"asof": day, "cons": cons, "ideas": ideas, "today": [p["contract"] for p in plays if p["contract"] in cons],
            "leaps": [x["contract"] for x in leap_list if x["contract"] in cons]}


GLOSSARY = [
    ("Paper trading", "bp", "Buying power",
     "The cash you can use to open new positions. When you buy an option you pay the full price up front, and cash set aside for waiting orders is not counted.", ""),
    ("Paper trading", "equity", "Equity (account value)",
     "Your cash plus what all your open positions are worth right now.", ""),
    ("Paper trading", "mark", "Mark price",
     "The midpoint between the buy price and the sell price. It is the price Robinhood shows as the option's current price, and it updates once each weekday here.", ""),
    ("Paper trading", "limitorder", "Limit order",
     "You name the most you will pay when buying, or the least you will accept when selling. It fills only at that price or better, otherwise it waits.",
     "Here a waiting order is checked each weekday after the close and fills when the price reaches your limit."),
    ("Paper trading", "marketorder", "Market order",
     "Fills right away at whatever the market offers. For options that usually means paying a little above the mark when buying and getting a little less when selling, which is the spread.", ""),
    ("Paper trading", "bto", "Buy to open",
     "Buying a contract to start a new position. This page only allows buying to open and selling to close, like a basic options account.", ""),
    ("Paper trading", "stc", "Sell to close",
     "Selling a contract you own to end the position and turn it back into cash.", ""),
    ("Paper trading", "totalret", "Total return",
     "What a position is worth now minus what you paid for it, in dollars and in percent.", ""),
    ("Paper trading", "todayret", "Today's return",
     "How much a position changed since the previous daily price. For something bought today, it is measured from your fill price.", ""),
    ("Paper trading", "avgcost", "Average cost",
     "What you paid per share on average. One contract controls 100 shares, so the cost of a contract is this number times 100.", ""),
    ("Paper trading", "pending", "Pending order",
     "An order that has not filled yet because the price has not reached your limit. You can cancel it any time.", ""),
    ("Paper trading", "fee", "Fee per contract",
     "Robinhood charges no commission on options, only tiny regulatory fees. Set this above $0 to see how costs eat into a method.", ""),
    ("Paper trading", "lab", "Strategy lab",
     "Replays the radar's past ideas with rules you choose, such as position size, take profit, stop loss and how many positions to hold. Run it several times with different rules and compare the results.",
     "It can only use the history the radar has saved so far, which grows each weekday. A few days of history is not enough to draw conclusions."),
    ("Paper trading", "dd", "Biggest drop",
     "The largest fall from a high point of the account to the next low point during the replay. It shows how painful the ride would have been.", ""),
]

CSS = r"""
:root{--up:#00a63e;--down:#e8420b}
:root[data-theme=dark]{--up:#00c805;--down:#ff5000}
@media(prefers-color-scheme:dark){:root:not([data-theme=light]){--up:#00c805;--down:#ff5000}}
.play .acts{margin:2px 0 4px}
.rh .up{color:var(--up)}.rh .down{color:var(--down)}.rh .muted,.rh small{color:var(--muted)}
.rh-top{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin:18px 0 14px}
.rh-tag{font-size:12px;font-weight:600;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:1px 9px;margin-left:8px;vertical-align:middle}
.rh-grid{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);gap:18px;align-items:start}
@media(max-width:900px){.rh-grid{grid-template-columns:1fr}}
.rh-card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px 20px;margin-bottom:16px}
.rh-lbl{font-size:14px;color:var(--muted);font-weight:600}
.rh-big{font:600 44px/1.1 var(--sans);letter-spacing:-.02em;margin:6px 0 2px}
.rh-chg{font-size:15px;font-weight:600;min-height:22px}.rh-chg span{font-weight:400;color:var(--muted);margin-left:4px}
.rh-chart{width:100%;height:190px;display:block;margin:14px 0 6px;touch-action:none;cursor:crosshair}
.rh-chart .ln{fill:none;stroke:var(--rhc);stroke-width:2.2;vector-effect:non-scaling-stroke;stroke-linejoin:round;stroke-linecap:round}
.rh-chart.up{--rhc:var(--up)}.rh-chart.down{--rhc:var(--down)}
.rh-chart .base{stroke:var(--line);stroke-dasharray:3 4;vector-effect:non-scaling-stroke}.rh-chart .cur{stroke:var(--muted);vector-effect:non-scaling-stroke}
.rh-chips{display:flex;gap:6px;border-top:1px solid var(--line);padding-top:10px}
.rh-chips button{font:inherit;font-weight:700;font-size:13px;border:0;background:none;color:var(--muted);padding:6px 12px;border-radius:999px;cursor:pointer}
.rh-chips button.on{background:color-mix(in srgb,var(--up) 14%,transparent);color:var(--up)}
.rh-chips.dn button.on{background:color-mix(in srgb,var(--down) 14%,transparent);color:var(--down)}
.rh-flat{height:80px;border-bottom:1px dashed var(--line);margin:14px 0}
.rh-rows>div{display:flex;justify-content:space-between;gap:12px;padding:11px 0;border-bottom:1px solid var(--line)}.rh-rows>div:last-child{border-bottom:0}
.rh-rows span:first-child{color:var(--muted)}
.rh-h{display:flex;align-items:baseline;justify-content:space-between;margin:4px 0 8px}.rh-h h2{font-size:21px}
.rh-list{list-style:none;margin:0;padding:0}
.rh-item{display:flex;align-items:center;gap:12px;width:100%;text-align:left;font:inherit;color:inherit;background:none;border:0;border-bottom:1px solid var(--line);padding:13px 2px;cursor:pointer}
li:last-child>.rh-item,.rh-item.last{border-bottom:0}
.rh-item:hover{background:color-mix(in srgb,var(--ink) 4%,transparent)}
.rh-item .l{flex:1;min-width:0;display:flex;flex-direction:column}.rh-item .l b{font-size:16px}.rh-item .l small{font-size:13px}
.rh-item .r{text-align:right;display:flex;flex-direction:column}.rh-item .r b{font-size:16px}.rh-item .r small{font-size:13px;font-weight:600}
.rh-spark{width:64px;height:26px;flex:none}.rh-spark path{fill:none;stroke-width:1.6;vector-effect:non-scaling-stroke}
.rh-spark.up path{stroke:var(--up)}.rh-spark.down path{stroke:var(--down)}
.rh-pill{font:inherit;font-weight:700;border:0;border-radius:999px;padding:12px 22px;cursor:pointer;background:var(--up);color:#fff;font-size:16px}
.rh-pill:disabled{opacity:.4;cursor:not-allowed}.rh-pill.full{display:block;width:100%}
.rh-pill.ghost{background:transparent;color:var(--ink);border:1px solid var(--line)}.rh-pill.sell{background:var(--down)}
.rh-pill.sm{padding:6px 14px;font-size:13px}
.rh-empty{padding:18px 4px;color:var(--muted)}
.rh input[type=number],.rh input[type=search],.rh select,.rh-sheet input,.rh-sheet select{font:inherit;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:9px 11px;min-width:0}
.rh-set{display:flex;gap:10px;flex-wrap:wrap;align-items:end;margin-top:10px}.rh-set label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:var(--muted)}
.rh-set input{width:130px}.rh details summary{margin-top:6px}
.rh-note{font-size:13px;color:var(--muted);margin:8px 0 0}
.rh-find{width:100%;margin-bottom:6px}
.rh-lab{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:18px;align-items:start}@media(max-width:900px){.rh-lab{grid-template-columns:1fr}}
.rh-form{display:grid;grid-template-columns:1fr 1fr;gap:12px}.rh-form label{display:flex;flex-direction:column;gap:4px;font-size:13px;color:var(--muted)}.rh-form .full{grid-column:1/-1}
.rh-form input,.rh-form select{width:100%}
.rh-checks{display:flex;flex-direction:column;gap:6px;font-size:14px;color:var(--ink)}.rh-form .rh-checks label{flex-direction:row;align-items:center;gap:8px;color:var(--ink);font-size:14px}.rh-form input[type=checkbox]{width:auto;flex:none}.rh-form .rh-checks .rh-lbl{margin-bottom:2px}
.rh-presets{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 14px}
.rh-tbl{width:100%;font-size:13.5px}.rh-tbl th{font-size:12.5px}.rh-tbl td,.rh-tbl th{padding:8px 8px}
.rh-modal{position:fixed;inset:0;background:rgba(8,12,18,.55);z-index:100;display:flex;align-items:flex-end;justify-content:center}
.rh-modal[hidden]{display:none}
.rh-sheet{background:var(--panel);color:var(--ink);width:min(480px,100%);max-height:94vh;overflow:auto;border-radius:22px 22px 0 0;padding:20px 22px 26px;box-shadow:var(--shadow);font-family:var(--sans)}
@media(min-width:700px){.rh-modal{align-items:center}.rh-sheet{border-radius:22px}}
body.rh-lock{overflow:hidden}
.sh-top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;margin-bottom:12px}.sh-top h3{font-size:24px;line-height:1.15}.sh-top p{margin:4px 0 0;color:var(--muted);font-size:14px}
.sh-x{font:inherit;font-size:22px;line-height:1;border:0;background:none;color:var(--muted);cursor:pointer;padding:4px 8px;border-radius:8px}
.sh-seg{display:flex;border-bottom:1px solid var(--line);margin-bottom:6px}.sh-seg button{font:inherit;font-weight:700;border:0;background:none;color:var(--muted);padding:10px 16px;border-bottom:3px solid transparent;cursor:pointer}
.sh-seg button.on{color:var(--up);border-bottom-color:var(--up)}.sh-seg button.on.s{color:var(--down);border-bottom-color:var(--down)}.sh-seg button:disabled{opacity:.35;cursor:not-allowed}
.sh-row{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:13px 0;border-bottom:1px solid var(--line)}.sh-row>span:first-child{color:var(--ink);font-weight:500}
.sh-row b{font-weight:650}.sh-row input[type=number]{width:120px;text-align:right}.sh-row select{text-align:right}
.sh-step{display:flex;align-items:center;gap:8px}.sh-step button{font:inherit;font-size:20px;width:34px;height:34px;border-radius:50%;border:1px solid var(--line);background:none;color:var(--ink);cursor:pointer}.sh-step input{width:70px!important}
.sh-card{background:var(--bg);border-radius:14px;padding:12px 14px;margin:14px 0;font-size:14px;display:flex;flex-direction:column;gap:6px}.sh-card div{display:flex;justify-content:space-between;gap:10px}.sh-card span:first-child{color:var(--muted)}
.sh-err{color:var(--down);font-size:14px;min-height:20px;margin:6px 0}.sh-warn{color:var(--warn);background:var(--warnbg);border-radius:10px;padding:8px 12px;font-size:13.5px;margin:10px 0}
.sh-big{font:600 34px/1.15 var(--sans);letter-spacing:-.02em;margin:2px 0 10px}
.sh-ok{width:56px;height:56px;border-radius:50%;background:var(--up);color:#fff;display:grid;place-items:center;font-size:30px;margin:6px 0 12px}.sh-ok.wait{background:var(--muted)}
.sh-fine{font-size:12.5px;color:var(--muted);margin:14px 0 0}.sh-acts{display:flex;flex-direction:column;gap:10px;margin-top:16px}
.sh-grid{display:grid;grid-template-columns:1fr 1fr;gap:0 18px}.sh-grid .sh-row{padding:10px 0}
.pop{z-index:120!important}
"""

JS = r"""
(function(){
var D=window.PD||{asof:'',cons:{},ideas:[],today:[],leaps:[]},CON=D.cons||{},KEY='sr-paper-v1',root=document.getElementById('rh-root');
if(!root)return;
var MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
function $(s,c){return(c||document).querySelector(s)}
function $$(s,c){return Array.prototype.slice.call((c||document).querySelectorAll(s))}
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]})}
function num(x){x=parseFloat(x);return isFinite(x)?x:0}
function r2(x){return Math.round(x*100)/100}
function fmt(x,d){return Math.abs(x).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d})}
function usd(x,d){d=d==null?2:d;return(x<0?'−':'')+'$'+fmt(x,d)}
function sg(x,d){d=d==null?2:d;if(r2(x)===0)return'$'+fmt(0,d);return(x>0?'+':'−')+'$'+fmt(x,d)}
function pc(x){if(!isFinite(x)||Math.abs(x)<0.00005)return'0.00%';return(x>0?'+':'−')+(Math.abs(x)*100).toFixed(2)+'%'}
function cl(x){return r2(x)>0?'up':(r2(x)<0?'down':'')}
function dstr(s){var p=s.split('-');return MON[+p[1]-1]+' '+(+p[2])+', '+p[0]}
function dmd(s){var p=s.split('-');return(+p[1])+'/'+(+p[2])}
function dayN(s){var p=s.split('-');return Date.UTC(+p[0],+p[1]-1,+p[2])/864e5}
function between(a,b){return Math.round(dayN(b)-dayN(a))}
function term(k,t){return'<span class="term" role="button" tabindex="0" data-t="'+k+'">'+t+'</span>'}
function plural(n,a,b){return n+' '+(n===1?a:(b||a+'s'))}

/* ---------- contracts and prices ---------- */
function kfmt(k){return String(Math.round(k*100)/100)}
function cname(c){var x=CON[c];return x.t+' $'+kfmt(x.k)+' '+(x.s==='call'?'Call':'Put')}
function last(c){var h=CON[c].h;return h[h.length-1][1]}
function lastD(c){var h=CON[c].h;return h[h.length-1][0]}
function under(c){var h=CON[c].h;for(var i=h.length-1;i>=0;i--)if(h[i][2])return h[i][2];return null}
function pxAt(c,d){var h=CON[c].h,v=null;for(var i=0;i<h.length;i++){if(h[i][0]<=d)v=h[i][1];else break}return v}
function prevM(c){var h=CON[c].h;return h.length>1?h[h.length-2][1]:null}
var DATES=(function(){var o={};for(var k in CON)CON[k].h.forEach(function(r){o[r[0]]=1});if(D.asof)o[D.asof]=1;return Object.keys(o).sort()})();
var ASOF=DATES.length?DATES[DATES.length-1]:D.asof;
function mkt(c,side,m){var sp=(CON[c].sp||0)/200;return r2(m*(1+(side==='buy'?sp:-sp)))}
function expired(c){return CON[c].x<ASOF}

/* ---------- saved state ---------- */
var store=null;try{store=window.localStorage}catch(e){}
function defLab(){return{cash:10000,daily:true,leap:true,all:false,score:0,size:'dollars',val:1000,maxpos:5,tp:50,sl:50,days:14,exp7:true,spread:true,fee:0}}
function load(){var s=null;try{s=JSON.parse(store.getItem(KEY))}catch(e){}if(!s||typeof s!=='object')s={};
 s.cash0=num(s.cash0)>0?num(s.cash0):10000;s.fee=num(s.fee)>0?num(s.fee):0;s.orders=Array.isArray(s.orders)?s.orders:[];s.runs=Array.isArray(s.runs)?s.runs:[];s.nid=s.nid||1;
 var d=defLab();s.lab=s.lab||{};for(var k in d)if(s.lab[k]==null)s.lab[k]=d[k];return s}
var S=load();
function save(){try{store.setItem(KEY,JSON.stringify(S))}catch(e){}}

/* ---------- account maths ---------- */
function filled(upto){return S.orders.filter(function(o){return o.status==='filled'&&(!upto||o.asof<=upto)}).sort(function(a,b){return a.asof<b.asof?-1:a.asof>b.asof?1:a.id-b.id})}
function account(upto){
 var cash=S.cash0,pos={},realized=0;
 filled(upto).forEach(function(o){var amt=o.fill*100*o.qty,p=pos[o.c];
  if(o.side==='buy'){cash-=amt+o.fee;if(!p)p=pos[o.c]={qty:0,cost:0,first:o.asof};p.qty+=o.qty;p.cost+=amt+o.fee}
  else if(p){var avg=p.cost/p.qty;realized+=amt-o.fee-avg*o.qty;cash+=amt-o.fee;p.cost-=avg*o.qty;p.qty-=o.qty;if(p.qty<1e-9)delete pos[o.c]}});
 var mv=0,tod=0,list=[];
 for(var c in pos){var p=pos[c],m=upto?pxAt(c,upto):last(c);if(m==null)m=0;var val=p.qty*100*m;mv+=val;
  var base=(p.first>=ASOF||prevM(c)==null)?p.cost/p.qty/100:prevM(c);var t=p.qty*100*(m-base);tod+=t;
  list.push({c:c,qty:p.qty,cost:p.cost,avg:p.cost/p.qty/100,mark:m,val:val,pl:val-p.cost,plp:p.cost?(val-p.cost)/p.cost:0,today:t,first:p.first})}
 list.sort(function(a,b){return b.val-a.val});
 return{cash:cash,pos:list,mv:mv,equity:cash+mv,realized:realized,today:tod}}
function reserved(){var r=0;S.orders.forEach(function(o){if(o.status==='pending'&&o.side==='buy')r+=(o.type==='limit'?o.limit:mkt(o.c,'buy',last(o.c)))*100*o.qty+o.fee});return r}
function bp(){return account().cash-reserved()}
function owned(c){var q=0;S.orders.forEach(function(o){if(o.c===c&&o.status==='filled')q+=o.side==='buy'?o.qty:-o.qty});return q}
function pendingSell(c){var q=0;S.orders.forEach(function(o){if(o.c===c&&o.status==='pending'&&o.side==='sell')q+=o.qty});return q}
function series(){
 var first=null;filled().forEach(function(o){if(!first||o.asof<first)first=o.asof});
 var pts=[{d:'start',l:'Start',v:S.cash0}],ds=DATES.filter(function(d){return!first||d>=first});if(!ds.length&&ASOF)ds=[ASOF];
 ds.forEach(function(d){pts.push({d:d,l:dstr(d),v:account(d).equity})});return pts}

/* ---------- order handling ---------- */
function tryFill(o){
 var c=o.c;if(!CON[c]){o.status='cancelled';o.note='Contract not found';return true}
 if(expired(c)){o.status='cancelled';o.note='Contract expired';return true}
 var m=last(c),go=o.type==='market'||(o.side==='buy'?m<=o.limit+1e-9:m>=o.limit-1e-9);if(!go)return false;
 var px=o.type==='market'?mkt(c,o.side,m):m;
 if(o.side==='buy'){if(px*100*o.qty+o.fee>account().cash+1e-6){o.status='cancelled';o.note='Not enough buying power';return true}}
 else if(owned(c)<o.qty-1e-9){o.status='cancelled';o.note='You no longer hold enough contracts';return true}
 o.status='filled';o.fill=r2(px);o.asof=ASOF;o.fts=new Date().toISOString();return true}
function settle(){var ch=false;S.orders.forEach(function(o){if(o.status==='pending'&&tryFill(o))ch=true});if(ch)save()}
settle();

/* ---------- drawing helpers ---------- */
function spark(c){var h=CON[c].h.slice(-30);if(h.length<2)return'<span class="rh-spark"></span>';
 var mn=Math.min.apply(null,h.map(function(r){return r[1]})),mx=Math.max.apply(null,h.map(function(r){return r[1]}))||1,rg=(mx-mn)||1;
 var d=h.map(function(r,i){return(i?'L':'M')+(i/(h.length-1)*60+2).toFixed(1)+' '+(24-(r[1]-mn)/rg*22).toFixed(1)}).join(' ');
 return'<svg class="rh-spark '+(h[h.length-1][1]>=h[0][1]?'up':'down')+'" viewBox="0 0 64 26" preserveAspectRatio="none" aria-hidden="true"><path d="'+d+'"/></svg>'}
function chart(pts,id){
 if(pts.length<2)return'<div class="rh-flat"></div>';
 var W=640,H=190,P=8,vs=pts.map(function(p){return p.v}),mn=Math.min.apply(null,vs),mx=Math.max.apply(null,vs),pad=(mx-mn)*0.12||Math.max(1,Math.abs(mx)*0.002);mn-=pad;mx+=pad;
 var X=function(i){return P+(W-2*P)*i/(pts.length-1)},Y=function(v){return P+(H-2*P)*(1-(v-mn)/(mx-mn))};
 var d=pts.map(function(p,i){return(i?'L':'M')+X(i).toFixed(1)+' '+Y(p.v).toFixed(1)}).join(' ');
 return'<svg id="'+id+'" class="rh-chart '+(vs[vs.length-1]>=vs[0]?'up':'down')+'" viewBox="0 0 '+W+' '+H+'" preserveAspectRatio="none" role="img" aria-label="Value over time"><line class="base" x1="'+P+'" x2="'+(W-P)+'" y1="'+Y(vs[0]).toFixed(1)+'" y2="'+Y(vs[0]).toFixed(1)+'"/><path class="ln" d="'+d+'"/><line class="cur" y1="0" y2="'+H+'" x1="0" x2="0" style="display:none"/></svg>'}
function scrub(id,pts,head){var svg=document.getElementById(id);if(!svg||pts.length<2)return;var cur=$('.cur',svg),W=640,P=8;
 function at(ev){var r=svg.getBoundingClientRect(),i=Math.max(0,Math.min(pts.length-1,Math.round((ev.clientX-r.left)/r.width*(pts.length-1))));cur.setAttribute('x1',P+(W-2*P)*i/(pts.length-1));cur.setAttribute('x2',P+(W-2*P)*i/(pts.length-1));cur.style.display='';head(i)}
 svg.addEventListener('pointermove',at);svg.addEventListener('pointerdown',at);
 svg.addEventListener('pointerleave',function(){cur.style.display='none';head(pts.length-1)})}

/* ---------- account page ---------- */
var view='acct',range='ALL',findQ='',curRun=null,opener=null;
var RANGES={'1W':7,'1M':30,'3M':90,'ALL':0};
function rangePts(pts){var n=RANGES[range];if(!n||pts.length<3)return pts;var cut=dstr&&ASOF?null:null,lim=dayN(ASOF)-n,o=pts.filter(function(p){return p.d!=='start'&&dayN(p.d)>=lim});return o.length>=2?o:pts}
function rowsKV(a){return'<div class="rh-rows">'+a.map(function(r){return'<div><span>'+r[0]+'</span><b class="'+(r[2]||'')+'">'+r[1]+'</b></div>'}).join('')+'</div>'}
function posRow(p){var x=CON[p.c];return'<li><button type="button" class="rh-item" data-pos="'+esc(p.c)+'"><span class="l"><b>'+esc(cname(p.c))+'</b><small>'+plural(p.qty,'contract')+' · Exp '+dmd(x.x)+'</small></span>'+spark(p.c)+
 '<span class="r"><b>'+usd(p.val)+'</b><small class="'+cl(p.pl)+'">'+sg(p.pl)+' ('+pc(p.plp)+')</small></span></button></li>'}
function findList(){
 var q=findQ.trim().toLowerCase(),seen={},list=[];
 D.today.concat(D.leaps).forEach(function(c){if(CON[c]&&!seen[c]){seen[c]=1;list.push(c)}});
 Object.keys(CON).sort().forEach(function(c){if(!seen[c]){seen[c]=1;list.push(c)}});
 list=list.filter(function(c){return!expired(c)&&(!q||(cname(c)+' '+CON[c].x).toLowerCase().indexOf(q)>-1)});
 if(!list.length)return'<p class="rh-empty">'+(q?'No contracts match that.':'No contracts yet. They appear after the next daily run.')+'</p>';
 var shown=list.slice(0,25);
 return'<ul class="rh-list">'+shown.map(function(c){var tag=D.today.indexOf(c)>-1?'Short-term idea':(D.leaps.indexOf(c)>-1?'LEAP idea':'Earlier idea');
  return'<li><div class="rh-item last"><span class="l"><b>'+esc(cname(c))+'</b><small>Exp '+dmd(CON[c].x)+' · '+tag+'</small></span><span class="r"><b>'+usd(last(c))+'</b><small>per share</small></span><button type="button" class="rh-pill sm" data-trade="'+esc(c)+'">Trade</button></div></li>'}).join('')+'</ul>'+
  (list.length>shown.length?'<p class="rh-note">Showing '+shown.length+' of '+list.length+'. Search to narrow it down.</p>':'')}
function actRow(o){var nm=CON[o.c]?cname(o.c):o.c,buy=o.side==='buy',st=o.status==='filled'?'Filled at '+usd(o.fill)+' per share':(o.status==='pending'?'Waiting for '+usd(o.limit)+' or '+(buy?'lower':'higher'):'Cancelled'+(o.note?': '+esc(o.note):''));
 var tot=o.status==='filled'?(buy?'−':'+')+usd(o.fill*100*o.qty).replace('−',''):'';
 return'<li><div class="rh-item last"><span class="l"><b>'+(buy?'Buy to open':'Sell to close')+' · '+esc(nm)+'</b><small>'+(o.type==='limit'?'Limit':'Market')+' · '+plural(o.qty,'contract')+' · '+st+' · '+dstr(o.asof)+'</small></span>'+
  (o.status==='pending'?'<button type="button" class="rh-pill ghost sm" data-cancel="'+o.id+'">Cancel</button>':'<span class="r"><b class="'+(buy?'':'up')+'">'+tot+'</b></span>')+'</div></li>'}
function viewAcct(){
 var A=account(),pts=series(),vis=rangePts(pts),tot=A.equity-S.cash0,pend=S.orders.filter(function(o){return o.status==='pending'}),act=S.orders.slice().reverse().slice(0,30);
 var h='<div class="rh-grid"><div>';
 h+='<section class="rh-card"><div class="rh-lbl">Paper account <span class="rh-tag">no real money</span></div><div class="rh-big" id="rh-big"></div><div class="rh-chg" id="rh-chg"></div>'+chart(vis,'rh-c')+
  '<div class="rh-chips'+(vis.length&&vis[vis.length-1].v<vis[0].v?' dn':'')+'">'+Object.keys(RANGES).map(function(k){return'<button type="button" data-range="'+k+'" class="'+(k===range?'on':'')+'">'+k+'</button>'}).join('')+'</div></section>';
 h+='<section class="rh-card"><div class="rh-h"><h2>Options</h2><small>'+plural(A.pos.length,'position')+'</small></div>'+
  (A.pos.length?'<ul class="rh-list">'+A.pos.map(posRow).join('')+'</ul>':'<p class="rh-empty">You do not own any contracts yet. Pick one from the list on the right, or use the Trade button on any idea on the Today tab.</p>')+'</section>';
 if(pend.length)h+='<section class="rh-card"><div class="rh-h"><h2>Pending orders</h2></div><ul class="rh-list">'+pend.map(actRow).join('')+'</ul><p class="rh-note">'+term('pending','Pending orders')+' are checked each weekday after the close.</p></section>';
 h+='<section class="rh-card"><div class="rh-h"><h2>History</h2></div>'+(act.length?'<ul class="rh-list">'+act.map(actRow).join('')+'</ul>':'<p class="rh-empty">Orders you place show up here.</p>')+'</section>';
 h+='</div><div>';
 h+='<section class="rh-card">'+rowsKV([[term('bp','Buying power'),usd(bp())],[term('equity','Equity in options'),usd(A.mv)],[term('todayret',"Today's return"),sg(A.today)+(A.mv?' ('+pc(A.today/Math.max(A.mv-A.today,1e-9))+')':''),cl(A.today)],
  [term('totalret','Total return'),sg(tot)+' ('+pc(tot/S.cash0)+')',cl(tot)],['Profit on closed trades',sg(A.realized),cl(A.realized)]])+
  '<details><summary>Account settings</summary><div class="rh-set"><label>Starting cash ($)<input id="set-cash" type="number" min="1" step="100" value="'+S.cash0+'"></label><label>'+term('fee','Fee per contract')+' ($)<input id="set-fee" type="number" min="0" step="0.01" value="'+S.fee+'"></label><button type="button" class="rh-pill sm" data-act="save-set">Save</button></div>'+
  '<p class="rh-note">Changing the starting cash moves your baseline and keeps your trades. Use Reset to wipe the trades too.</p><button type="button" class="rh-pill ghost sm" data-act="reset" id="rh-reset">Reset account</button></details></section>';
 h+='<section class="rh-card"><div class="rh-h"><h2>Find a contract</h2></div><input class="rh-find" id="rh-q" type="search" placeholder="Search a ticker, for example NVDA" aria-label="Search contracts" value="'+esc(findQ)+'"><div id="rh-found">'+findList()+'</div>'+
  '<p class="rh-note">Prices are the midpoint from the latest daily run ('+(ASOF?dstr(ASOF):'none yet')+'), so a fill always uses that price, not a live quote.</p></section>';
 h+='</div></div>';
 return{html:h,pts:vis}}
function head(pts,i){var v=pts[i].v,b=pts[0].v,ch=v-b,last=i===pts.length-1,big=$('#rh-big'),c=$('#rh-chg');if(!big)return;
 big.textContent=usd(v);c.className='rh-chg '+cl(ch);c.innerHTML=(ch>=0?'▲ ':'▼ ')+fmt(ch,2).replace(/^/,'$')+' ('+(Math.abs(b?ch/b:0)*100).toFixed(2)+'%)<span>'+(last?(range==='ALL'?'All time':range):pts[i].l)+'</span>'}

/* ---------- strategy lab ---------- */
function describe(L){var src=[];if(L.daily)src.push('short-term');if(L.leap)src.push('LEAP picks');if(L.all)src.push('every LEAP');
 var sz=L.size==='contracts'?plural(Math.floor(L.val),'contract'):(L.size==='dollars'?usd(L.val,0)+' each':L.val+'% of account'),ex=[];
 if(L.tp>0)ex.push('take profit '+L.tp+'%');if(L.sl>0)ex.push('stop '+L.sl+'%');if(L.days>0)ex.push(L.days+' days max');if(L.exp7)ex.push('out 7d before expiry');
 return(src.join(' + ')||'nothing')+' · '+sz+' · max '+L.maxpos+' open'+(L.score>0?' · score ≥ '+L.score:'')+' · '+(ex.join(', ')||'hold to the end')}
function simulate(L){
 var cands=[],seen={};
 D.ideas.forEach(function(r){var c=r[2],k=r[1];if(!CON[c]||seen[c])return;if(!((k==='daily'&&L.daily)||(k==='leap'&&L.leap)))return;
  if(L.score>0&&(CON[c].sc==null||CON[c].sc<L.score))return;seen[c]=1;cands.push({d:r[0],c:c})});
 if(L.all)for(var c in CON){var x=CON[c];if(x.src!=='leap'||seen[c])continue;if(L.score>0&&(x.sc==null||x.sc<L.score))continue;seen[c]=1;cands.push({d:x.h[0][0],c:c})}
 var cash=L.cash,open=[],trades=[],pts=[{d:'start',l:'Start',v:L.cash}],skipped=0,peak=L.cash,dd=0;
 function val(d){var s=0;open.forEach(function(p){var m=pxAt(p.c,d);s+=p.qty*100*(m==null?p.entry:m)});return s}
 function exact(c,d){var h=CON[c].h;for(var i=0;i<h.length;i++){if(h[i][0]===d)return h[i][1];if(h[i][0]>d)break}return null}
 DATES.forEach(function(d){
  open=open.filter(function(p){var m=exact(p.c,d);if(m==null)return true;var x=CON[p.c],chg=m/p.entry-1,held=between(p.d0,d),dte=between(d,x.x),why=null;
   if(L.tp>0&&chg>=L.tp/100)why='Take profit';else if(L.sl>0&&chg<=-L.sl/100)why='Stop loss';else if(L.days>0&&held>=L.days)why='Max days held';else if(dte<0)why='Expired';else if(L.exp7&&dte<=7)why='Near expiry';
   if(!why)return true;
   var xp=L.spread?m*(1-(x.sp||0)/200):m,pr=p.qty*100*xp-L.fee*p.qty;cash+=pr;trades.push({c:p.c,d0:p.d0,d1:d,qty:p.qty,entry:p.entry,exit:xp,pl:pr-p.cost,why:why});return false});
  cands.forEach(function(x){if(x.d!==d)return;var m=exact(x.c,d);if(m==null)return;
   if(open.length>=L.maxpos){skipped++;return}
   for(var i=0;i<open.length;i++)if(open[i].c===x.c)return;
   var sp=CON[x.c].sp||0,ep=L.spread?m*(1+sp/200):m,per=ep*100+L.fee,eq=cash+val(d);
   var q=L.size==='contracts'?Math.floor(L.val):(L.size==='dollars'?Math.floor(L.val/per):Math.floor(eq*L.val/100/per));q=Math.min(q,Math.floor(cash/per));
   if(q<1){skipped++;return}cash-=q*per;open.push({c:x.c,qty:q,entry:ep,cost:q*per,d0:d})});
  var eq=cash+val(d);pts.push({d:d,l:dstr(d),v:eq});if(eq>peak)peak=eq;if(peak>0&&(peak-eq)/peak>dd)dd=(peak-eq)/peak});
 var end=pts[pts.length-1].v,wins=trades.filter(function(t){return t.pl>0}).length;
 return{pts:pts,trades:trades,end:end,ret:end/L.cash-1,win:trades.length?wins/trades.length:null,dd:dd,open:open.length,skipped:skipped,cands:cands.length,desc:describe(L)}}
function readLab(){var L=S.lab,g=function(id){var e=document.getElementById(id);return e};
 var m={cash:'lab-cash',score:'lab-score',val:'lab-val',maxpos:'lab-max',tp:'lab-tp',sl:'lab-sl',days:'lab-days',fee:'lab-fee'};
 for(var k in m){var e=g(m[k]);if(e)L[k]=Math.max(0,num(e.value))}
 if(!(L.cash>0))L.cash=10000;if(!(L.maxpos>=1))L.maxpos=1;
 ['daily','leap','all','exp7','spread'].forEach(function(k){var e=g('lab-'+k);if(e)L[k]=e.checked});var s=g('lab-size');if(s)L.size=s.value;save()}
function viewLab(){
 var L=S.lab,n=DATES.length,first=n?dstr(DATES[0]):'none',ck=function(k){return L[k]?' checked':''},num_=function(id,v,st){return'<input id="'+id+'" type="number" min="0" step="'+(st||1)+'" value="'+v+'">'};
 var h='<div class="rh-lab"><div><section class="rh-card"><div class="rh-h"><h2>Strategy lab</h2></div><p class="rh-note" style="margin-top:0">Replay the radar\'s saved ideas with your own rules, then change one thing and run it again. Every run is added to the comparison table. '+term('lab','What is this?')+'</p>'+
 '<div class="rh-presets"><button type="button" class="rh-pill ghost sm" data-preset="default">Radar defaults</button><button type="button" class="rh-pill ghost sm" data-preset="run">Let winners run</button><button type="button" class="rh-pill ghost sm" data-preset="quick">Quick profits</button><button type="button" class="rh-pill ghost sm" data-preset="hold">Hold to the end</button></div>'+
 '<div class="rh-form"><label>Starting cash ($)'+num_('lab-cash',L.cash,100)+'</label><label>Max open positions'+num_('lab-max',L.maxpos)+'</label>'+
 '<div class="full rh-checks"><span class="rh-lbl">Which ideas to follow</span><label><input id="lab-daily" type="checkbox"'+ck('daily')+'>Short-term plays</label><label><input id="lab-leap" type="checkbox"'+ck('leap')+'>Monthly LEAP picks (the radar\'s own two)</label><label><input id="lab-all" type="checkbox"'+ck('all')+'>Every LEAP on the list</label></div>'+
 '<label>Only ideas with score at least'+num_('lab-score',L.score)+'</label><label>Position size<select id="lab-size"><option value="dollars"'+(L.size==='dollars'?' selected':'')+'>Dollars per trade</option><option value="percent"'+(L.size==='percent'?' selected':'')+'>% of account per trade</option><option value="contracts"'+(L.size==='contracts'?' selected':'')+'>Number of contracts</option></select></label>'+
 '<label>Size amount'+num_('lab-val',L.val)+'</label><label>Take profit at % (0 = off)'+num_('lab-tp',L.tp)+'</label><label>Stop loss at % (0 = off)'+num_('lab-sl',L.sl)+'</label><label>Sell after days held (0 = off)'+num_('lab-days',L.days)+'</label><label>'+term('fee','Fee per contract')+' ($)'+num_('lab-fee',L.fee,0.01)+'</label>'+
 '<div class="full rh-checks"><label><input id="lab-exp7" type="checkbox"'+ck('exp7')+'>Sell 7 days before expiry</label><label><input id="lab-spread" type="checkbox"'+ck('spread')+'>Pay the '+term('spread','bid/ask spread')+' like a market order</label></div></div>'+
 '<div class="sh-acts"><button type="button" class="rh-pill full" data-act="run">Run this method</button></div>'+
 '<p class="rh-note">History available: '+plural(n,'trading day')+(n?' since '+first:'')+'. It grows every weekday, so results get more meaningful over time.</p></section></div><div>';
 if(curRun){var r=curRun;h+='<section class="rh-card"><div class="rh-lbl">Result of the last run</div><div class="rh-big" id="rh-big">'+usd(r.end)+'</div><div class="rh-chg '+cl(r.ret)+'">'+(r.ret>=0?'▲ ':'▼ ')+fmt(r.end-S.lab.cash,2).replace(/^/,'$')+' ('+(Math.abs(r.ret)*100).toFixed(2)+'%)<span>'+(r.trades.length?'':'no trades closed yet')+'</span></div>'+chart(r.pts,'rh-lc')+
  rowsKV([['Ideas available',String(r.cands)],['Trades closed',String(r.trades.length)],['Still open',String(r.open)],['Skipped (full or too expensive)',String(r.skipped)],['Win rate',r.win==null?'–':(r.win*100).toFixed(0)+'%'],[term('dd','Biggest drop'),(r.dd*100).toFixed(1)+'%']])+'</section>';
  if(r.trades.length)h+='<section class="rh-card"><div class="rh-h"><h2>Closed trades</h2><small>'+Math.min(r.trades.length,40)+' of '+r.trades.length+'</small></div><div class="scroll"><table class="rh-tbl"><thead><tr><th class="l">Contract</th><th>Held</th><th>Qty</th><th>Paid</th><th>Sold</th><th>Profit</th><th class="l">Why</th></tr></thead><tbody>'+
   r.trades.slice(-40).reverse().map(function(t){return'<tr><td class="l">'+esc(cname(t.c))+'<br><small>'+dmd(t.c&&CON[t.c].x)+'</small></td><td>'+dmd(t.d0)+' – '+dmd(t.d1)+'</td><td>'+t.qty+'</td><td>'+usd(t.entry)+'</td><td>'+usd(t.exit)+'</td><td class="'+cl(t.pl)+'">'+sg(t.pl,0)+'</td><td class="l">'+t.why+'</td></tr>'}).join('')+'</tbody></table></div></section>'}
 else h+='<section class="rh-card"><p class="rh-empty">Choose your rules and press Run. The result and the trades appear here.</p></section>';
 if(S.runs.length)h+='<section class="rh-card"><div class="rh-h"><h2>Compare methods</h2><button type="button" class="rh-pill ghost sm" data-act="clear-runs">Clear</button></div><div class="scroll"><table class="rh-tbl"><thead><tr><th class="l">Method</th><th>Ending value</th><th>Return</th><th>Win rate</th><th>Trades</th><th>Drop</th></tr></thead><tbody>'+
  S.runs.map(function(r){return'<tr><td class="l" style="white-space:normal;min-width:220px">'+esc(r.desc)+'</td><td>'+usd(r.end,0)+'</td><td class="'+cl(r.ret)+'">'+pc(r.ret)+'</td><td>'+(r.win==null?'–':(r.win*100).toFixed(0)+'%')+'</td><td>'+r.n+'</td><td>'+(r.dd*100).toFixed(1)+'%</td></tr>'}).join('')+'</tbody></table></div><p class="rh-note">Newest first. A better number here does not mean the method works. With only a few weeks of history it is mostly luck.</p></section>';
 return'<div>'+h+'</div></div></div>'}

/* ---------- page ---------- */
var shown=null;
function render(){
 var h='<div class="rh"><div class="rh-top"><div class="seg" role="group" aria-label="Paper trading views"><button type="button" data-view="acct" class="'+(view==='acct'?'on':'')+'">Account</button><button type="button" data-view="lab" class="'+(view==='lab'?'on':'')+'">Strategy lab</button></div><span class="muted" style="font-size:13px">Practice with pretend money. Prices update once each weekday.</span></div>';
 var v=view==='acct'?viewAcct():{html:viewLab(),pts:curRun?curRun.pts:null};shown=v.pts;
 root.innerHTML=h+v.html+'</div>';
 if(view==='acct'){head(shown,shown.length-1);scrub('rh-c',shown,function(i){head(shown,i)})}
 else if(curRun){scrub('rh-lc',curRun.pts,function(i){var b=curRun.pts[0].v,p=curRun.pts[i];var big=$('#rh-big');if(big)big.textContent=usd(p.v)})}}

/* ---------- order sheet ---------- */
var M=null;
function modal(){var m=document.getElementById('rh-modal');if(!m){m=document.createElement('div');m.id='rh-modal';m.className='rh-modal';m.hidden=true;document.body.appendChild(m);
 m.addEventListener('click',onModalClick);m.addEventListener('input',onModalInput);m.addEventListener('change',onModalInput)}return m}
function openTicket(c,side){if(!CON[c])return;opener=document.activeElement;M={mode:'ticket',c:c,side:side||'buy',type:'limit',qty:1,lim:last(c).toFixed(2)};drawM()}
function openPos(c){opener=document.activeElement;M={mode:'pos',c:c};drawM()}
function closeM(){M=null;drawM()}
function drawM(){var m=modal();
 if(!M){m.hidden=true;m.innerHTML='';document.body.classList.remove('rh-lock');if(opener&&opener.focus&&document.body.contains(opener))opener.focus();return}
 m.hidden=false;document.body.classList.add('rh-lock');
 var html=M.mode==='ticket'?tHtml():(M.mode==='review'?rHtml():(M.mode==='done'?dHtml():pHtml()));
 m.innerHTML='<div class="rh-sheet" role="dialog" aria-modal="true" aria-label="Order">'+html+'</div>';
 var f=$('[data-focus]',m)||$('button',m);if(f)f.focus();if(M.mode==='ticket')calc()}
function shTop(title,sub){return'<div class="sh-top"><div><h3>'+title+'</h3><p>'+sub+'</p></div><button type="button" class="sh-x" data-act="close" aria-label="Close">×</button></div>'}
function tHtml(){var c=M.c,x=CON[c],buy=M.side==='buy',own=owned(c)-pendingSell(c);
 return shTop((buy?'Buy ':'Sell ')+esc(cname(c)),'Exp. '+dstr(x.x)+' · '+term('mark','mark')+' '+usd(last(c))+' · '+x.t+' '+usd(under(c)||0))+
 '<div class="sh-seg"><button type="button" data-side="buy" class="'+(buy?'on':'')+'">'+term('bto','Buy to open')+'</button><button type="button" data-side="sell" class="s '+(!buy?'on':'')+'"'+(own>0?'':' disabled')+'>'+term('stc','Sell to close')+'</button></div>'+
 '<div class="sh-row"><span>Order type</span><select id="tk-type" aria-label="Order type"><option value="limit"'+(M.type==='limit'?' selected':'')+'>Limit</option><option value="market"'+(M.type==='market'?' selected':'')+'>Market</option></select></div>'+
 '<div class="sh-row"><span>Contracts</span><span class="sh-step"><button type="button" data-act="q-" aria-label="Fewer">−</button><input id="tk-qty" type="number" min="1" step="1" value="'+M.qty+'" data-focus aria-label="Contracts"><button type="button" data-act="q+" aria-label="More">+</button></span></div>'+
 '<div class="sh-row" id="tk-limrow"><span>'+term('limitorder','Limit price')+' <small>per share</small></span><input id="tk-lim" type="number" min="0.01" step="0.01" value="'+esc(M.lim)+'" aria-label="Limit price"></div>'+
 '<div class="sh-row"><span id="tk-estl">Estimated cost</span><b id="tk-est"></b></div><div class="sh-row"><span id="tk-bpl">'+term('bp','Buying power')+'</span><b id="tk-bp"></b></div>'+
 '<div class="sh-card" id="tk-info"></div><div class="sh-err" id="tk-err" role="alert"></div><button type="button" class="rh-pill full'+(buy?'':' sell')+'" id="tk-go" data-act="review">Review order</button>'+
 '<p class="sh-fine">Paper trade. It uses the latest daily price ('+dstr(lastD(c))+'), not a live quote, and no real money moves.</p>'}
function est(){var c=M.c,buy=M.side==='buy',m=last(c),p=M.type==='market'?mkt(c,M.side,m):num(M.lim),q=Math.floor(num(M.qty));return{p:p,q:q,gross:p*100*q,fee:S.fee*q}}
function calc(){var c=M.c,x=CON[c],buy=M.side==='buy',e=est(),own=owned(c)-pendingSell(c),m=last(c),errs=[];
 $('#tk-limrow').style.display=M.type==='market'?'none':'';
 $('#tk-estl').textContent=buy?'Estimated cost':'Estimated credit';
 $('#tk-est').textContent=usd(buy?e.gross+e.fee:e.gross-e.fee);
 $('#tk-bpl').innerHTML=buy?term('bp','Buying power'):'Contracts you can sell';$('#tk-bp').textContent=buy?usd(bp()):String(own);
 if(expired(c))errs.push('This contract has expired.');
 if(!(e.q>=1))errs.push('Enter at least 1 contract.');
 if(M.type==='limit'&&!(e.p>0))errs.push('Enter a limit price above $0.');
 if(buy&&e.q>=1&&e.gross+e.fee>bp()+1e-6)errs.push('Not enough buying power for this order.');
 if(!buy&&e.q>own)errs.push('You can sell at most '+own+'.');
 var info='';
 if(buy&&e.p>0){var be=x.s==='call'?x.k+e.p:x.k-e.p,u=under(c),mv=u?be/u-1:null;
  info='<div><span>'+term('cost','Max loss')+'</span><b>'+usd(e.gross+e.fee)+'</b></div><div><span>Max gain</span><b>'+(x.s==='call'?'Unlimited':usd((x.k-e.p)*100*e.q-e.fee))+'</b></div><div><span>'+term('breakeven','Breakeven at expiry')+'</span><b>'+usd(be)+(mv!=null?' ('+pc(mv)+')':'')+'</b></div>'}
 else if(!buy&&e.p>0){var own_=account().pos.filter(function(p){return p.c===c})[0];if(own_)info='<div><span>Your average cost</span><b>'+usd(own_.avg)+'</b></div><div><span>Estimated profit on this sale</span><b class="'+cl(e.gross-e.fee-own_.avg*100*e.q)+'">'+sg(e.gross-e.fee-own_.avg*100*e.q)+'</b></div>'}
 if(M.type==='market')info+='<div><span>Estimated fill</span><b>'+usd(e.p)+' <small>includes spread</small></b></div>';
 else if(buy&&e.p>0&&e.p<m-1e-9)info+='<div><span>Heads up</span><b>Waits for the price to fall to '+usd(e.p)+'</b></div>';
 else if(!buy&&e.p>m+1e-9)info+='<div><span>Heads up</span><b>Waits for the price to rise to '+usd(e.p)+'</b></div>';
 $('#tk-info').innerHTML=info;$('#tk-info').style.display=info?'':'none';
 $('#tk-err').textContent=errs[0]||'';$('#tk-go').disabled=errs.length>0;M.err=errs.length>0}
function rHtml(){var c=M.c,buy=M.side==='buy',e=est(),m=last(c),waits=M.type==='limit'&&(buy?e.p<m-1e-9:e.p>m+1e-9);
 return shTop('Review order','Check the details, then submit')+'<p style="font-size:17px;margin:0 0 8px">You are placing an order to <b>'+(buy?'buy':'sell')+' '+plural(e.q,'contract')+'</b> of <b>'+esc(cname(c))+'</b> expiring '+dstr(CON[c].x)+'.</p>'+
 '<div class="sh-row"><span>Order type</span><b>'+(M.type==='limit'?'Limit':'Market')+' '+(buy?'buy':'sell')+'</b></div><div class="sh-row"><span>'+(M.type==='limit'?'Limit price':'Estimated price')+'</span><b>'+usd(e.p)+' per share</b></div>'+
 '<div class="sh-row"><span>'+(buy?'Estimated cost':'Estimated credit')+'</span><b>'+usd(buy?e.gross+e.fee:e.gross-e.fee)+'</b></div>'+(S.fee?'<div class="sh-row"><span>Fees</span><b>'+usd(e.fee)+'</b></div>':'')+
 '<div class="sh-row"><span>'+(buy?'Buying power after':'Cash after')+'</span><b>'+usd(buy?bp()-e.gross-e.fee:account().cash+e.gross-e.fee)+'</b></div>'+
 (waits?'<div class="sh-warn">Your limit is '+(buy?'below':'above')+' the current price of '+usd(m)+', so this order will wait until the price reaches it. You can cancel it any time.</div>':'')+
 '<div class="sh-acts"><button type="button" class="rh-pill full'+(buy?'':' sell')+'" data-act="submit" data-focus>Submit order</button><button type="button" class="rh-pill ghost block" data-act="edit">Edit order</button></div>'}
function dHtml(){var o=M.order,ok=o.status==='filled',buy=o.side==='buy';
 return shTop(ok?'Order filled':(o.status==='pending'?'Order placed':'Order not placed'),esc(cname(o.c))+' · '+dstr(o.asof))+'<div class="sh-ok'+(ok?'':' wait')+'" aria-hidden="true">'+(ok?'✓':(o.status==='pending'?'…':'!'))+'</div>'+
 '<p style="font-size:17px;margin:0 0 10px">'+(ok?'You '+(buy?'bought ':'sold ')+plural(o.qty,'contract')+' at '+usd(o.fill)+' per share ('+usd(o.fill*100*o.qty)+').':(o.status==='pending'?'Your order to '+(buy?'buy ':'sell ')+plural(o.qty,'contract')+' is waiting for '+usd(o.limit)+'. It is checked each weekday after the close.':esc(o.note||'The order was cancelled.')))+'</p>'+
 '<div class="sh-acts"><button type="button" class="rh-pill full" data-act="goto" data-focus>View my account</button><button type="button" class="rh-pill ghost block" data-act="close">Done</button></div>'}
function pHtml(){var p=account().pos.filter(function(q){return q.c===M.c})[0];if(!p)return shTop(esc(cname(M.c)),'No position')+'<div class="sh-acts"><button type="button" class="rh-pill full" data-act="close">Close</button></div>';
 var c=p.c,x=CON[c],u=under(c),be=x.s==='call'?x.k+p.avg:x.k-p.avg,days=between(ASOF,x.x);
 return shTop(esc(cname(c)),'Exp. '+dstr(x.x)+' · '+(days>=0?days+' days left':'expired'))+'<div class="sh-big">'+usd(p.val)+'</div><div class="rh-chg '+cl(p.pl)+'" style="margin-bottom:10px">'+(p.pl>=0?'▲ ':'▼ ')+'$'+fmt(p.pl,2)+' ('+(Math.abs(p.plp)*100).toFixed(2)+'%)<span>total return</span></div>'+
 '<div class="sh-grid"><div class="sh-row"><span>Contracts</span><b>'+p.qty+'</b></div><div class="sh-row"><span>'+term('mark','Mark price')+'</span><b>'+usd(p.mark)+'</b></div><div class="sh-row"><span>'+term('avgcost','Average cost')+'</span><b>'+usd(p.avg)+'</b></div><div class="sh-row"><span>Cost basis</span><b>'+usd(p.cost)+'</b></div>'+
 '<div class="sh-row"><span>'+term('todayret',"Today's return")+'</span><b class="'+cl(p.today)+'">'+sg(p.today)+'</b></div><div class="sh-row"><span>'+term('totalret','Total return')+'</span><b class="'+cl(p.pl)+'">'+sg(p.pl)+'</b></div><div class="sh-row"><span>'+term('breakeven','Breakeven')+'</span><b>'+usd(be)+'</b></div><div class="sh-row"><span>'+x.t+' price</span><b>'+(u?usd(u):'–')+'</b></div></div>'+
 '<div class="sh-acts"><button type="button" class="rh-pill full sell" data-act="sellpos" data-focus>Sell to close</button><button type="button" class="rh-pill ghost block" data-act="buymore">Buy more</button></div>'}
function submit(){var c=M.c,e=est(),o={id:S.nid++,ts:new Date().toISOString(),asof:ASOF,c:c,side:M.side,type:M.type,qty:e.q,limit:M.type==='limit'?r2(e.p):null,status:'pending',fee:r2(S.fee*e.q)};
 tryFill(o);S.orders.push(o);save();M={mode:'done',order:o};drawM();render()}
function onModalInput(ev){if(!M||M.mode!=='ticket')return;var t=ev.target;
 if(t.id==='tk-type')M.type=t.value;else if(t.id==='tk-qty')M.qty=t.value;else if(t.id==='tk-lim')M.lim=t.value;else return;
 if(t.id==='tk-type'){var l=$('#tk-lim');if(l&&M.type==='limit'&&!num(l.value))M.lim=last(M.c).toFixed(2)}calc()}
function onModalClick(ev){var t=ev.target.closest('[data-act],[data-side]');if(ev.target.closest('.term'))return;
 if(!t){if(ev.target.id==='rh-modal')closeM();return}
 if(t.dataset.side){if(M.mode==='ticket'&&!t.disabled){M.side=t.dataset.side;if(M.side==='sell'){var own=owned(M.c)-pendingSell(M.c);if(num(M.qty)>own)M.qty=Math.max(1,own)}drawM()}return}
 var a=t.dataset.act;
 if(a==='close')closeM();
 else if(a==='q-'){M.qty=Math.max(1,Math.floor(num(M.qty))-1);$('#tk-qty').value=M.qty;calc()}
 else if(a==='q+'){M.qty=Math.floor(num(M.qty))+1;$('#tk-qty').value=M.qty;calc()}
 else if(a==='review'){calc();if(!M.err){M.mode='review';drawM()}}
 else if(a==='edit'){M.mode='ticket';drawM()}
 else if(a==='submit')submit();
 else if(a==='goto'){closeM();view='acct';render();location.hash='#trade'}
 else if(a==='sellpos'){var c=M.c;M={mode:'ticket',c:c,side:'sell',type:'limit',qty:Math.max(1,Math.floor(owned(c)-pendingSell(c))),lim:last(c).toFixed(2)};drawM()}
 else if(a==='buymore'){var c2=M.c;M={mode:'ticket',c:c2,side:'buy',type:'limit',qty:1,lim:last(c2).toFixed(2)};drawM()}}

/* ---------- events ---------- */
var resetArmed=false;
root.addEventListener('click',function(ev){var t=ev.target;if(t.closest('.term'))return;
 var b;
 if((b=t.closest('[data-view]'))){view=b.dataset.view;render();return}
 if((b=t.closest('[data-range]'))){range=b.dataset.range;render();return}
 if((b=t.closest('[data-pos]'))){openPos(b.dataset.pos);return}
 if((b=t.closest('[data-trade]'))){openTicket(b.dataset.trade);return}
 if((b=t.closest('[data-cancel]'))){var id=+b.dataset.cancel;S.orders.forEach(function(o){if(o.id===id&&o.status==='pending'){o.status='cancelled';o.note='You cancelled it'}});save();render();return}
 if((b=t.closest('[data-preset]'))){readLab();var L=S.lab,p=b.dataset.preset;
  var P={default:{tp:50,sl:50,days:14,exp7:true},run:{tp:0,sl:50,days:0,exp7:true},quick:{tp:25,sl:25,days:7,exp7:true},hold:{tp:0,sl:0,days:0,exp7:false}}[p];for(var k in P)L[k]=P[k];save();render();return}
 if((b=t.closest('[data-act]'))){var a=b.dataset.act;
  if(a==='save-set'){var c0=num($('#set-cash').value),fe=num($('#set-fee').value);if(c0>0)S.cash0=c0;S.fee=fe>0?fe:0;save();render()}
  else if(a==='reset'){if(!resetArmed){resetArmed=true;b.textContent='Tap again to erase all trades';setTimeout(function(){resetArmed=false;var r=document.getElementById('rh-reset');if(r)r.textContent='Reset account'},4000)}else{resetArmed=false;S.orders=[];S.nid=1;save();render()}}
  else if(a==='run'){readLab();curRun=simulate(S.lab);S.runs.unshift({desc:curRun.desc,end:curRun.end,ret:curRun.ret,win:curRun.win,n:curRun.trades.length,dd:curRun.dd});S.runs=S.runs.slice(0,8);save();render()}
  else if(a==='clear-runs'){S.runs=[];save();render()}}});
root.addEventListener('input',function(ev){if(ev.target.id==='rh-q'){findQ=ev.target.value;var f=document.getElementById('rh-found');if(f)f.innerHTML=findList()}});
document.addEventListener('click',function(ev){var t=ev.target.closest&&ev.target.closest('.trade[data-c]');if(t){ev.preventDefault();openTicket(t.dataset.c)}});
document.addEventListener('keydown',function(ev){if(ev.key==='Escape'&&M)closeM()});
render();
})();
"""
