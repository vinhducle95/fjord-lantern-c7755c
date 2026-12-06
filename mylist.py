"""My list: the user's own stocks, scored with the same radar score plus a plain-English read on each."""
import json
import os
import re

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "mylist.txt")
OK = re.compile(r"^[A-Z][A-Z0-9\-]{0,9}$")
FACTORS = ("momentum", "trend", "quality", "growth", "value", "risk")


def load(path=PATH):
    """Tickers from mylist.txt: separated by commas, spaces or new lines. Anything after # on a line is a comment."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        for tok in re.split(r"[\s,;]+", line.split("#", 1)[0]):
            t = tok.strip().upper().lstrip("$").replace(".", "-")
            if OK.match(t) and t not in out:
                out.append(t)
    return out[:60]


CSS = """
<style>
#ml-root .ml-edit{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:6px}
#ml-root .ml-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
#ml-root .ml-row input{font:inherit;padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);flex:1 1 220px;min-width:0}
#ml-root .ml-chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}
#ml-root .chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--soft);border-radius:999px;padding:3px 6px 3px 12px;font-weight:600}
#ml-root .chip button{font:inherit;border:0;background:none;color:var(--muted);cursor:pointer;font-size:16px;line-height:1;padding:0 6px}
#ml-root .chip button:hover{color:var(--neg)}
#ml-root .ml-state{color:var(--muted);font-size:14px;margin:4px 0 10px}
#ml-root .ml-state.dirty{color:var(--warn);font-weight:600}
#ml-root a.btn{text-decoration:none;display:inline-block}
#ml-root .ml-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px}
#ml-root .ml-card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:8px}
#ml-root .ml-h{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
#ml-root .ml-h b{font-family:var(--serif);font-size:21px}
#ml-root .ml-h .nm{display:block;color:var(--muted);font-size:13px}
#ml-root .ml-px{text-align:right;white-space:nowrap}
#ml-root .ml-verdict{margin:0;font-size:15px}
#ml-root .ml-setup{margin:0;font-size:14px;border-top:1px solid var(--line);padding-top:8px}
#ml-root .ml-f{display:grid;grid-template-columns:92px 1fr 70px;gap:8px;align-items:center;font-size:13px;color:var(--muted)}
#ml-root .ml-f i{display:block;height:7px;border-radius:4px;background:var(--soft);position:relative;overflow:hidden}
#ml-root .ml-f i:after{content:'';position:absolute;left:0;top:0;bottom:0;width:var(--w);background:var(--acc);border-radius:4px}
#ml-root .ml-f span:last-child{text-align:right;color:var(--ink)}
#ml-root .ml-hold{margin:0;font-size:13.5px;color:var(--muted)}
#ml-root .ml-bar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 12px}
#ml-root .ml-bar input,#ml-root .ml-bar select{font:inherit;padding:8px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);min-width:0}
#ml-root .ml-bar input{flex:1 1 200px}
#ml-root .ml-pills{display:flex;gap:6px;flex-wrap:wrap}
#ml-root .ml-pills button{font:inherit;font-size:14px;padding:6px 12px;border:1px solid var(--line);border-radius:999px;background:var(--soft);color:var(--ink);cursor:pointer}
#ml-root .ml-pills button[aria-pressed=true]{background:var(--acc);color:#fff;border-color:var(--acc)}
#ml-root .ml-count{color:var(--muted);font-size:14px;margin:0 0 10px}
#ml-root .ml-none{display:none}
</style>
"""

JS = """
<script>(function(){
var R=document.getElementById('ml-root');if(!R)return;
var D=JSON.parse(document.getElementById('ml-data').textContent);
var list=D.saved.slice(),inp=R.querySelector('#ml-in'),chips=R.querySelector('#ml-chips'),st=R.querySelector('#ml-state');
function clean(s){return s.split(/[\\s,;]+/).map(function(t){return t.trim().toUpperCase().replace(/^\\$/,'').replace(/\\./g,'-')}).filter(function(t){return /^[A-Z][A-Z0-9-]{0,9}$/.test(t)})}
function draw(){
  chips.innerHTML='';
  list.forEach(function(t,i){var c=document.createElement('span');c.className='chip';c.textContent=t;var b=document.createElement('button');b.type='button';b.setAttribute('aria-label','Remove '+t);b.textContent='\\u00d7';b.onclick=function(){list.splice(i,1);draw()};c.appendChild(b);chips.appendChild(c)});
  var dirty=list.join()!==D.saved.join();
  st.className='ml-state'+(dirty?' dirty':'');
  st.textContent=dirty?'Changes not saved yet. Press Copy, then Open the list on GitHub (steps below).':(list.length?list.length+' stock'+(list.length===1?'':'s')+' on your list.':'Your list is empty. Add a ticker to start.');
}
function add(){clean(inp.value).forEach(function(t){if(list.indexOf(t)<0&&list.length<60)list.push(t)});inp.value='';draw()}
R.querySelector('#ml-add').onclick=add;
inp.addEventListener('keydown',function(e){if(e.key==='Enter'){e.preventDefault();add()}});
R.querySelector('#ml-copy').onclick=function(){
  var txt='# My list. One ticker per line, or separated by commas.\\n'+list.join('\\n')+'\\n';
  function ok(){st.className='ml-state dirty';st.textContent='Copied. Now press Open the list on GitHub, select everything in the box, paste, and press Commit changes.'}
  if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(txt).then(ok,fallback)}else fallback();
  function fallback(){var a=document.createElement('textarea');a.value=txt;document.body.appendChild(a);a.select();try{document.execCommand('copy');ok()}catch(_){st.textContent='Could not copy. Select the list by hand: '+list.join(', ')}document.body.removeChild(a)}
};
draw();
var G=R.querySelector('#ml-grid');
if(G){
  var cs=[].slice.call(G.children),fi=R.querySelector('#ml-find'),so=R.querySelector('#ml-sort'),pl=R.querySelector('#ml-pills'),ct=R.querySelector('#ml-count'),nn=R.querySelector('#ml-none'),flt='all';
  function num(c,k){return parseFloat(c.getAttribute('data-'+k))||0}
  var cmp={score:function(a,b){return num(b,'score')-num(a,'score')},t:function(a,b){return a.getAttribute('data-t')<b.getAttribute('data-t')?-1:1},
    mom:function(a,b){return num(b,'mom')-num(a,'mom')},dd:function(a,b){return num(b,'dd')-num(a,'dd')},
    setup:function(a,b){return (num(b,'setup')-num(a,'setup'))||(num(b,'score')-num(a,'score'))}};
  function apply(){
    var q=fi.value.trim().toLowerCase(),n=0;
    cs.sort(cmp[so.value]);
    cs.forEach(function(c){
      var ok=(!q||c.getAttribute('data-q').indexOf(q)>-1)&&(flt==='all'||(flt==='setup'&&c.getAttribute('data-setup')==='1')||(flt==='held'&&c.getAttribute('data-held')==='1'));
      c.style.display=ok?'':'none';if(ok)n++;G.appendChild(c)});
    ct.textContent='Showing '+n+' of '+cs.length+' stocks';
    nn.style.display=n?'none':'block'}
  fi.addEventListener('input',apply);so.addEventListener('change',apply);
  pl.addEventListener('click',function(e){var b=e.target.closest('button');if(!b)return;flt=b.getAttribute('data-f');
    [].forEach.call(pl.children,function(x){x.setAttribute('aria-pressed',x===b?'true':'false')});apply()});
  apply();
}
})();</script>
"""


def _word(v):
    return "Strong" if v >= 0.66 else "Weak" if v <= 0.33 else "Average"


def _card(t, r, n_all, rad_all, setup, held, h):
    e, pct, money = h["e"], h["pct"], h["money"]
    nm, sec = str(r.get("shortName") or ""), str(r.get("sector") or "")
    uptrend = r.dist200 > 0 and r.golden == 1
    downtrend = r.dist200 < 0 and r.golden == 0
    trend = "in an uptrend" if uptrend else "in a downtrend" if downtrend else "in a mixed trend"
    better = (rad_all.score < r.score).mean() * 100
    grade = {5: "Top tier", 4: "Strong", 3: "Average", 2: "Below average", 1: "Weak"}[int(r.stars)]
    comp = sorted(((c, float(r[c])) for c in FACTORS), key=lambda x: -x[1])
    best = [c for c, v in comp[:2] if v >= 0.6]
    worst = [c for c, v in comp[::-1][:2] if v <= 0.4]
    verdict = (f"<b>{grade} overall.</b> Scores better than {better:.0f}% of the {n_all:,} stocks the radar covers. It is {trend}, "
               f"{pct(r.mom_6, 0)} over 6 months and {abs(r.dd) * 100:.0f}% below its 52-week high.")
    if best:
        verdict += f" Best at {' and '.join(best)}."
    if worst:
        verdict += f" Weakest at {' and '.join(worst)}."
    ema20 = r.price / (1 + r.dist_ema20)
    if setup is not None:
        kind = "call" if setup["right"] == "call" else "put"
        setup_html = f"<b>Setup today: {kind}.</b> {e(setup['reason'])}."
    elif uptrend:
        setup_html = (f"<b>No entry setup today.</b> It is in an uptrend but has not pulled back. A dip toward ${ema20:,.2f} "
                      f"(its 20-day average) would make it a call setup.")
    elif downtrend:
        setup_html = (f"<b>No entry setup today.</b> It is in a downtrend. A bounce toward ${ema20:,.2f} "
                      f"(its 20-day average) would make it a put setup.")
    else:
        setup_html = "<b>No entry setup today.</b> The trend is mixed, so the trader stays out."
    bars = "".join(f"<div class='ml-f'><span>{c.capitalize()}</span><i style='--w:{max(float(r[c]), 0.04) * 100:.0f}%'></i>"
                   f"<span>{_word(float(r[c]))}</span></div>" for c in FACTORS)
    hold = f"<p class='ml-hold'>My trader holds: {e(held)}.</p>" if held else ""
    attrs = (f"data-t='{e(t)}' data-q='{e((t + ' ' + nm + ' ' + sec).lower())}' data-score='{float(r.score):.2f}' "
             f"data-mom='{float(r.mom_6):.4f}' data-dd='{float(r.dd):.4f}' data-setup='{1 if setup is not None else 0}' data-held='{1 if held else 0}'")
    return (f"<div class='ml-card' {attrs}><div class='ml-h'><div><b>{e(t)}</b><span class='nm'>{e(nm)}{' · ' + e(sec) if sec else ''}</span></div>"
            f"<div class='ml-px'>${r.price:,.2f}<br>{h['score_pill'](r.score)} {h['stars'](r.stars)}</div></div>"
            f"<p class='ml-verdict'>{verdict}</p>{bars}<p class='ml-setup'>{setup_html}</p>{hold}</div>")


def render(con, cfg, rad_all, custom, px_cols, h, my_setups, repo=None):
    """HTML for the My list tab."""
    e, sec = h["e"], h["section"]
    repo = repo or os.environ.get("GITHUB_REPOSITORY") or "vinhducle95/fjord-lantern-c7755c"
    got = [t for t in custom if t in rad_all.index]
    miss = [t for t in custom if t not in rad_all.index]
    setups = {}
    if got:
        try:
            s = my_setups(rad_all.loc[got])
            setups = {t: dict(right=x.right, reason=x.reason) for t, x in s.iterrows()}
        except Exception:
            setups = {}
    held = {}
    try:
        for t, strike, right, last, entry in con.execute("SELECT ticker, strike, right, last, entry FROM my_trades WHERE status='open'"):
            held[t] = f"{t} ${strike:g} {'Call' if right == 'call' else 'Put'}, {h['pct'](last / entry - 1)} so far"
    except Exception:
        pass
    n_all = len(rad_all)
    cards = "".join(_card(t, rad_all.loc[t], n_all, rad_all, setups.get(t), held.get(t), h)
                    for t in sorted(got, key=lambda t: -rad_all.loc[t, "score"]))
    if not custom:
        cards = ("<div class='empty'><b>Your list is empty.</b><span>Type a ticker above, press Add, then save the list. "
                 "Each stock you add gets scored and explained here.</span></div>")
    elif cards:
        bar = ("<div class='ml-bar'><input id='ml-find' type='search' placeholder='Find a stock: ticker, name or sector' "
               "aria-label='Find a stock' autocomplete='off'>"
               "<select id='ml-sort' aria-label='Sort by'>"
               "<option value='score'>Sort: highest score</option><option value='t'>Sort: ticker A to Z</option>"
               "<option value='mom'>Sort: best 6-month move</option><option value='dd'>Sort: closest to 52-week high</option>"
               "<option value='setup'>Sort: setup today first</option></select>"
               "<div class='ml-pills' id='ml-pills'><button type='button' data-f='all' aria-pressed='true'>All</button>"
               "<button type='button' data-f='setup' aria-pressed='false'>Setup today</button>"
               "<button type='button' data-f='held' aria-pressed='false'>My trader holds</button></div></div>"
               "<p class='ml-count' id='ml-count'></p>")
        cards = (bar + f"<div class='ml-grid' id='ml-grid'>{cards}</div>"
                 "<p class='note ml-none' id='ml-none'><b>No matches.</b> Clear the search or pick All.</p>")
    if miss:
        why = lambda t: ("it has less than a year of price history" if t in px_cols else "no price data was found, so check the symbol")
        cards += ("<p class='note'><b>Could not score:</b> " + "; ".join(f"{e(t)} ({why(t)})" for t in miss) + ".</p>")
    editor = (
        "<div class='ml-edit'><div class='ml-row'><input id='ml-in' type='text' placeholder='Add tickers, like AAPL, NVDA, SOFI' "
        "aria-label='Add tickers' autocapitalize='characters' autocomplete='off'><button type='button' class='btn' id='ml-add'>Add</button></div>"
        "<div class='ml-chips' id='ml-chips'></div><div class='ml-state' id='ml-state'></div>"
        "<div class='ml-row'><button type='button' class='btn' id='ml-copy'>Copy the new list</button>"
        f"<a class='btn ghost' id='ml-open' target='_blank' rel='noopener' href='https://github.com/{e(repo)}/edit/main/mylist.txt'>Open the list on GitHub</a></div>"
        "<p class='note'>To save: add or remove stocks, press <b>Copy the new list</b>, press <b>Open the list on GitHub</b>, select everything in "
        "the box, paste, and press <b>Commit changes</b> twice. The site rebuilds by itself in about two minutes. "
        "Trades on newly added stocks start with the next weekday update.</p></div>")
    data = json.dumps({"saved": custom}).replace("</", "<\\/")
    return ("<div id='ml-root'>" + CSS
            + sec("My list", "Your own stocks, scored with the same radar score as the rest of the market, plus a plain-English read. "
                  "The My trader tab trades only these.", editor)
            + sec("How each one looks", "Highest score first. The bars show where each stock ranks against the whole radar.", cards)
            + f"<script type='application/json' id='ml-data'>{data}</script>" + JS + "</div>")
