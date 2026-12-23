"""One self-contained HTML page from saved vault and state data. No live searches, no LLM.

`collect()` gathers facts (deterministic); `render()` turns them into HTML.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from html import escape
from pathlib import Path

from .config import ROOT

STATE = ROOT / "state"
OUT = STATE / "dashboard" / "index.html"
AU = {"MEL", "SYD", "ADL", "PER", "BNE", "CBR", "OOL", "HBA", "CNS", "DRW", "AKL"}
PTS = re.compile(r"\(([^,()]+(?:\([^)]*\))?), ([\d,]+) pts\)")


def _json(name, default):
    p = STATE / f"{name}.json"
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except json.JSONDecodeError:
        return default


def _jsonl(name):
    p = STATE / f"{name}.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def points_needed(out: str, back: str, pax: int = 2) -> dict[str, int]:
    """'(Program, 130,000 pts)' mentions in a trip description → points per program for everyone."""
    need: dict[str, int] = {}
    for prog, pts in PTS.findall(f"{out} {back}"):
        need[prog] = need.get(prog, 0) + int(pts.replace(",", "")) * pax
    return need


def cash_trend(rows: list[dict], europe: set[str]) -> list[tuple[str, float, str]]:
    """Cheapest cash business return pp Australia⇄Europe, per day observed: (day, A$ pp, route)."""
    best: dict[str, tuple[float, str]] = {}
    for r in rows:
        if r.get("kind") == "calendar_rt" and r.get("total_aud") and r.get("route", "")[:3] in AU \
                and r["route"][4:7] in europe:
            pp, route = r["total_aud"] / (r.get("pax") or 2), r["route"]
        else:
            continue
        day = str(r.get("observed_at", ""))[:10]
        if day and (day not in best or pp < best[day][0]):
            best[day] = (pp, route)
    return [(d, *best[d]) for d in sorted(best)]


def best_return(outs, backs, min_stay: int, max_stay: int, top: int = 200):
    """Cheapest out + back pair whose stay is within the rules. outs/backs: (total_pp, depart 'YYYY-MM-DD', desc)."""
    best = None
    for o in sorted(outs)[:top]:
        for b in sorted(backs)[:top]:
            stay = (dt.date.fromisoformat(b[1][:10]) - dt.date.fromisoformat(o[1][:10])).days
            if min_stay <= stay <= max_stay and (best is None or o[0] + b[0] < best["total"]):
                best = {"total": round(o[0] + b[0], 2), "stay": stay, "out": o[2], "back": b[2]}
    return best


def _fares(agent) -> list[dict]:
    from . import fares
    from .cash import CashWatcher
    prefs = CashWatcher(agent).prefs()
    if not (prefs["out_window"] and prefs["back_window"]):
        return []
    return [{"text": fares.describe(f), "url": f.get("buy_url") or f["source"], "seller": f.get("seller") or "", "checked": f["last_checked"][:10], "by": f["by"],
             "google": bool(f.get("google_at"))} for f in fares.ranked(_json("best_fares", {}), prefs, agent.rules())[:8]]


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
        "fares": _fares(agent),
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
        "trend": cash_trend(_jsonl("cash_fares"), set(rules.get("europe_airports") or {})),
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


def _chart(trend, target) -> str:
    if len(trend) < 2:
        return '<p class="muted">Not enough history yet for a trend.</p>'
    w, h, pl, pr, pt, pb = 720, 220, 56, 16, 16, 28
    ys = [p for _, p, _ in trend] + [target]
    lo, hi = min(ys) * 0.9, max(ys) * 1.05
    x = lambda i: pl + i * (w - pl - pr) / (len(trend) - 1)
    y = lambda v: pt + (hi - v) * (h - pt - pb) / (hi - lo)
    ticks = [lo + (hi - lo) * k / 4 for k in range(5)]
    grid = "".join(f'<line x1="{pl}" x2="{w - pr}" y1="{y(t):.1f}" y2="{y(t):.1f}" class="grid"/>'
                   f'<text x="{pl - 6}" y="{y(t) + 4:.1f}" class="axis" text-anchor="end">{t / 1000:.1f}k</text>'
                   for t in ticks)
    path = " ".join(f"{'M' if i == 0 else 'L'}{x(i):.1f},{y(p):.1f}" for i, (_, p, _) in enumerate(trend))
    dots = "".join(
        f'<circle cx="{x(i):.1f}" cy="{y(p):.1f}" r="4" class="dot"/>'
        f'<circle cx="{x(i):.1f}" cy="{y(p):.1f}" r="12" class="hit" '
        f'data-tip="{escape(d)} · {_money(p)} pp · {escape(r)}"/>'
        for i, (d, p, r) in enumerate(trend))
    labels = (f'<text x="{x(0):.1f}" y="{h - 8}" class="axis">{trend[0][0][5:]}</text>'
              f'<text x="{x(len(trend) - 1):.1f}" y="{h - 8}" class="axis" text-anchor="end">{trend[-1][0][5:]}</text>')
    tgt = (f'<line x1="{pl}" x2="{w - pr}" y1="{y(target):.1f}" y2="{y(target):.1f}" class="target"/>'
           f'<text x="{w - pr}" y="{y(target) - 6:.1f}" class="axis" text-anchor="end">target {_money(target)} pp</text>')
    last = trend[-1]
    end = (f'<text x="{x(len(trend) - 1) - 8:.1f}" y="{y(last[1]) - 10:.1f}" class="lbl" text-anchor="end">'
           f'{_money(last[1])}</text>')
    table = "".join(f"<tr><td>{escape(d)}</td><td class=num>{_money(p)}</td><td>{escape(r)}</td></tr>"
                    for d, p, r in reversed(trend))
    return (f'<div class="chart"><svg viewBox="0 0 {w} {h}" role="img" aria-label="Cheapest cash business return '
            f'per person by day">{grid}{tgt}<path d="{path}" class="line"/>{dots}{labels}{end}</svg>'
            f'<div class="tip" hidden></div></div>'
            f'<details><summary>Table view</summary><table><tr><th>Day</th><th>A$ pp</th><th>Route</th></tr>'
            f'{table}</table></details>')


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


CSS = """:root{color-scheme:light;--bg:#f6f5f2;--card:#fff;--ink:#191919;--ink2:#666;--line:#e3e1dc;--s1:#257de0;
--good:#0a7d22;--warn:#a36a00;--bad:#c62f30}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#121212;--card:#191919;--ink:#efefef;--ink2:#9c9c9c;
--line:#2c2c2c;--s1:#338ced;--good:#3fbf55;--warn:#e0a83a;--bad:#eb6263}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 -apple-system,system-ui,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:1180px;margin:0 auto;padding:20px}h1{font-size:22px;margin:0}h2{font-size:16px;margin:0 0 10px}
h3{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:var(--ink2);margin:12px 0 4px}
header{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px;margin-bottom:16px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-bottom:16px;overflow-x:auto}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px}.grid2 section{margin:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.kpi .v{font-size:24px;font-weight:600}.kpi .k{color:var(--ink2);font-size:13px}
.cards{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(290px,1fr))}.card{border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.big{font-size:22px;font-weight:600}.big small{font-size:13px;color:var(--ink2);font-weight:400}
table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--ink2);font-weight:500}.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.small{font-size:12px}.muted{color:var(--ink2)}.good{color:var(--good)}.warning{color:var(--warn)}.serious{color:var(--bad)}
ul{margin:0;padding-left:18px}li{margin:3px 0}.todo{margin:4px 0;font-size:14px}.todo.done{color:var(--ink2);text-decoration:line-through}
code{font-size:12px;word-break:break-all}a{color:var(--s1)}summary{cursor:pointer;color:var(--ink2);font-size:13px;margin-top:8px}
.chart{position:relative}svg{width:100%;height:auto;display:block}.grid{stroke:var(--line);stroke-width:1}
.axis{fill:var(--ink2);font-size:11px}.lbl{fill:var(--ink);font-size:12px;font-weight:600}
.line{fill:none;stroke:var(--s1);stroke-width:2;stroke-linejoin:round}.dot{fill:var(--s1);stroke:var(--card);stroke-width:2}
.hit{fill:transparent;cursor:crosshair}.target{stroke:var(--good);stroke-width:1.5;stroke-dasharray:4 4}
.tip{position:absolute;pointer-events:none;background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:4px 8px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,.12);white-space:nowrap}
"""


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
        health.append(f'<li class="warning">⏳ {len(d["overdue"])} sources overdue: '
                      f'{escape(", ".join(d["overdue"][:8]))}{" …" if len(d["overdue"]) > 8 else ""}</li>')
    if d.get("manual"):
        details = "".join(f"<li>{escape(k)} · {escape(v)}</li>" for k, v in d["manual"].items())
        health.append(f'<li><details><summary>{len(d["manual"])} sources need setup or manual review'
                      f'</summary><ul>{details}</ul></details></li>')
    health.append(cash_status(d["cash_health"]))
    if d["last_error"]:
        health.append(f'<li class="muted">Last error {escape(d["last_error"][0])}: <code>{escape(d["last_error"][1])}</code></li>')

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
            f'<tr><td class="{cls}">{icon} {word}</td><td class="num"><b>{_money(t["total"])}</b></td>'
            f'<td>{escape(t["out"])}</td><td>{escape(t["back"])}</td><td class="num">{t.get("stay", "")}</td>'
            f'<td class="small">{fund}</td></tr>')
    trips = ("<table><tr><th>Status</th><th>Return pp</th><th>Out</th><th>Back</th><th>Days</th>"
             f"<th>Points to fund</th></tr>{''.join(trip_rows)}</table>") if trip_rows else '<p class="muted">No complete trips yet.</p>'
    bc = d["best_case"]
    now_best = (bc.get("now") or {}).get("total")
    best = now_best or (d["trips"][0]["total"] if d["trips"] else None)
    ever = (bc.get("best_ever") or {}).get("total")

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

    fare_rows = "".join(
        f'<li><a href="{escape(f["url"], quote=True)}">{escape(f["text"])}</a> <span class="small muted">checked '
        f'{f["checked"]} by {f["by"]}{", sold by " + escape(f["seller"]) if f["seller"] else ""}{"" if f["google"] else ", confirm business on every flight"}</span></li>'
        for f in d["fares"]) or '<li class="muted">None yet.</li>'
    need_rows = "".join(
        f'<tr><td>{escape(p)}</td><td class="num">{_per1000(x["need"]) if x["need"] > 0 else "not possible"}</td>'
        f'<td class="small">{escape(x["trip"])}</td></tr>'
        for p, x in sorted(d["needed"].items(), key=lambda kv: -kv[1]["need"]))

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>fly · dashboard</title>
<style>
{CSS}
</style></head><body><main>
<!--nav-->
<header><h1>✈️ fly · Australia ⇄ Europe, business for two</h1>
<span class="muted">Built {escape(d["built"])} from saved data · read and notify only, never books or buys</span></header>
<div class="kpis">
<div class="kpi"><div class="k">Best complete return pp, today's prices</div><div class="v {_status(best, tr, watch_pp)[0] if best else ""}">{_money(best)}</div></div>
<div class="kpi" title="{escape(f"Out: {(bc.get('best_ever') or {}).get('out', '')} · Back: {(bc.get('best_ever') or {}).get('back', '')}")}"><div class="k">Best case: same seats, every program at its best-ever sale</div><div class="v {_status(ever, tr, watch_pp)[0] if ever else ""}">{_money(ever)}</div><div class="k">the realistic floor; sales never all line up</div></div>
<div class="kpi"><div class="k">Target return pp</div><div class="v">≤ {_money(tr)}</div><div class="k">or one way ≤ {_money(d["target_oneway"])}</div></div>
<div class="kpi"><div class="k">Normal cash business return pp</div><div class="v">{_money(d["cash_range"][0])}–{d["cash_range"][1] / 1000:.0f}k</div></div>
<div class="kpi"><div class="k">Points sales running</div><div class="v">{len(d["promos"])}</div></div>
<div class="kpi"><div class="k">Award seats in last sweep</div><div class="v">{d["awards_total"]}</div></div>
</div>
<section><h2>Health</h2><ul>{"".join(health)}</ul></section>
<section><h2>💸 Points sales running now</h2><div class="cards">{promo_html}</div></section>
<section><h2>💵 Best real cash returns (dated, one ticket, per person, without flights within Australia)</h2><ul>{fare_rows}</ul></section>
<section><h2>Points price needed to reach the one-way target</h2>
<table><tr><th>Program</th><th>A$ per 1,000</th><th>For this trip</th></tr>{need_rows}</table></section>
<section><h2>Best complete trips (points, per person, return)</h2>{trips}
<p class="small muted">Funding assumes two accounts (one each). Points are estimates: check balances, caps and rates before buying. Full detail: Obsidian → Trip comparison.</p></section>
<div class="grid2">
<section><h2>Cheapest cash business return, by day seen</h2>{_chart(d["trend"], tr)}</section>
<section><h2>Cash and points watch</h2><ul>{watch}</ul></section>
</div>
<section><h2>Award space to/from Australia, 2+ seats, lowest points first</h2>
<p class="small muted">Out {" to ".join(d["windows"]["out"] or ["?"])} · back {" to ".join(d["windows"]["back"] or ["?"])}. {d["awards_outside"]} more seats outside these dates are in Obsidian → Award Space Latest.</p>
<table><tr><th>Date</th><th>Route</th><th>Program</th><th>Points pp</th><th>Seats</th><th>Airlines</th></tr>{awards}</table></section>
<section><h2>Programs: price per 1,000 points</h2>
<table><tr><th>Program</th><th>Now</th><th>Normal</th><th>Best seen</th><th>Cap / purchase</th><th>Cap / year</th><th>Account</th></tr>{prog_rows}</table>
<p class="small muted">⭐ = we hold an account.</p></section>
<section><h2>To do</h2>{_todo(d["todo"])}</section>
</main>
<script>
document.querySelectorAll('.chart').forEach(c=>{{const t=c.querySelector('.tip');
c.querySelectorAll('.hit').forEach(h=>{{h.addEventListener('mouseenter',e=>{{t.textContent=h.dataset.tip;t.hidden=false;
const r=c.getBoundingClientRect(),b=h.getBoundingClientRect();t.style.left=Math.min(b.left-r.left,r.width-t.offsetWidth)+'px';
t.style.top=(b.top-r.top-30)+'px'}});h.addEventListener('mouseleave',()=>t.hidden=true)}})}});
</script></body></html>"""


def build(agent, out: Path = OUT) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(collect(agent)), encoding="utf-8")
    return out
