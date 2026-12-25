"""What the app shows about fares: cards, the day grid, saved and hidden trips, and "Check now".

Read and notify only. "Check now" looks a price up; it never buys anything.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from html import escape

from . import fares, itinerary, scan

KEY = re.compile(r"[A-Z]{3}-[A-Z]{3}:\d{4}-\d{2}-\d{2}:(\d{4}-\d{2}-\d{2})?:([A-Z]{3})?")


# ---------------------------------------------------------------- facts
def _watcher(agent):
    from .cash import CashWatcher
    return CashWatcher(agent)


def booking_classes(f: dict) -> list[str]:
    """Booking letters per flight when the seller's link states them, else []."""
    codes = fares.link_codes(f.get("buy_url"), "BookingCodes", len(f["segments"]))
    return codes if all(re.fullmatch(r"[A-Z]", c) for c in codes) else []


def chips(cautions: list, narrow: float) -> list[str]:
    """What to weigh against the price, short enough to read at a glance."""
    out = [f"{round(narrow / 60)} h on 737-size jets"] if narrow else []
    return [x[1][0].upper() + x[1][1:] for x in cautions if x[0] in (0, 1, 2, 5)] + out


def feeders(v: dict) -> list[tuple[str, str]]:
    """Links to look up your own flights between home and the departure airport."""
    if not v["own"] or not v["trips"]:
        return []
    home, away = itinerary.HOME[0], v["from"]
    q = lambda a, b, day: f"https://www.google.com/travel/flights?q=flights+from+{a}+to+{b}+on+{day}+one+way&curr=AUD"
    out = [(f"{itinerary.city(home)} – {itinerary.city(away)}, {day(v['out'])}", q(home, away, v["out"]))]
    if len(v["trips"]) == 2:
        last = v["trips"][1].end["arr"][:10]
        out.append((f"{itinerary.city(away)} – {itinerary.city(home)}, {day(last)}", q(away, home, last)))
    return out


def view(key: str, f: dict, rules: dict, mark: str = "") -> dict:
    """One stored fare, ready to show."""
    codes = booking_classes(f)
    segs = [{**s, "class": codes[i] if codes else ""} for i, s in enumerate(f["segments"])]
    trips = []
    for part in itinerary.directions(segs):
        plan = itinerary.build([{"flights": itinerary.from_serpapi(part), "minutes": None}], rules)
        for fl, s in zip(plan.flights, part, strict=True):
            fl["class"], fl["airline"] = s["class"], s.get("airline")
        trips.append(plan)
    stay = None
    if f["back"] and len(trips) == 2:
        stay = (dt.date.fromisoformat(f["back"]) - dt.date.fromisoformat(trips[0].end["arr"][:10])).days
    o, d = f["route"].split("-")
    cautions = [x for plan in trips for x in sorted(itinerary.issues(plan, rules)) if x[0] != 3]  # hours are shown anyway
    narrow = sum(fl.get("min") or 0 for plan in trips for fl in plan.flights if itinerary.recliner_risk(fl, rules))
    link = f.get("buy_url") or f.get("source") or ""
    proven = fares.proven(f)
    return {
        "key": key, "from": o, "to": d, "home_from": f.get("jaw") or d, "out": f["out"], "back": f["back"],
        "pp": f["landed_pp"], "total": f["total"], "extra": round(f["landed_pp"] - f["total"] / 2),
        "airlines": f["airlines"], "seller": f.get("seller"), "link": link if link.startswith("https://") else "",
        "google": f["source"] if f["source"].startswith("https://") else "", "checked": f["last_checked"],
        "confirmed": proven, "trips": trips, "stay": stay, "own": itinerary.own_flight(o),
        "history": f.get("history") or [], "low": f.get("low_pp"), "mark": mark,
        "narrow": narrow, "chips": ([] if proven else ["Business not confirmed"]) + chips(cautions, narrow), "minutes": sum(p.minutes or 0 for p in trips),
    }


def collect(agent) -> dict:
    """Fares and the day grid from saved data. No live searches."""
    from .dashboard import _json
    w = _watcher(agent)
    prefs, rules, marks = w.prefs(), w.r, _json("trip_marks", {})
    if not (prefs["out_window"] and prefs["back_window"]):
        return {"returns": [], "oneways": [], "hidden": [], "days": [], "window": None}
    book = _json("best_fares", {})

    def rows(returns, only=None):
        fits = fares.ranked(book, prefs, rules, returns)
        out = [(fares.key(f["route"], f["out"], f["back"], f.get("jaw")), f) for f in fits]
        hid = fares.marked(marks, "hide")
        return [view(k, f, rules, marks.get(k, {}).get("mark", "")) for k, f in out if (k in hid) == bool(only)]

    returns = rows(True)
    real = {v["key"]: v["pp"] for v in returns}
    checked, hidden = _json("scan_checked", {}), fares.marked(marks, "hide")
    days = []
    for k, g in _json("scan_grid", {}).items():
        route, out, back, _ = k.split(":")
        if k in hidden or not fares.allowed(route, agent) or checked.get(k, {}).get("fits") is False:
            continue
        if k not in real:
            days.append([route, out, back, round(fares.landed(route, g["price"], prefs)), 0])
    days += [[*k.split(":")[:3], round(pp), 1] for k, pp in real.items() if k.endswith(":")]
    return {"returns": returns, "oneways": rows(False), "hidden": rows(True, only="hide"),
            "days": sorted(days, key=lambda x: x[3]), "window": prefs["out_window"],
            "usual": max(scan.realism(checked)[1] - 1, 0)}


# ---------------------------------------------------------------- actions
def set_mark(agent, key: str, mark: str) -> str:
    from .cash import _set_state, _state
    if not KEY.fullmatch(key) or mark not in ("star", "hide", ""):
        raise ValueError("unknown trip")
    marks = _state("trip_marks", {})
    f = _state("best_fares", {}).get(key)
    if mark and not f:
        raise ValueError("fly doesn't know this trip any more")
    if mark:
        pp = fares.landed(f["route"], f["total"], _watcher(agent).prefs(), bool(f["back"]), f.get("jaw"))
        marks[key] = {"mark": mark, "at": dt.datetime.now().isoformat(timespec="seconds"), "pp": pp}
    else:
        marks.pop(key, None)
    _set_state("trip_marks", marks)
    return {"star": "Saved. fly checks it daily and tells you if it gets 3% cheaper or disappears.",
            "hide": "Hidden. fly won't mention it again.", "": "Done."}[mark]


JOBS: dict[str, dict] = {}
_one_at_a_time = threading.Lock()


def check_now(agent, key: str) -> str:
    """Look one trip up with the live fare service. Takes up to a minute."""
    from . import ignav
    from .cash import _set_state, _state
    if not KEY.fullmatch(key):
        return "Unknown trip."
    if not ignav.available(agent.s):
        return "Live checks need the Ignav allowance, which is used up or not set up."
    lock = agent.s.root / "state" / "run.lock"
    if lock.exists() and dt.datetime.now().timestamp() - lock.stat().st_mtime < 3600:
        return "fly is in the middle of its regular run. Try again in a few minutes."
    with _one_at_a_time:
        w = _watcher(agent)
        w.run_id = ignav.MANUAL + dt.datetime.now().strftime("%Y%m%d%H%M%S")
        return scan.check_one(w, _state, _set_state, key)[1]


def start_check(agent, key: str) -> None:
    """Run a check in the background; the page asks for the result."""
    if not KEY.fullmatch(key):
        raise ValueError("unknown trip")
    if JOBS.get(key, {}).get("busy"):
        return
    JOBS[key] = {"busy": True, "text": ""}

    def work():
        try:
            text = check_now(agent, key)
        except Exception as exc:  # noqa: BLE001 - the page must get an answer
            text = f"The check failed ({type(exc).__name__})."
        JOBS[key] = {"busy": False, "text": text}

    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- HTML
def money(v) -> str:
    return "—" if v is None else f"A${v:,.0f}"


def day(iso: str, year=False) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d:%a} {d.day} {d:%b}" + (f" {d.year}" if year else "")


def ago(iso: str) -> str:
    mins = int((dt.datetime.now() - dt.datetime.fromisoformat(iso[:19])).total_seconds() // 60)
    if mins < 90:
        return f"{max(mins, 0)} min ago"
    return f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} days ago"


def strip(plan) -> str:
    """A direction as a bar: solid = flying, gap = waiting, both to scale."""
    waits = {w["i"]: w for w in plan.waits}
    out = []
    for i, f in enumerate(plan.flights):
        code = (f.get("no") or "").split(" ")[0]
        tip = f"{f.get('no') or ''} {itinerary.city(f['from'])} to {itinerary.city(f['to'])}, {itinerary.hm(f.get('min'))}"
        out.append(f'<i class="fl" style="flex-grow:{max(f.get("min") or 60, 40)}" title="{escape(tip)}">{escape(code)}</i>')
        if i in waits:
            m = waits[i]["minutes"] or 0
            tip = f"{itinerary.hm(m)} in {itinerary.city(f['to'])}"
            out.append(f'<i class="wt" style="flex-grow:{max(m, 100)}" title="{escape(tip)}">{escape(f["to"])}</i>')
    s, e = plan.start, plan.end
    plus = (dt.date.fromisoformat(e["arr"][:10]) - dt.date.fromisoformat(s["dep"][:10])).days
    return (f'<div class="dir"><span class="ends"><b>{s["from"]}</b> {s["dep"][11:16]}</span><div class="bar">{"".join(out)}</div>'
            f'<span class="ends"><b>{e["to"]}</b> {e["arr"][11:16]}{f"<sup>+{plus}</sup>" if plus else ""}</span>'
            f'<span class="dur">{itinerary.hours(plan.minutes) if plan.minutes else "?"}</span></div>')


def flights_table(v: dict) -> str:
    rows = []
    for name, plan in zip(("Out", "Home"), v["trips"], strict=False):
        waits = {w["i"]: w for w in plan.waits}
        rows.append(f'<tr><th colspan="5">{name} · {day(plan.start["dep"], True)}</th></tr>')
        for i, f in enumerate(plan.flights):
            cabin = f"class {f['class']}" if f.get("class") else (f.get("cabin") or "")
            rows.append(
                f'<tr><td class="num">{f["dep"][11:16]}–{f["arr"][11:16]}</td><td>{escape(itinerary.city(f["from"]))} → '
                f'{escape(itinerary.city(f["to"]))}</td><td>{escape(f.get("no") or "?")}</td>'
                f'<td>{escape(itinerary.short_plane(f["plane"])) if f.get("plane") else ""}</td><td>{escape(cabin)}</td></tr>')
            if i in waits:
                rows.append(f'<tr class="wait"><td></td><td colspan="4">{itinerary.hm(waits[i]["minutes"])} in '
                            f'{escape(itinerary.city(f["to"]))}</td></tr>')
    return f'<table class="flights">{"".join(rows)}</table>'


def movement(v: dict) -> str:
    """Price change since first seen, in words."""
    h = v["history"]
    if len(h) < 2 or not h[-2][1]:
        return ""
    a, b = h[-2][1], h[-1][1]
    if abs(a - b) < 25:
        return ""
    return f'<span class="{"good" if b < a else "bad"}">{"↓" if b < a else "↑"} {money(abs(a - b))} since {day(h[-2][0])}</span>'


def buttons(v: dict) -> str:
    star = v["mark"] == "star"
    out = ""
    if v["back"] and v["home_from"] == v["to"]:
        out += '<button class="ghost act" data-do="check">Check now</button>'
    if v["mark"] == "hide":
        return '<button class="ghost act" data-do="">Show again</button>'
    return (out + f'<button class="ghost act" data-do="{"" if star else "star"}" aria-pressed="{str(star).lower()}">'
            f'{"★ Saved" if star else "☆ Save"}</button><button class="quiet act" data-do="hide">Hide</button>')


def notes(v: dict) -> list[str]:
    out = []
    if v["own"]:
        own = v["own"].removeprefix(" · ")
        out.append(own[0].upper() + own[1:])
    if v["extra"] > 0:
        out.append(f"Includes about {money(v['extra'])} for getting on from the European airport")
    for name, plan in zip(("Out", "Home"), v["trips"], strict=False):
        out += [f"{name}: {w}" for w in plan.warnings]
    if not v["confirmed"]:
        out.append("The seller's link does not show the cabin of each flight. Some fares on these routes have economy "
                   "between Australia and Asia. Check that every flight says business before paying")
    else:
        out.append("The cabin or booking letter of every long flight says business. Check it once more at checkout")
    return out


def card(v: dict, target: float, lead=False) -> str:
    title = f'{escape(itinerary.city(v["from"]))} – {escape(itinerary.city(v["to"]))}'
    if v["home_from"] != v["to"]:
        title += f', home from {escape(itinerary.city(v["home_from"]))}'
    when = day(v["out"]) + (f" – {day(v['back'], True)}" if v["back"] else f" {v['out'][:4]}, one way")
    stay = f" · {v['stay']} days in Europe" if v["stay"] else ""
    gap = v["pp"] - target
    verdict = f'<span class="good">✓ {money(-gap)} under target</span>' if gap <= 0 else f"{money(gap)} above target"
    sell = f'Open at {escape(v["seller"])}' if v["seller"] else "Open on Google Flights"
    buy = f'<a class="btn" href="{escape(v["link"], quote=True)}" target="_blank" rel="noopener noreferrer">{sell}</a>' if v["link"] else ""
    compare = (f' <a class="small" href="{escape(v["google"], quote=True)}" target="_blank" rel="noopener noreferrer">Compare on Google Flights</a>'
               if v["seller"] and v["google"] else "")
    items = "".join(f"<li>{escape(n)}</li>" for n in notes(v))
    chip = "".join(f"<li>{escape(c)}</li>" for c in v["chips"])
    chip = f'<ul class="chips" aria-label="Things to weigh">{chip}</ul>' if chip else ""
    own = " · ".join(f'<a href="{escape(u, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(n)}</a>' for n, u in feeders(v))
    own = f'<p class="small">Look up your own flights: {own}</p>' if own else ""
    hist = ", ".join(f"{day(d)} {money(p)}" for d, p in v["history"][-6:])
    hist = f'<p class="small muted">Price seen: {hist}</p>' if len(v["history"]) > 1 else ""
    return f"""<article class="fare{" lead" if lead else ""}" data-key="{v["key"]}" data-from="{v["from"]}" data-route="{v["key"][:7]}{v["home_from"]}" data-kind="{"return" if v["back"] else "oneway"}" data-mark="{v["mark"]}" data-pp="{v["pp"]:.0f}" data-min="{v["minutes"]:.0f}" data-narrow="{v["narrow"]:.0f}">
<div class="price"><b>{money(v["pp"])}</b><span>per person</span><span class="gap">{verdict}</span>{movement(v)}</div>
<div class="trip"><h3>{title}</h3><p class="when">{when}{stay} · {escape(", ".join(v["airlines"][:3]))}</p>
{"".join(strip(p) for p in v["trips"])}{chip}
<details><summary>Flights and things to check</summary>{flights_table(v)}<ul class="notes">{items}</ul>{own}{hist}{compare}</details></div>
<div class="do">{buy}<div class="row">{buttons(v)}</div><p class="small muted">{money(v["total"])} for two · checked {ago(v["checked"])}</p><p class="say small" role="status"></p></div>
</article>"""


def scale(best: float | None, target: float, normal: list) -> str:
    """Where the best fare sits between the target and a normal business fare."""
    lo, hi = min(target, best or target) - 1000, normal[1]
    x = lambda v: max(0, min(100, (v - lo) / (hi - lo) * 100))
    dot = f'<i class="now" style="left:{x(best):.1f}%"></i>' if best else ""
    return (f'<div class="scale" role="img" aria-label="Target {money(target)}, best {money(best)}, normal {money(normal[0])} to {money(normal[1])}">'
            f'<i class="ok" style="width:{x(target):.1f}%"></i><i class="norm" style="left:{x(normal[0]):.1f}%"></i>{dot}'
            f'<span class="t" style="left:{max(x(target), 9):.1f}%">Target {money(target)}</span>'
            f'<span style="left:{x(normal[0]):.1f}%">Normal from {money(normal[0])}</span></div>')


def script_json(value) -> str:
    """JSON that can't close the script tag it sits in."""
    return json.dumps(value, separators=(",", ":")).replace("<", "\\u003c").replace("&", "\\u0026")
