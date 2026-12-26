"""Permanent list of real, dated fares fly has seen. Nothing here comes from an advert."""

import datetime as dt
import re
from urllib.parse import parse_qs, urlparse

from . import cabins, itinerary
from .cashfare import in_window, stay_days

LONG = 180  # minutes; economy is tolerated on shorter feeder flights only
BUSINESS_CLASSES = set("JCDIZ")
BUSINESS_AT = {"WY": {"P"}}  # letters that mean business at one airline and premium economy at others
FIRST_CLASSES = set("FA")
OTHER_CLASSES = set("YBMHKLQVSWNT")


def key(route, out, back=None, jaw=None):
    return ":".join([route, out, back or "", jaw or ""])


def allowed(route, agent):
    """Trips start at a departure airport of this trip and turn around at one of its destinations."""
    o, d = route.split("-")
    return o in agent.au_airports() and d in agent.europe_airports()


def landed(route, total, prefs, back=True, jaw=None):
    """A$ per person, plus any costs set for the airports (Decision Rules). Australian feeder flights are set to 0."""
    o, d = route.split("-")
    pos = prefs["positioning"]
    ground = pos.get(o, 0) + pos.get(d, 0)
    if back:
        ground += pos.get(o, 0) + pos.get(jaw or d, 0)
    return round(total / prefs.get("pax", 2) + ground, 2)


def link_codes(url, name, n):
    """One code per flight from a seller's link (BookingCodes or FareBasisCodes), else []."""
    codes = (parse_qs(urlparse(url or "").query).get(name) or [""])[0].split(",")
    return codes if len(codes) == n and all(re.fullmatch(r"[A-Z0-9/]+", c) for c in codes) else []


def letters_say(letter, air, want):
    """What a booking letter proves about the wanted cabin. Premium economy letters differ too much between airlines."""
    if want == "first":
        return want if letter in FIRST_CLASSES else "mixed" if letter in BUSINESS_CLASSES | OTHER_CLASSES else "unknown"
    if want == "premium":
        return want if letter in FIRST_CLASSES | BUSINESS_CLASSES else "unknown"
    if letter in BUSINESS_CLASSES | BUSINESS_AT.get(air, set()):
        return want
    return "mixed" if letter in OTHER_CLASSES else "unknown"


def cabin(segments, url=None, want="business"):
    """The wanted cabin with evidence for every long flight, "mixed" when one is known not to be, else "unknown".

    Evidence is the cabin Google Flights states per flight, or the booking letters in the seller's link. A search for
    business is no evidence: Oman Air sells fares with economy between Australia and Asia, marked MX in the fare code."""
    if want == "economy":
        return want if segments else "unknown"  # nothing is worse than economy, so there is nothing to prove
    letters = link_codes(url, "BookingCodes", len(segments))
    stated = [str(s.get("cabin") or "").strip().lower() for s in segments]
    if not all(stated) and any("MX" in c for c in link_codes(url, "FareBasisCodes", len(segments))):
        return "mixed"
    seen = []
    for i, s in enumerate(segments):
        air = str(s.get("flight") or "").split(" ")[0]
        if stated[i]:
            kind = want if (cabins.rank(stated[i]) or 0) >= cabins.ORDER.index(want) else "mixed"
        else:
            kind = letters_say(letters[i], air, want) if letters else "unknown"
        if kind != want and s.get("minutes") and s["minutes"] <= LONG:
            continue
        seen.append(kind)
    return "mixed" if "mixed" in seen else "unknown" if "unknown" in seen or not seen else want


def proven(f):
    want = f.get("cabin", "business")
    return cabin(f["segments"], f.get("buy_url"), want) == want


def problem(segments, prefs, back, rules=None):
    """Why this itinerary breaks the trip rules, or None."""
    parts = itinerary.directions(segments)
    if not segments or len(parts) != (2 if back else 1):
        return "flights incomplete"
    for part in parts:
        why = itinerary.stop_problem(part, rules)
        if why:
            return why
    if back:
        stay = stay_days(parts[0][-1]["arr"], back)
        if not prefs["min_stay"] <= stay <= prefs["max_stay"]:
            return f"{stay} days there"
    return None


def note_price(old, pp, now):
    """Price history, one entry per change: [[day, A$ pp], ...]. A second look on the same day replaces the first."""
    hist = [list(x) for x in old.get("history") or []]
    if not hist and old:
        hist = [[old["first_seen"][:10], old["landed_pp"]]]
    day = now.date().isoformat()
    if hist and hist[-1][0] == day:
        hist.pop()
    if not hist or hist[-1][1] != pp:
        hist.append([day, pp])
    return hist[-40:]


def marked(marks, kind):
    """Keys the travellers saved ("star") or hid ("hide") in the app."""
    return {k for k, m in marks.items() if m.get("mark") == kind}


def upsert(book, prefs, route, out, back, total, segments, source, by, now, jaw=None):
    k = key(route, out, back, jaw)
    old = book.get(k, {})
    stamp = now.isoformat(timespec="seconds")
    pp = landed(route, total, prefs, bool(back), jaw)
    book[k] = {
        "route": route,
        "out": out,
        "back": back,
        "jaw": jaw,
        "total": total,
        "landed_pp": pp,
        "cabin": prefs.get("cabin", "business"),
        "pax": prefs.get("pax", 2),
        "low_pp": min(pp, old.get("low_pp", pp)),
        "history": note_price(old, pp, now),
        "segments": segments,
        "airlines": sorted({s["airline"] for s in segments if s.get("airline")}),
        "source": source,
        "by": by,
        "google_at": stamp if by == "Google Flights" else old.get("google_at"),
        "first_seen": old.get("first_seen", stamp),
        "last_checked": stamp,
        "gone": None,
        "seller": old.get("seller"),
        "buy_url": old.get("buy_url"),
    }
    return book[k]


def ranked(book, prefs, rules=None, returns=True, hidden=()):
    """Fares that still fit today's rules, cheapest first. Rules may have changed since a fare was stored."""
    today = str(dt.date.today())
    fits = [
        f
        for k, f in book.items()
        if k not in hidden
        and not f.get("gone")
        and set(f["route"].split("-")) <= set(prefs["positioning"])
        and bool(f["back"]) == returns
        and f["out"] > today
        and (not returns or not in_window(f["out"], prefs["out_window"]))
        and (not returns or not in_window(f["back"], prefs["back_window"]))
        and not problem(f["segments"], prefs, f["back"], rules)
        and f.get("cabin", "business") == prefs.get("cabin", "business")
        and f.get("pax", 2) == prefs.get("pax", 2)
        and cabin(f["segments"], f.get("buy_url"), f.get("cabin", "business")) != "mixed"
    ]
    # Airport costs may have changed since a fare was stored.
    fits = [{**f, "landed_pp": landed(f["route"], f["total"], prefs, bool(f["back"]), f.get("jaw"))} for f in fits]
    return sorted(fits, key=lambda f: f["landed_pp"])


def describe(f, dates=True):
    """Stable text: rounded, without timestamps, so an unchanged fare reads the same every day."""
    o, d = f["route"].split("-")
    home = f" (home from {itinerary.city(f['jaw'])})" if f.get("jaw") else ""
    when = f", {f['out']}" + (f" to {f['back']}" if f["back"] else " one way") if dates else ""
    return (
        f"{itinerary.city(o)} → {itinerary.city(d)}{home}{when} · {'/'.join(f['airlines'][:3])} · "
        f"≈A${round(f['landed_pp'] / 50) * 50:,.0f} pp{itinerary.own_flight(o)}"
    )


def sold_by(f):
    """Who sells it, with a link to that exact trip, and what is still unconfirmed."""
    out = f" · sold by [{f['seller']}]({f['buy_url']})" if f.get("seller") else ""
    return out + ("" if proven(f) else f" · ⚠️ {cabins.name(f.get('cabin', 'business'))} not confirmed on every flight")


def prune(book, limit=300, keep=()):
    """Drop past trips, then the most expensive ones. Saved trips stay."""
    today = str(dt.date.today())
    live = {k: f for k, f in book.items() if f["out"] > today}
    saved = {k: f for k, f in live.items() if k in keep}
    return saved | dict(sorted(live.items(), key=lambda kv: (bool(kv[1].get("gone")), kv[1]["landed_pp"]))[:limit])
