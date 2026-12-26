"""Ignav fare API: cheap date grids and priced itineraries for the whole party, in AUD.

Who travels and in which class comes in with the config: cfg["who"], from scan.who(prefs).

The 1,000 free requests are a one-off allowance, not monthly. `total_cap` keeps fly inside it: going beyond it
costs money, so only the human can raise the cap (config [ignav]). Every call is counted, failed ones included.
"""

from __future__ import annotations

import datetime as dt

import httpx

from . import cabins, secrets, store
from .config import ROOT

BASE = "https://ignav.com/api/fares/"
STATE = ROOT / "state"
DEFAULTS = {"enabled": True, "total_cap": 950, "daily_cap": 28, "run_cap": 4, "manual_daily_cap": 12, "third_party": True}
MANUAL = "check-"  # run ids of checks asked for in the app or on Telegram: their own daily allowance


def who(cfg: dict) -> dict:
    """The part of a request that describes the travellers. Default: two adults in business, up to two stops."""
    w = {"adults": 2, "children": 0, "cabin": "business", "max_stops": 2, **(cfg.get("who") or {})}
    out = {"adults": w["adults"], "cabin_class": cabins.IGNAV[w["cabin"]], "max_stops": max(0, min(2, w["max_stops"]))}
    return out | ({"children": w["children"]} if w["children"] else {})


class IgnavLimit(RuntimeError):
    pass


def config(settings) -> dict:
    return {**DEFAULTS, **(settings.raw.get("ignav") or {})}


def available(settings) -> bool:
    """False once the free allowance is spent, so the slower Google rotation takes over again."""
    cfg = config(settings)
    return bool(cfg["enabled"]) and usage()["total"] < cfg["total_cap"] and secrets.has("ignav", "api_key")


def usage() -> dict:
    u = store.read(STATE / "ignav_usage.json", {})
    return {"total": 0, "days": {}, "manual": {}, "runs": {}, **u}


def left(cfg: dict, run_id: str) -> int:
    u = usage()
    manual = run_id.startswith(MANUAL)
    cap = cfg.get("manual_daily_cap", 12) if manual else cfg["daily_cap"]
    return min(
        cfg["total_cap"] - u["total"],
        cap - u["manual" if manual else "days"].get(str(dt.date.today()), 0),
        cfg["run_cap"] - u["runs"].get(run_id, 0),
    )


def _count(run_id: str) -> None:
    u = usage()
    day = str(dt.date.today())
    u["total"] += 1
    days = u["manual" if run_id.startswith(MANUAL) else "days"]
    days[day] = days.get(day, 0) + 1
    u["runs"] = {**dict(list(u["runs"].items())[-50:]), run_id: u["runs"].get(run_id, 0) + 1}
    store.write(STATE / "ignav_usage.json", u)


def _post(path: str, body: dict, cfg: dict, run_id: str) -> dict:
    if left(cfg, run_id) <= 0:
        raise IgnavLimit("Ignav request cap reached")
    try:
        r = httpx.post(BASE + path, json=body, headers={"X-Api-Key": secrets.get("ignav", "api_key")}, timeout=90)
    except httpx.HTTPError as e:
        raise RuntimeError(f"Ignav request failed: {type(e).__name__}") from None
    finally:
        _count(run_id)
    if r.status_code in (402, 429):
        raise IgnavLimit(f"Ignav HTTP {r.status_code}")
    if r.status_code >= 400:
        raise RuntimeError(f"Ignav HTTP {r.status_code}")
    return r.json()


def _aud(price: dict | None) -> float | None:
    """Whole-party price. Any other currency is refused, never converted by guesswork."""
    if not price or price.get("currency") != "AUD" or not price.get("amount") or price["amount"] <= 0:
        return None
    return float(price["amount"])


def dates(origin: str, dest: str, lo: str, hi: str, stay: int | None, cfg: dict, run_id: str) -> list[dict]:
    """Cheapest price per departure date (at most 31), in the calendar-row shape the cash watcher uses."""
    body = {
        "origin": origin,
        "destination": dest,
        "departure_date_range": {"start": lo, "end": hi},
        **who(cfg),
        "market": "AU",
    }
    if stay:
        body["stay_days"] = stay
    rows = []
    for x in _post("cheapest-dates", body, cfg, run_id).get("dates") or []:
        price = _aud(x.get("price"))
        if price:
            row = {"outbound_date": x["departure_date"], "price": price}
            if stay:
                row["return_date"] = x.get("return_date") or str(
                    dt.date.fromisoformat(x["departure_date"]) + dt.timedelta(days=stay)
                )
            rows.append(row)
    return rows


def _segments(leg: dict) -> list[dict]:
    return [
        {
            "from": s["departure_airport"],
            "to": s["arrival_airport"],
            "dep": str(s["departure_time_local"])[:16],
            "arr": str(s["arrival_time_local"])[:16],
            "airline": s.get("marketing_carrier_name") or s.get("marketing_carrier_code"),
            "flight": f"{s.get('marketing_carrier_code') or ''} {s.get('flight_number') or ''}".strip(),
            "cabin": None,  # Ignav only states the cabin of the whole itinerary
            "minutes": s.get("duration_minutes"),
            "plane": s.get("aircraft"),
        }
        for s in leg.get("segments") or []
    ]


def itineraries(legs: list[tuple[str, str, str]], cfg: dict, run_id: str) -> list[dict]:
    """Priced whole trips, cheapest first. legs: (origin, dest, date), one per direction, on one ticket."""
    party = who(cfg)
    stops = party.pop("max_stops")
    body = {
        "legs": [{"origin": o, "destination": d, "departure_date": day, "max_stops": stops} for o, d, day in legs],
        **party,
        "market": "AU",
        "allow_third_party": bool(cfg["third_party"]),
    }
    out = []
    for it in _post("search", body, cfg, run_id).get("itineraries") or []:
        price = _aud(it.get("price"))
        if price and it.get("cabin_class") == party["cabin_class"] and len(it.get("legs") or []) == len(legs):
            out.append(
                {
                    "id": it.get("ignav_id"),
                    "price": price,
                    "status": it["price"].get("status"),
                    "legs": [_segments(x) for x in it["legs"]],
                }
            )
    return sorted(out, key=lambda x: x["price"])


def seller(ignav_id: str, n_legs: int, cfg: dict, run_id: str, cabin=None) -> dict | None:
    """Who sells this exact trip as one booking, and for how much. None = nobody does, so the price isn't real.

    cabin(url) judges a link: links known to be partly economy are skipped, and at the same price (within 1%) a link
    that shows the wanted cabin on every flight wins."""
    try:
        data = _post("booking-links", {"ignav_id": ignav_id}, cfg, run_id)
    except IgnavLimit:
        raise
    except RuntimeError as e:
        if "404" in str(e):
            return None
        raise
    found = []
    for group in data.get("booking_options") or []:
        if set(group.get("leg_indexes") or []) != set(range(n_legs)):
            continue  # sold as separate one-ways
        for link in group.get("links") or []:
            price = _aud(link.get("price"))
            if price and link.get("url"):
                found.append({"price": price, "name": link.get("provider_name") or "?", "url": link["url"]})
    if cabin:
        found = [{**x, "cabin": cabin(x["url"])} for x in found]
        found = [x for x in found if x["cabin"] != "mixed"]
    low = min((x["price"] for x in found), default=0)
    close = [x for x in found if x["price"] <= 1.01 * low]
    return min(close, key=lambda x: (x.get("cabin", "unknown") == "unknown", x["price"]), default=None)
