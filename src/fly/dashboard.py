"""One self-contained HTML page from saved vault and state data. No live searches, no LLM.

`collect()` gathers facts (deterministic); `render()` turns them into HTML.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from html import escape
from pathlib import Path

from . import fareview, itinerary
from .appstyle import CSS, ICON, JS
from .config import ROOT

STATE = ROOT / "state"
OUT = STATE / "dashboard" / "index.html"
AU = {"MEL", "SYD", "ADL", "PER", "BNE", "CBR", "OOL", "HBA", "CNS", "DRW", "AKL"}
AU_ORDER = ["MEL", "AVV", "SYD", "PER", "BNE", "ADL", "CBR", "OOL", "AKL", "WLG", "CHC"]
PTS = re.compile(r"\(([^,()]+(?:\([^)]*\))?), ([\d,]+) pts\)")


def _json(name, default):
    p = STATE / f"{name}.json"
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except json.JSONDecodeError:
        return default


def points_needed(out: str, back: str, pax: int = 2) -> dict[str, int]:
    """'(Program, 130,000 pts)' mentions in a trip description → points per program for everyone."""
    need: dict[str, int] = {}
    for prog, pts in PTS.findall(f"{out} {back}"):
        need[prog] = need.get(prog, 0) + int(pts.replace(",", "")) * pax
    return need


def best_return(outs, backs, min_stay: int, max_stay: int, top: int = 200):
    """Cheapest out + back pair whose stay is within the rules. outs/backs: (total_pp, depart 'YYYY-MM-DD', desc)."""
    best = None
    for o in sorted(outs)[:top]:
        for b in sorted(backs)[:top]:
            stay = (dt.date.fromisoformat(b[1][:10]) - dt.date.fromisoformat(o[1][:10])).days
            if min_stay <= stay <= max_stay and (best is None or o[0] + b[0] < best["total"]):
                best = {"total": round(o[0] + b[0], 2), "stay": stay, "out": o[2], "back": b[2]}
    return best


def _allowance(agent) -> list[tuple[str, int, int]]:
    """(name, used, cap) of the two search services that have limits."""
    from . import ignav
    u, month = _json("serpapi_usage", {}), dt.date.today().strftime("%Y-%m")
    plan = int(_json("serpapi_plan", {}).get("searches_per_month") or 250)
    return [("Date scans and live checks (Ignav, one-off allowance)", ignav.usage()["total"], ignav.config(agent.s)["total_cap"]),
            ("Google Flights searches this month", u.get("used", 0) if u.get("month") == month else 0, int(plan * 0.9))]


def collect(agent) -> dict:
    rules = agent.rules()
    programs = {t: post for t, (_, post) in agent.programs().items()}
    awards = _json("awards_latest", [])
    hb = _json("heartbeat", {})
    err = STATE / "last_error.txt"
    trips = []
    for r in _json("round_trip_best", [])[:8]:
        need = points_needed(r.get("out", ""), r.get("back", ""))
        funding = []
        for prog, n in need.items():
            post = programs.get(prog) or {}
            cap = post.get("buy_cap_per_year")
            funding.append({"program": prog, "need": n, "cap": cap,
                            "fits": None if not cap else n <= 2 * int(cap)})
        trips.append({**r, "funding": funding})
    # the long sector to or from Australia is the scarce part; Europe–Asia legs are plentiful
    pool = [a for a in awards if (a.get("seats") or 0) >= 2 and (a.get("origin") in AU) != (a.get("dest") in AU)]
    goals = {("out" if g.get("outbound_window") else "back"): g for g in agent.goals()}
    win = {"out": goals.get("out", {}).get("outbound_window"), "back": goals.get("back", {}).get("return_window")}

    def inside(a):
        w = win["out" if a.get("origin") in AU else "back"]
        return bool(w) and str(w[0])[:10] <= a.get("date", "") <= str(w[1])[:10]
    overdue, manual = agent.source_schedule()
    outside = sum(1 for a in pool if not inside(a))
    pool = [a for a in pool if inside(a)]
    pool.sort(key=lambda a: (a.get("points_pp") or 1e9, a.get("date", "")))
    return {
        "built": dt.datetime.now().isoformat(timespec="minutes"),
        "last_run": hb.get("last_run"),
        "last_error": (dt.datetime.fromtimestamp(err.stat().st_mtime).isoformat(timespec="minutes"),
                       err.read_text().strip().splitlines()[-1][:200]) if err.exists() and err.read_text().strip() else None,
        "overdue": overdue,
        "manual": manual,
        "cash_health": _json("cash_health", {}),
        "target_return": float(rules.get("green_return_max_aud_pp", 5000)),
        "target_oneway": float(rules.get("notify_max_aud_pp", 2500)),
        "cash_range": rules.get("cash_business_return_range_aud_pp") or [7000, 12000],
        "trips": trips,
        "best_case": _json("best_case", {}),
        "watch": _json("trip_watch", {}).get("lines", []),
        "fares": fareview.collect(agent),
        "allowance": _allowance(agent),
        "ignav_days": _json("ignav_usage", {}).get("days", {}),
        "needed": _json("price_needed", {}),
        "promos": agent.live_promos(),
        "promo_best": _json("promo_best", {}).get("best", {}),
        "programs": [
            {"title": t, "base": p.get("base_price_aud_per_1000"), "now": agent.price_aud_per_1000(p),
             "best": min([h["price_aud_per_1000"] for h in p.get("promo_history") or [] if h.get("price_aud_per_1000")],
                         default=None),
             "cap_tx": p.get("buy_cap_per_transaction"), "cap_yr": p.get("buy_cap_per_year"),
             "owned": p.get("owned"), "account": p.get("account_status"), "checked": p.get("buy_price_checked")}
            for t, p in sorted(programs.items()) if p.get("base_price_aud_per_1000") or p.get("owned")
        ],
        "awards": pool[:25],
        "awards_total": len(awards),
        "awards_outside": outside,
        "windows": {k: [str(x)[:10] for x in v] if v else None for k, v in win.items()},
        "todo": (agent.v.root / "To do.md").read_text() if (agent.v.root / "To do.md").exists() else "",
    }


# ---------------------------------------------------------------- render
def _money(v) -> str:
    return f"A${v:,.0f}" if v is not None else "—"


def _per1000(v) -> str:
    return f"A${v:,.2f}" if v else "—"


def _promo_trip(best, target, covered) -> str:
    if not covered:
        return '<div class="muted">⚠️ no award prices in the sweep for this program</div>'
    if not best:
        return '<div class="muted">No complete trip uses it yet</div>'
    ok = best[0] <= target
    return (f'<div class="{"good" if ok else "muted"}">{"✅" if ok else "❌"} best trip with it ≈{_money(best[0])} pp one way'
            f'{"" if ok else f" (target {_money(target)})"}</div><div class="small muted">{escape(best[1][:160])}</div>')


def _status(total: float, target: float, watch: float) -> tuple[str, str, str]:
    if total <= target:
        return "good", "🟢", "Meets target"
    if total <= watch:
        return "warning", "🟡", "Close"
    return "serious", "🔴", "Above target"


def _ago(iso: str | None) -> str:
    if not iso:
        return "never"
    mins = int((dt.datetime.now() - dt.datetime.fromisoformat(str(iso)[:19])).total_seconds() // 60)
    return f"{mins} min ago" if mins < 90 else f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} days ago"


def _todo(md: str) -> str:
    out, section = [], None
    for line in md.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            out.append(f"<h3>{escape(section)}</h3>")
        elif line.startswith(("- [ ]", "- [x]")):
            done = line.startswith("- [x]")
            text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(line[5:].strip()))
            out.append(f'<p class="todo{" done" if done else ""}">{"☑" if done else "☐"} {text}</p>')
    return "".join(out) or '<p class="muted">Nothing open.</p>'


def cash_status(rows):
    priced = sum(v.get("status") == "priced" for v in rows.values())
    empty = [k for k, v in rows.items() if v.get("status") == "empty"]
    errors = [f"{k} ({v['status']})" for k, v in rows.items() if v.get("status") not in ("priced", "empty", None)]
    summary = f"Cash searches · {priced} of {len(rows)} priced"
    if empty:
        summary += f" · {len(empty)} without a matching fare"
    if errors:
        summary += " · errors " + escape(", ".join(errors))
    detail = ""
    if empty:
        detail = "<details><summary>Unpriced searches</summary>" + escape(", ".join(empty)) + "</details>"
    return f'<li class="{"warning" if errors else "muted"}">{summary}{detail}</li>'


def render(d: dict) -> str:
    tr, watch_pp = d["target_return"], d["cash_range"][0]
    # Health
    health = []
    run_age = _ago(d["last_run"])
    stale = not d["last_run"] or (dt.datetime.now() - dt.datetime.fromisoformat(d["last_run"][:19])).total_seconds() > 8 * 3600
    health.append(f'<li class="{"serious" if stale else "good"}">{"⚠️" if stale else "✅"} Last run {run_age}'
                  f' <span class="muted">({escape(str(d["last_run"]))})</span></li>')
    if d["overdue"]:
        health.append(f'<li><details><summary>{len(d["overdue"])} points pages are waiting for their next check (6 per run)</summary>'
                      f'{escape(", ".join(d["overdue"]))}</details></li>')
    if d.get("manual"):
        details = "".join(f"<li>{escape(k)} · {escape(v)}</li>" for k, v in d["manual"].items())
        health.append(f'<li><details><summary>{len(d["manual"])} points pages fly cannot read by itself'
                      f'</summary><ul>{details}</ul></details></li>')
    health.append(cash_status(d["cash_health"]))
    if d["last_error"]:
        health.append(f'<li class="muted">Last problem {escape(d["last_error"][0])}: <code>{escape(d["last_error"][1])}</code></li>')

    # Promos
    promo_html = "".join(
        f'<div class="card promo"><div class="big">A${p.price:.2f}<small>/1000</small></div>'
        f'<div><b>{escape(p.program)}</b></div>'
        f'<div class="muted">{f"{p.off_base:.0%} below normal A${p.base:.2f}" if p.off_base else "normal price unknown"}'
        f'{f" · best seen A${p.best:.2f}" if p.best else ""}</div>'
        f'<div class="{"serious" if p.days_left <= 2 else "warning"}">⏱ ends {p.valid_to:%-d %b} · '
        f'{p.days_left} day{"s" if p.days_left != 1 else ""} left</div>'
        + _promo_trip(d["promo_best"].get(p.program), d["target_oneway"], p.covered)
        + (f'<a href="{escape(p.source)}" target="_blank" rel="noopener">source</a>' if p.source else "")
        + "</div>"
        for p in d["promos"]) or '<p class="muted">No sales running.</p>'

    # Trips
    trip_rows = []
    for t in d["trips"]:
        cls, icon, word = _status(t["total"], tr, watch_pp)
        fund = "<br>".join(
            f'{escape(f["program"])}: {f["need"]:,} for two'
            + ("" if f["cap"] is None else f' · cap {int(f["cap"]):,}/yr per account'
               + (" ✅" if f["fits"] else " ⚠️ needs more than 2 accounts"))
            for f in t["funding"])
        trip_rows.append(
            f'<tr><td class="{cls}">{icon} {word}</td><td class="num"><b>{_money(t["total"])}</b></td><td class="num">{_money(t.get("sale"))}</td>'
            f'<td>{escape(t["out"])}</td><td>{escape(t["back"])}</td><td class="num">{t.get("stay", "")}</td>'
            f'<td class="small">{fund}</td><td class="small">{"<br>".join(escape(x) for x in t.get("doubts", [])) or "—"}</td></tr>')
    trips = ("<table><tr><th>Status</th><th>Return pp, today</th><th>In a typical sale</th><th>Out</th><th>Back</th><th>Days</th>"
             f"<th>Points to fund</th><th>Not known yet</th></tr>{''.join(trip_rows)}</table>") if trip_rows else '<p class="muted">No complete trips yet.</p>'
    ever = (d["best_case"].get("best_ever") or {}).get("total")
    typical = d["best_case"].get("typical") or {}
    sale_text = f'In a typical sale the cheapest pair fly knows of would cost {_money(typical["total"])}: {escape(typical["out"])}; home {escape(typical["back"])}. ' if typical else ""

    # Programs
    prog_rows = "".join(
        f'<tr><td>{escape(p["title"])}{" ⭐" if p["owned"] else ""}</td><td class="num">{_per1000(p["now"])}</td>'
        f'<td class="num">{_per1000(p["base"])}</td><td class="num">{_per1000(p["best"])}</td>'
        f'<td class="num">{f"{int(p["cap_tx"]):,}" if p["cap_tx"] else "—"}</td><td class="num">{f"{int(p["cap_yr"]):,}" if p["cap_yr"] else "—"}</td>'
        f'<td class="small muted">{escape(str(p["account"] or ""))[:140]}</td></tr>'
        for p in sorted(d["programs"], key=lambda p: (p["now"] or 1e9)))

    awards = "".join(
        f'<tr><td>{escape(a.get("date", ""))}</td><td>{escape(a.get("origin", ""))}→{escape(a.get("dest", ""))}</td>'
        f'<td>{escape(a.get("source", ""))}</td><td class="num">{a.get("points_pp", 0):,}</td>'
        f'<td class="num">{a.get("seats")}</td><td>{escape(a.get("airlines", ""))}</td></tr>'
        for a in d["awards"])
    watch = "".join(f"<li>{escape(w)}</li>" for w in d["watch"]) or '<li class="muted">Nothing on watch.</li>'

    need_rows = "".join(
        f'<tr><td>{escape(p)}</td><td class="num">{_per1000(x["need"]) if x["need"] > 0 else "not possible"}</td>'
        f'<td class="small">{escape(x["trip"])}</td></tr>'
        for p, x in sorted(d["needed"].items(), key=lambda kv: -kv[1]["need"]))

    fv = d["fares"]
    lead = next((v for v in fv["returns"] if v["confirmed"]), fv["returns"][0] if fv["returns"] else None)
    cards = "".join(fareview.card(v, tr, v is lead) for v in fv["returns"])
    cards += "".join(fareview.card(v, d["target_oneway"]) for v in fv["oneways"])
    cards += "".join(fareview.card(v, tr) for v in fv["hidden"])
    codes = [c for c in AU_ORDER if any(v["from"] == c for v in [*fv["returns"], *fv["oneways"], *fv["hidden"]])]
    dests = sorted({x[0][4:] for x in fv["days"]}, key=itinerary.city)
    opt = lambda c: f'<option value="{c}">{escape(itinerary.city(c))}</option>'
    first = dt.date.fromisoformat(fv["window"][0]) if fv["window"] else None
    n = (dt.date.fromisoformat(fv["window"][1]) - first).days + 1 if first else 0
    data = {"target": tr, "days": fv["days"], "dates": [str(first + dt.timedelta(days=i)) for i in range(n)],
            "from": [c for c in AU_ORDER if any(x[0][:3] == c for x in fv["days"])],
            "city": {c: itinerary.city(c) for x in fv["days"] for c in x[0].split("-")}}
    if lead:
        gap = lead["pp"] - tr
        head = f"The best {"confirmed business trip" if lead["confirmed"] else "trip"} is {_money(lead['pp'])} per person" + (", under your target" if gap <= 0 else f", {_money(gap)} above your target")
    else:
        head = "No real fare fits your dates and stops yet"
    near = next((v for v in fv["returns"] if v["from"] in itinerary.HOME), None)
    unsure = lambda v: "" if v["confirmed"] else ", with business not confirmed on every flight"
    local = ""
    if lead and not lead["confirmed"]:
        local = "<p>Business is not confirmed on every flight of this trip.</p>"
    elif lead and fv["returns"][0] is not lead:
        v = fv["returns"][0]
        local = f"<p>{escape(itinerary.city(v['from']))} – {escape(itinerary.city(v['to']))} at {_money(v['pp'])} is cheaper, but business is not confirmed on every flight.</p>"
    if lead and near and near is not lead:
        local += f"<p>Leaving from Melbourne itself, the best is {_money(near['pp'])} per person to {escape(itinerary.city(near['to']))}{unsure(near)}.</p>"
    _, used, cap = d["allowance"][0]
    recent = [n for day, n in sorted(d["ignav_days"].items()) if day < str(dt.date.today())][-2:]
    pace = sum(recent) / len(recent) if recent else 0
    lasts = ""
    if pace and cap > used:
        lasts = f'<p class="small muted">At the recent pace the one-off allowance lasts about {round((cap - used) / pace)} more days. After that fly searches with Google Flights only, which covers far fewer dates.</p>'
    elif cap <= used:
        lasts = '<p class="small warning">The one-off allowance is used up. fly now searches with Google Flights only, and Check now is off.</p>'
    meters = "".join(f'<p class="small">{escape(name)}: {used:,} of {cap:,}</p><div class="meter"><i style="width:{min(100, used / cap * 100 if cap else 0):.0f}%"></i></div>'
                     for name, used, cap in d["allowance"])
    trouble = '<p class="serious">The regular run has not finished for a while. See Status.</p>' if stale else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-title" content="fly">
<title>fly · trips</title>{ICON}
<style>
{CSS}
</style></head><body data-csrf="<!--csrf-->"><main>
<!--nav-->
<header class="top"><h1>{head}</h1>
<p>Business class for two, Australia to Europe and back, on one booking. Last search {_ago(d["last_run"])}.</p>{local}{trouble}
{fareview.scale(lead and lead["pp"], tr, d["cash_range"])}</header>
<div class="tabs" role="tablist" aria-label="Views">
<button role="tab" data-tab="fares" aria-controls="t-fares">Trips</button><button role="tab" data-tab="days" aria-controls="t-days">When to fly</button>
<button role="tab" data-tab="points" aria-controls="t-points">Points</button><button role="tab" data-tab="status" aria-controls="t-status">Status</button></div>

<div class="tab" id="t-fares" role="tabpanel" aria-label="Trips">
<div class="filters"><label>Leaving from<select id="f-from"><option value="">Anywhere</option>{"".join(opt(c) for c in codes)}</select></label>
<label>Show<select id="f-kind"><option value="best">Best trip per route</option><option value="return">All return trips</option><option value="oneway">One-way tickets</option><option value="saved">Saved</option><option value="hidden">Hidden</option></select></label>
<label>Sort by<select id="f-sort"><option value="pp">Price</option><option value="min">Travel time</option></select></label>
<label class="chk"><input type="checkbox" id="f-wide"> Only wide-body jets on long flights</label></div>
{cards}<p id="none" class="muted" hidden>Nothing here with these filters.</p><button id="more" class="ghost" hidden>Show all</button></div>

<div class="tab" id="t-days" role="tabpanel" aria-label="When to fly">
<section><h2>Cheapest return by departure day</h2>
<p class="muted">Thousands of A$ per person. Underlined prices are real fares. The rest are listed prices, which usually turn out about {fv.get("usual", 0):.0%} higher. Pick a day to see its trips.</p>
<div class="filters"><label>To<select id="d-to"><option value="">Anywhere in Europe</option>{"".join(opt(c) for c in dests)}</select></label></div>
<div style="overflow-x:auto"><table class="grid" id="days"></table></div>
<div class="key">{"".join(f'<span><i class="b{i}"></i>{x}</span>' for i, x in enumerate([f"up to {_money(tr)}", f"to {_money(tr + 1000)}", f"to {_money(tr + 2000)}", f"to {_money(tr + 3000)}", f"to {_money(tr + 5000)}", "more"], 1))}</div>
<div id="picks" aria-live="polite"></div></section></div>

<div class="tab" id="t-points" role="tabpanel" aria-label="Points">
<section><h2>Points sales running now</h2><div class="cards">{promo_html}</div></section>
<section><h2>Best return trips with points</h2><p class="muted">Both prices assume you buy every point. {sale_text}If every program had its best-ever sale at once, the same seats would cost {_money(ever)} per person.</p>{trips}
<p class="small muted">Assumes two accounts, one each. Check balances, limits and prices before buying points.</p></section>
<section><h2>Points price needed to reach {_money(d["target_oneway"])} one way</h2>
<table><tr><th>Program</th><th class="num">A$ per 1,000</th><th>For this trip</th></tr>{need_rows}</table></section>
<section><details><summary>Award seats to and from Australia, two or more seats ({len(d["awards"])} lowest)</summary>
<p class="small muted">Out {" to ".join(d["windows"]["out"] or ["?"])}, home {" to ".join(d["windows"]["back"] or ["?"])}. {d["awards_outside"]} more outside these dates are in Obsidian, Award Space Latest.</p>
<table><tr><th>Date</th><th>Route</th><th>Program</th><th class="num">Points each</th><th class="num">Seats</th><th>Airlines</th></tr>{awards}</table></details></section>
<section><details><summary>All programs: price per 1,000 points</summary>
<table><tr><th>Program</th><th class="num">Now</th><th class="num">Normal</th><th class="num">Best seen</th><th class="num">Limit / purchase</th><th class="num">Limit / year</th><th>Account</th></tr>{prog_rows}</table>
<p class="small muted">⭐ = you hold an account.</p></details></section></div>

<div class="tab" id="t-status" role="tabpanel" aria-label="Status">
<section><h2>Search health</h2><ul>{"".join(health)}</ul></section>
<section><h2>Search allowance</h2>{meters}{lasts}</section>
<section><h2>Being watched</h2><ul>{watch}</ul></section>
<section><h2>To do</h2>{_todo(d["todo"])}</section></div>
</main>
<script type="application/json" id="data">{fareview.script_json(data)}</script>
<script>{JS}</script></body></html>"""


def live(agent, nav: str, token: str) -> str:
    """The page for a signed-in person, from the data as it is now."""
    return render(collect(agent)).replace("<!--nav-->", nav, 1).replace("<!--csrf-->", escape(token, quote=True), 1)


def build(agent, out: Path = OUT) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(collect(agent)).replace("<!--csrf-->", ""), encoding="utf-8")
    return out
