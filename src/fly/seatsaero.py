"""seats.aero Partner API (Pro, personal use): cached award availability."""

from __future__ import annotations

import datetime as dt
import json

import httpx

from . import secrets
from .config import ROOT

BASE = "https://seats.aero/partnerapi"
CACHE_DIR = ROOT / "state" / "awards"


def _get(path: str, params: dict) -> dict:
    key = secrets.get("seatsaero", "api_key")
    r = httpx.get(f"{BASE}{path}", params=params,
                  headers={"Partner-Authorization": key, "accept": "application/json"}, timeout=60)
    r.raise_for_status()
    return r.json()


class Results(list):
    truncated = False  # True when more pages existed than were read


def cached_search(origins: list[str], dests: list[str], start: str, end: str,
                  cabins: str = "business", max_pages: int = 5) -> list[dict]:
    out, seen, skip, cursor = Results(), set(), 0, None
    for _ in range(max_pages):
        params = {"origin_airport": ",".join(origins), "destination_airport": ",".join(dests),
                  "start_date": start, "end_date": end, "cabins": cabins, "take": 1000,
                  "order_by": "lowest_mileage", "skip": skip}
        if cursor is not None:
            params["cursor"] = cursor
        data = _get("/search", params)
        for item in data.get("data", []):
            if item["ID"] not in seen:
                seen.add(item["ID"])
                out.append(item)
        skip += len(data.get("data", []))
        cursor = data.get("cursor", cursor)
        if not data.get("hasMore"):
            break
    else:
        out.truncated = True
    return out


def trips(availability_id: str) -> dict:
    return _get(f"/trips/{availability_id}", {})


def business_with_seats(items: list[dict], pax: int = 2, unknown: list | None = None, letter: str = "J") -> list[dict]:
    """Flatten to the fields we care about: space with >= pax seats in one cabin (Y, W, J or F; business by default)."""
    rows = []
    for a in items:
        if unknown is not None and a.get(f"{letter}Available") and not a.get(f"{letter}RemainingSeats"):
            route = a.get("Route") or {}
            unknown.append(
                {
                    "source": a["Source"],
                    "date": a["Date"],
                    "points": a.get(f"{letter}MileageCost"),
                    "route": f"{route.get('OriginAirport')}-{route.get('DestinationAirport')}",
                }
            )
        if not a.get(f"{letter}Available") or (a.get(f"{letter}RemainingSeats") or 0) < pax:
            continue
        cost = int(a.get(f"{letter}MileageCost") or 0)
        if cost <= 0:
            continue
        r = a.get("Route") or {}
        rows.append({
            "id": a["ID"], "source": a["Source"], "date": a["Date"],
            "origin": r.get("OriginAirport"), "dest": r.get("DestinationAirport"),
            "points_pp": cost, "seats": a.get(f"{letter}RemainingSeats"),
            "airlines": a.get(f"{letter}Airlines"), "direct": a.get(f"{letter}Direct"),
            "updated": a.get("UpdatedAt"),
        })
    return rows


def save_snapshot(name: str, rows: list[dict]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    (CACHE_DIR / f"{stamp}-{name}.json").write_text(json.dumps(rows, indent=1))
