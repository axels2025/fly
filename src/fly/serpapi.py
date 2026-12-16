"""SerpApi Google Flights client with a hard search budget and a local cache.

Every live call is counted in state/serpapi_usage.json. The budget is enforced in code, not by the LLM:
a call that would exceed the monthly or per-run cap raises BudgetExceeded instead of spending.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

import httpx

from . import secrets
from .config import ROOT

BASE = "https://serpapi.com/search.json"
STATE = ROOT / "state"
USAGE = STATE / "serpapi_usage.json"
CACHE = STATE / "serpapi_cache"
CACHE_HOURS = 20  # the same query within this window is served from disk at no cost


class BudgetExceeded(RuntimeError):
    pass


def _get(url: str, params: dict, timeout: int) -> dict:
    """GET with the api_key in the query string: errors are re-raised WITHOUT the URL (it contains the key)."""
    try:
        r = httpx.get(url, params=params, timeout=timeout)
    except Exception as e:  # noqa: BLE001 - network errors can carry the URL too
        raise RuntimeError(f"SerpApi request failed: {type(e).__name__}") from None
    if r.status_code >= 400:
        raise RuntimeError(f"SerpApi HTTP {r.status_code}")
    return r.json()


def _load_usage() -> dict:
    month = dt.date.today().strftime("%Y-%m")
    u = json.loads(USAGE.read_text()) if USAGE.exists() else {}
    if u.get("month") != month:
        u = {"month": month, "used": 0, "runs": {}}
    u.setdefault("days", {})
    return u


def usage() -> dict:
    return _load_usage()


def _count(run_id: str) -> None:
    u = _load_usage()
    u["used"] += 1
    u["runs"][run_id] = u["runs"].get(run_id, 0) + 1
    today = dt.date.today().isoformat()
    u["days"][today] = u["days"].get(today, 0) + 1
    STATE.mkdir(exist_ok=True)
    USAGE.write_text(json.dumps(u, indent=1))


def reconcile(used_remote: int | None) -> dict:
    """Trust the larger of our count and SerpApi's own count (e.g. searches made elsewhere)."""
    u = _load_usage()
    if used_remote is not None and used_remote > u["used"]:
        u["used"] = used_remote
        STATE.mkdir(exist_ok=True)
        USAGE.write_text(json.dumps(u, indent=1))
    return u


def search(params: dict, *, monthly_cap: int, run_cap: int, run_id: str, daily_cap: int = 10**6,
           fresh: bool = False) -> dict:
    """One SerpApi call (locally cached unless fresh=True). Raises BudgetExceeded when a cap would be passed."""
    p = {"engine": "google_flights", "currency": "AUD", "gl": "au", "hl": "en", **params}
    key = hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:24]
    f = CACHE / f"{key}.json"
    if not fresh and f.exists() and (dt.datetime.now().timestamp() - f.stat().st_mtime) < CACHE_HOURS * 3600:
        return json.loads(f.read_text())
    u = _load_usage()
    if u["used"] >= monthly_cap:
        raise BudgetExceeded(f"SerpApi monthly cap {monthly_cap} reached ({u['used']} used)")
    if u["runs"].get(run_id, 0) >= run_cap:
        raise BudgetExceeded(f"SerpApi per-run cap {run_cap} reached")
    if u["days"].get(dt.date.today().isoformat(), 0) >= daily_cap:
        raise BudgetExceeded(f"SerpApi daily cap {daily_cap} reached")
    try:
        data = _get(BASE, {**p, **({"no_cache": "true"} if fresh else {}), "api_key": secrets.get("serpapi", "api_key")}, 60)
    finally:
        _count(run_id)
    if data.get("error"):
        if "hasn't returned any results" not in str(data["error"]):
            raise RuntimeError("SerpApi returned an error")
        data = {"no_results": True}  # a valid answer ("nothing flies"), cached like any other
    data.pop("search_metadata", None)
    data.pop("search_parameters", None)  # never keep anything key-adjacent on disk
    CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data))
    return data


def account() -> dict:
    """Plan and remaining searches according to SerpApi (free; does not count as a search)."""
    d = _get("https://serpapi.com/account.json", {"api_key": secrets.get("serpapi", "api_key")}, 20)
    return {k: d.get(k) for k in ("plan_name", "searches_per_month", "plan_searches_left", "this_month_usage")}


def flatten(data: dict) -> list[dict]:
    """Itineraries from a Google Flights result: price, per-segment cabin/airline, layovers, token."""
    out = []
    for group in ("best_flights", "other_flights"):
        for it in data.get(group) or []:
            segs = it.get("flights") or []
            out.append({
                "price": it.get("price"),
                "segments": [{
                    "from": s.get("departure_airport", {}).get("id"),
                    "to": s.get("arrival_airport", {}).get("id"),
                    "dep": s.get("departure_airport", {}).get("time"),
                    "arr": s.get("arrival_airport", {}).get("time"),
                    "airline": s.get("airline"),
                    "flight": s.get("flight_number"),
                    "cabin": s.get("travel_class"),
                    "minutes": s.get("duration"),
                    "plane": s.get("airplane"),
                } for s in segs],
                "layovers": [{"airport": x.get("id"), "minutes": x.get("duration"), "overnight": x.get("overnight")}
                             for x in it.get("layovers") or []],
                "total_minutes": it.get("total_duration"),
                "departure_token": it.get("departure_token"),
                "booking_token": it.get("booking_token"),
            })
    return out
