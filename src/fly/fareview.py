"""What the app shows about fares: cards, the day grid, saved and hidden trips, and "Check now".

Read and notify only. "Check now" looks a price up; it never buys anything.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from html import escape

from . import cabins, fares, itinerary, scan

KEY = re.compile(r"[A-Z]{3}-[A-Z]{3}:\d{4}-\d{2}-\d{2}:(\d{4}-\d{2}-\d{2})?:([A-Z]{3})?")


# "trip" below is the main trip (cash.CashWatcher) or a family trip (trips.FamilyTrip): rules, dates and saved results.


# ---------------------------------------------------------------- facts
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
    home, away = itinerary.home()[0], v["from"]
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
    proven, want = fares.proven(f), f.get("cabin", "business")
    # Sitting upright on a small jet is normal in economy. In business it can mean paying for a recliner.
    narrow = narrow if want in ("business", "first") else 0
    return {
        "key": key, "from": o, "to": d, "home_from": f.get("jaw") or d, "out": f["out"], "back": f["back"],
        "pp": f["landed_pp"], "total": f["total"], "extra": round(f["landed_pp"] - f["total"] / 2),
        "airlines": f["airlines"], "seller": f.get("seller"), "link": link if link.startswith("https://") else "",
        "google": f["source"] if f["source"].startswith("https://") else "", "checked": f["last_checked"],
        "confirmed": proven, "trips": trips, "stay": stay, "own": itinerary.own_flight(o),
        "history": f.get("history") or [], "low": f.get("low_pp"), "mark": mark,
        "cabin": want, "pax": f.get("pax", 2),
        "narrow": narrow, "chips": ([] if proven else [f"{cabins.LABEL[want]} not confirmed"]) + chips(cautions, narrow), "minutes": sum(p.minutes or 0 for p in trips),
    }


def collect(trip) -> dict:
    """Fares and the day grid from saved data. No live searches."""
    prefs, rules, marks = trip.prefs(), trip.r, trip.get("trip_marks", {})
    oneway = bool(prefs.get("oneway"))
    if not (prefs["out_window"] and prefs["back_window"]):
        return {"returns": [], "oneways": [], "hidden": [], "days": [], "window": None}
    book = trip.get("best_fares", {})

    def rows(returns, only=None):
        fits = fares.ranked(book, prefs, rules, returns)
        out = [(fares.key(f["route"], f["out"], f["back"], f.get("jaw")), f) for f in fits]
        hid = fares.marked(marks, "hide")
        return [view(k, f, rules, marks.get(k, {}).get("mark", "")) for k, f in out if (k in hid) == bool(only)]

    returns = rows(not oneway)  # what this trip is about: return trips, or one-way flights for a one-way trip
    real = {v["key"]: v["pp"] for v in returns}
    checked, hidden = trip.get("scan_checked", {}), fares.marked(marks, "hide")
    days = []
    for k, g in trip.get("scan_grid", {}).items():
        route, out, back, _ = k.split(":")
        if k in hidden or not fares.allowed(route, trip.a) or checked.get(k, {}).get("fits") is False:
            continue
        if k not in real:
            days.append([route, out, back, round(fares.landed(route, g["price"], prefs, not oneway)), 0])
    days += [[*k.split(":")[:3], round(pp), 1] for k, pp in real.items() if k.endswith(":")]
    return {"returns": returns, "oneways": [] if oneway else rows(False), "hidden": rows(not oneway, only="hide"), "oneway": oneway,
            "days": sorted(days, key=lambda x: x[3]), "window": prefs["out_window"],
            "usual": max(scan.realism(checked)[1] - 1, 0)}


# ---------------------------------------------------------------- actions
def set_mark(trip, key: str, mark: str) -> str:
    if not KEY.fullmatch(key) or mark not in ("star", "hide", ""):
        raise ValueError("unknown trip")
    marks = trip.get("trip_marks", {})
    f = trip.get("best_fares", {}).get(key)
    if mark and not f:
        raise ValueError("fly doesn't know this trip any more")
    if mark:
        pp = fares.landed(f["route"], f["total"], trip.prefs(), bool(f["back"]), f.get("jaw"))
        marks[key] = {"mark": mark, "at": dt.datetime.now().isoformat(timespec="seconds"), "pp": pp}
    else:
        marks.pop(key, None)
    trip.put("trip_marks", marks)
    return {"star": "Saved. fly keeps checking it and tells you if it gets 3% cheaper or disappears.",
            "hide": "Hidden. fly won't mention it again.", "": "Done."}[mark]


JOBS: dict[tuple[str, str], dict] = {}  # (trip id, fare key) → result for the page that asked
_one_at_a_time = threading.Lock()


def check_now(trip, key: str) -> str:
    """Look one trip up with the live fare service. Takes up to a minute."""
    from . import ignav
    if not KEY.fullmatch(key):
        return "Unknown trip."
    if not ignav.available(trip.a.s):
        return "Live checks need the Ignav allowance, which is used up or not set up."
    lock = trip.a.s.root / "state" / "run.lock"
    if lock.exists() and dt.datetime.now().timestamp() - lock.stat().st_mtime < 3600:
        return "fly is in the middle of its regular run. Try again in a few minutes."
    with _one_at_a_time:
        trip.run_id = ignav.MANUAL + dt.datetime.now().strftime("%Y%m%d%H%M%S")
        return scan.check_one(trip, trip.get, trip.put, key)[1]


def start_check(trip, key: str) -> None:
    """Run a check in the background; the page asks for the result."""
    if not KEY.fullmatch(key):
        raise ValueError("unknown trip")
    job = (trip.id, key)
    if JOBS.get(job, {}).get("busy"):
        return
    JOBS[job] = {"busy": True, "text": ""}

    def work():
        try:
            text = check_now(trip, key)
        except Exception as exc:  # noqa: BLE001 - the page must get an answer
            text = f"The check failed ({type(exc).__name__})."
        JOBS[job] = {"busy": False, "text": text}

    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- HTML
def start_search(trip) -> None:
    """One round of date and flight searches for a trip, because someone asked."""
    job = (trip.id, "search")
    if JOBS.get(job, {}).get("busy"):
        return
    JOBS[job] = {"busy": True, "text": ""}

    def work():
        from . import ignav
        lock = trip.a.s.root / "state" / "run.lock"
        try:
            if not ignav.available(trip.a.s):
                text = "Live searches need the Ignav allowance, which is used up or not set up."
            elif lock.exists() and dt.datetime.now().timestamp() - lock.stat().st_mtime < 3600:
                text = "fly is in the middle of its regular run. Try again in a few minutes."
            else:
                with _one_at_a_time:
                    trip.run_id = ignav.MANUAL + dt.datetime.now().strftime("%Y%m%d%H%M%S")
                    before = len(trip.best())
                    if ignav.left(ignav.config(trip.a.s), trip.run_id) < 2:
                        text = "No live searches left today. fly goes on with its regular ones."
                    else:
                        scan.run(trip, trip.get, trip.put)
                        n = len(trip.best())
                        text = (f"Done. {n} trip{'s' if n != 1 else ''} fit{'s' if n == 1 else ''} so far"
                                + (f", {n - before} new." if n > before else ".") + " Each search covers a few routes and dates.")
        except Exception as exc:  # noqa: BLE001 - the page must get an answer
            text = f"The search failed ({type(exc).__name__})."
        JOBS[job] = {"busy": False, "text": text}

    threading.Thread(target=work, daemon=True).start()


def busy() -> bool:
    return any(j.get("busy") for j in JOBS.values())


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


def buttons(v: dict, main=True) -> str:
    star = v["mark"] == "star"
    out = ""
    if main and v["home_from"] == v["to"]:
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
        out.append(f"Includes about {money(v['extra'])} for getting on from the arrival airport")
    for name, plan in zip(("Out", "Home"), v["trips"], strict=False):
        out += [f"{name}: {w}" for w in plan.warnings]
    want = cabins.name(v["cabin"])
    if not v["confirmed"]:
        lower = "Some fares on these routes have economy between Australia and Asia. " if v["cabin"] == "business" else ""
        out.append(f"The seller's link does not show the class of each flight. {lower}"
                   f"Check that every flight says {want} before paying")
    elif v["cabin"] != "economy":
        out.append(f"The class or booking letter of every long flight says {want}. Check it once more at checkout")
    else:
        out.append("Economy fares differ in bags, seats and changes. Compare those before paying")
    return out


def card(v: dict, target: float | None, lead=False, act=True, main=True) -> str:
    title = f'{escape(itinerary.city(v["from"]))} – {escape(itinerary.city(v["to"]))}'
    if v["home_from"] != v["to"]:
        title += f', home from {escape(itinerary.city(v["home_from"]))}'
    when = day(v["out"]) + (f" – {day(v['back'], True)}" if v["back"] else f" {v['out'][:4]}, one way")
    stay = f" · {v['stay']} days there" if v["stay"] else ""
    gap = v["pp"] - (target or 0)
    verdict = "" if not target else (
        f'<span class="good">✓ {money(-gap)} under target</span>' if gap <= 0 else f"{money(gap)} above target")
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
    return f"""<article class="fare{" lead" if lead else ""}" data-key="{v["key"]}" data-from="{v["from"]}" data-route="{v["key"][:7]}{v["home_from"]}" data-kind="{"return" if main else "oneway"}" data-mark="{v["mark"]}" data-pp="{v["pp"]:.0f}" data-min="{v["minutes"]:.0f}" data-narrow="{v["narrow"]:.0f}">
<div class="price"><b>{money(v["pp"])}</b><span>per person</span><span class="gap">{verdict}</span>{movement(v)}</div>
<div class="trip"><h3>{title}</h3><p class="when">{when}{stay} · {escape(", ".join(v["airlines"][:3]))}</p>
{"".join(strip(p) for p in v["trips"])}{chip}
<details><summary>Flights and things to check</summary>{flights_table(v)}<ul class="notes">{items}</ul>{own}{hist}{compare}</details></div>
<div class="do">{buy}<div class="row">{buttons(v, main) if act else ""}</div><p class="small muted">{money(v["total"])} for {cabins.party(v["pax"])} · checked {ago(v["checked"])}</p><p class="say small" role="status"></p></div>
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


AU_ORDER = ["MEL", "AVV", "SYD", "PER", "BNE", "ADL", "CBR", "OOL", "AKL", "WLG", "CHC"]


def tabs(fv: dict, target: float | None, act: bool = True, target_oneway: float | None = None) -> tuple[str, str, dict]:
    """(Trips tab, When to fly tab, data for the page's script), the same for every trip."""
    step = max(100, round((target or 5000) / 5, -2))
    base = target or (fv["days"][0][3] if fv["days"] else 5000)
    lead = best(fv)
    one = fv.get("oneway")
    cards = "".join(card(v, target, v is lead, act) for v in fv["returns"])
    cards += "".join(card(v, target_oneway, False, act, main=False) for v in fv["oneways"])
    cards += "".join(card(v, target, False, act) for v in fv["hidden"])
    order = lambda codes: sorted(codes, key=lambda c: (AU_ORDER.index(c) if c in AU_ORDER else 99, itinerary.city(c)))
    codes = order({v["from"] for v in [*fv["returns"], *fv["oneways"], *fv["hidden"]]})
    dests = sorted({x[0][4:] for x in fv["days"]}, key=itinerary.city)
    opt = lambda c: f'<option value="{escape(c)}">{escape(itinerary.city(c))}</option>'
    first = dt.date.fromisoformat(fv["window"][0]) if fv["window"] else None
    n = (dt.date.fromisoformat(fv["window"][1]) - first).days + 1 if first else 0
    data = {"target": base, "step": step, "days": fv["days"], "dates": [str(first + dt.timedelta(days=i)) for i in range(n)],
            "from": order({x[0][:3] for x in fv["days"]}),
            "city": {c: itinerary.city(c) for x in fv["days"] for c in x[0].split("-")}}
    kinds = f'<option value="return">{"All flights" if one else "All return trips"}</option>' + (
        '<option value="oneway">One-way tickets</option>' if fv["oneways"] else "")
    marks = '<option value="saved">Saved</option><option value="hidden">Hidden</option>' if act else ""
    empty = '' if fv["returns"] else '<section><p>No real fare fits yet. fly searches this trip in turns with the others, so the first results can take a day or two.</p></section>'
    trips = f"""{empty}<div class="filters"><label>Leaving from<select id="f-from"><option value="">Anywhere</option>{"".join(opt(c) for c in codes)}</select></label>
<label>Show<select id="f-kind"><option value="best">Best trip per route</option>{kinds}{marks}</select></label>
<label>Sort by<select id="f-sort"><option value="pp">Price</option><option value="min">Travel time</option></select></label>
<label class="chk"><input type="checkbox" id="f-wide"> Only wide-body jets on long flights</label></div>
{cards}<p id="none" class="muted" hidden>Nothing here with these filters.</p><button id="more" class="ghost" hidden>Show all</button>"""
    more = f" The rest are listed prices, which usually turn out about {fv.get('usual', 0):.0%} higher."
    keys = [f"up to {money(base)}", *(f"to {money(base + i * step)}" for i in (1, 2, 3, 5)), "more"]
    days = f"""<section><h2>Cheapest {"flight" if one else "return"} by departure day</h2>
<p class="muted">Thousands of A$ per person. Underlined prices are real fares.{more} Pick a day to see its trips.</p>
<div class="filters"><label>To<select id="d-to"><option value="">Anywhere</option>{"".join(opt(c) for c in dests)}</select></label></div>
<div style="overflow-x:auto"><table class="grid" id="days"></table></div>
<div class="key">{"".join(f'<span><i class="b{i}"></i>{x}</span>' for i, x in enumerate(keys, 1))}</div>
<div id="picks" aria-live="polite"></div></section>"""
    return trips, days, data


def best(fv: dict) -> dict | None:
    """The best trip to put forward: the cheapest with its class confirmed, else the cheapest."""
    return next((v for v in fv["returns"] if v["confirmed"]), fv["returns"][0] if fv["returns"] else None)


def script_json(value) -> str:
    """JSON that can't close the script tag it sits in."""
    return json.dumps(value, separators=(",", ":")).replace("<", "\\u003c").replace("&", "\\u0026")
