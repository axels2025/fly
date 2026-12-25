"""Permanent list of real, dated fares fly has seen. Nothing here comes from an advert."""

import datetime as dt
import re
from urllib.parse import parse_qs, urlparse

from . import itinerary
from .cashfare import BUSINESS, in_window, stay_days

LONG = 180  # minutes; economy is tolerated on shorter feeder flights only
BUSINESS_CLASSES = set("JCDIZ")
BUSINESS_AT = {"WY": {"P"}}  # letters that mean business at one airline and premium economy at others
OTHER_CLASSES = set("YBMHKLQVSWNT")


def key(route, out, back=None, jaw=None):
    return ":".join([route, out, back or "", jaw or ""])


def allowed(route, agent):
    """Return trips start in Australia and turn around in Europe. Anything else (e.g. from Asia) is never searched."""
    o, d = route.split("-")
    return o in agent.au_airports() and d in agent.europe_airports()


def landed(route, total, prefs, back=True, jaw=None):
    """A$ per person, plus any costs set for the airports (Decision Rules). Australian feeder flights are set to 0."""
    o, d = route.split("-")
    pos = prefs["positioning"]
    ground = pos.get(o, 0) + pos.get(d, 0)
    if back:
        ground += pos.get(o, 0) + pos.get(jaw or d, 0)
    return round(total / 2 + ground, 2)


def link_codes(url, name, n):
    """One code per flight from a seller's link (BookingCodes or FareBasisCodes), else []."""
    codes = (parse_qs(urlparse(url or "").query).get(name) or [""])[0].split(",")
    return codes if len(codes) == n and all(re.fullmatch(r"[A-Z0-9/]+", c) for c in codes) else []


def cabin(segments, url=None):
    """"business" with evidence for every long flight, "mixed" when one is known not to be, else "unknown".

    Evidence is the cabin Google Flights states per flight, or the booking letters in the seller's link. A search for
    business is no evidence: Oman Air sells fares with economy between Australia and Asia, marked MX in the fare code."""
    letters = link_codes(url, "BookingCodes", len(segments))
    stated = [str(s.get("cabin") or "").strip().lower() for s in segments]
    if not all(stated) and any("MX" in c for c in link_codes(url, "FareBasisCodes", len(segments))):
        return "mixed"
    seen = []
    for i, s in enumerate(segments):
        air = str(s.get("flight") or "").split(" ")[0]
        if stated[i]:
            kind = "business" if stated[i] in BUSINESS else "mixed"
        elif letters and letters[i] in BUSINESS_CLASSES | BUSINESS_AT.get(air, set()):
            kind = "business"
        else:
            kind = "mixed" if letters and letters[i] in OTHER_CLASSES else "unknown"
        if kind != "business" and s.get("minutes") and s["minutes"] <= LONG:
            continue
        seen.append(kind)
    return "mixed" if "mixed" in seen else "unknown" if "unknown" in seen or not seen else "business"


def proven(f):
    return cabin(f["segments"], f.get("buy_url")) == "business"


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
            return f"{stay} days in Europe"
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
        and cabin(f["segments"], f.get("buy_url")) != "mixed"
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
    return out + ("" if proven(f) else " · ⚠️ business not confirmed on every flight")


def prune(book, limit=300, keep=()):
    """Drop past trips, then the most expensive ones. Saved trips stay."""
    today = str(dt.date.today())
    live = {k: f for k, f in book.items() if f["out"] > today}
    saved = {k: f for k, f in live.items() if k in keep}
    return saved | dict(sorted(live.items(), key=lambda kv: (bool(kv[1].get("gone")), kv[1]["landed_pp"]))[:limit])
