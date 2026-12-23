"""A calendar price is a lead. Join the selected departure to its priced return."""

import datetime as dt
import itertools
import json
from urllib.parse import urlencode

from . import itinerary, serpapi
from .cashfare import Fare, in_window, mixed_cabin, stay_days


def eligible(item, row, prefs):
    a, b = row.get("outbound_date"), row.get("return_date")
    back = item["kind"] == "back"
    try:
        if not a or in_window(a, prefs["back_window" if back else "out_window"]):
            return False
        if item["kind"] not in ("rt", "jaw"):
            return not b
        return bool(
            b
            and not in_window(b, prefs["back_window"])
            and prefs["min_stay"] <= stay_days(a, b) <= prefs["max_stay"] + 7
        )
    except (ValueError, TypeError):
        return False


def options(data, origin, dest, day, rules=None):
    for choice in sorted(serpapi.flatten(data), key=lambda it: it["price"] or 1e9):
        segs = choice["segments"]
        if not segs or not choice["price"] or choice["price"] <= 0 or mixed_cabin(segs):
            continue
        if segs[0]["from"] != origin or segs[-1]["to"] != dest or str(segs[0]["dep"])[:10] != day:
            continue
        if any(not all(s.get(k) for k in ("flight", "from", "to", "dep", "arr")) for s in segs):
            continue
        try:
            for s in segs:
                dt.datetime.fromisoformat(s["arr"])
                dt.datetime.fromisoformat(s["dep"])
        except ValueError:
            continue
        if any(x["to"] != y["from"] or x["arr"] >= y["dep"] for x, y in itertools.pairwise(segs)):
            continue
        if itinerary.stop_problem(segs, rules):
            continue
        yield choice


def search(search_fn, item, row, prefs, rules=None):
    if not eligible(item, row, prefs):
        return None
    o, d = item["route"].split("-")
    ret = item.get("jaw", d)
    a, b = row["outbound_date"], row.get("return_date")
    params = {
        "travel_class": "3",
        "adults": "2",
        "type": "1" if b else "2",
        "departure_id": o,
        "arrival_id": d,
        "outbound_date": a,
    }
    if item.get("jaw"):
        params = {
            "type": "3",
            "travel_class": "3",
            "adults": "2",
            "multi_city_json": json.dumps(
                [{"departure_id": o, "arrival_id": d, "date": a}, {"departure_id": ret, "arrival_id": o, "date": b}]
            ),
        }
    elif b:
        params["return_date"] = b
    data = search_fn(params, fresh=True)
    if data is None:
        raise serpapi.BudgetExceeded("verification deferred")
    for out in options(data, o, d, a, rules):
        segs, total = out["segments"], out["price"]
        if b:
            if not out["departure_token"]:
                continue
            stay = stay_days(segs[-1]["arr"][:10], b)
            if not prefs["min_stay"] <= stay <= prefs["max_stay"]:
                continue
            selected = search_fn({**params, "departure_token": out["departure_token"]}, fresh=True)
            if selected is None:
                raise serpapi.BudgetExceeded("return verification deferred")
            inbound = next(options(selected, ret, o, b, rules), None)
            if not inbound:
                return None
            segs = segs + inbound["segments"]
            total = inbound["price"]  # selected full itinerary total, never sum the two responses
        query = f"2 adults business class {o} to {d} {a}" + (f" {ret} to {o} {b}" if b else " one way")
        url = "https://www.google.com/travel/flights?" + urlencode({"q": query, "curr": "AUD"})
        return Fare(
            "openjaw" if item.get("jaw") else "return" if b else "oneway",
            o,
            d,
            a,
            b,
            total,
            2,
            carriers=sorted({s["airline"] for s in segs if s["airline"]}),
            segments=segs,
            back_origin=item.get("jaw"),
            source=url,
            verified=True,
            direction=item["kind"],
            observed_at=dt.datetime.now().isoformat(timespec="seconds"),
        )
    return None
