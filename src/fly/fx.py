"""Currency conversion to AUD (ECB rates via frankfurter), cached per day in state/."""

from __future__ import annotations

import datetime as dt
import json

import httpx

from .config import ROOT

CACHE = ROOT / "state" / "fx.json"


def rates() -> dict[str, float]:
    """Units of currency X per 1 AUD."""
    today = dt.date.today().isoformat()
    if CACHE.exists():
        data = json.loads(CACHE.read_text())
        if data.get("date") == today:
            return data["rates"]
    r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"base": "AUD"}, timeout=20)
    r.raise_for_status()
    data = {"date": today, "rates": {**r.json()["rates"], "AUD": 1.0}}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data))
    return data["rates"]


def to_aud(amount: float, currency: str | None) -> float | None:
    if amount is None:
        return None
    cur = (currency or "AUD").upper()
    r = rates()
    if cur not in r:
        return None
    return amount / r[cur]
