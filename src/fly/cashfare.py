"""Deterministic cash-fare maths: per-direction price, stay length, mixed cabins, soft-preference flags, bands.

No LLM here. Prices are in AUD. A Google Flights price is the TOTAL for all adults in the query.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import cabins
from .evaluate import band


@dataclass
class Fare:
    trip: str                 # "oneway" | "return" | "openjaw"
    origin: str
    dest: str                 # for return: the turnaround airport
    out_date: str
    back_date: str | None
    total_aud: float          # whole booking, all passengers
    pax: int
    carriers: list[str] = field(default_factory=list)
    segments: list[dict] = field(default_factory=list)   # flatten() format; return leg appended if known
    back_origin: str | None = None                        # open-jaw: where the return starts
    seller: str | None = None
    source: str = ""
    observed_at: str = ""
    verified: bool = False    # True only for a SerpApi result with the trip's real pax/cabin/currency
    typical_pp: list | None = None  # Google's usual price range for this route/cabin, A$ per person

    direction: str = "out"

    @property
    def pp(self) -> float:
        return self.total_aud / max(self.pax, 1)


def stay_days(out_date: str, back_date: str | None) -> int | None:
    if not back_date:
        return None
    return (dt.date.fromisoformat(back_date[:10]) - dt.date.fromisoformat(out_date[:10])).days


def mixed_cabin(segments: list[dict], want: str = "business", min_minutes: int = 180) -> bool:
    """True if any segment longer than min_minutes is below the wanted cabin (short feeder hops are tolerated)."""
    if want == "economy":
        return False
    for s in segments:
        got = cabins.rank(s.get("cabin"))
        if got is None or not s.get("minutes") or (got < cabins.ORDER.index(want) and s["minutes"] > min_minutes):
            return True
    return False


def in_window(date: str, window: list[str] | None) -> int:
    """0 if inside the window, else how many days outside it."""
    if not window:
        return 0
    d = dt.date.fromisoformat(date[:10])
    a, b = (dt.date.fromisoformat(str(x)[:10]) for x in window)
    return 0 if a <= d <= b else (a - d).days if d < a else (d - b).days


@dataclass
class Assessment:
    per_direction: float      # A$ per person per direction, incl. positioning
    directions: int           # 1 or 2 trips this ticket covers
    band: str | None
    flags: list[str]
    blocking: list[str]       # flags that stop a push (but never drop the fare)
    stay: int | None
    saving_pct: float = 0.0       # vs cash business benchmark (per person per direction)
    over_economy: float = 0.0     # A$ pp more than a normal economy one-way
    economy_ref: float = 0.0


def assess(f: Fare, rules: dict, prefs: dict) -> Assessment:
    """prefs: out_window, back_window, min_stay, max_stay, bargain_stay, positioning {airport: A$ pp}."""
    flags: list[str] = []
    blocking: list[str] = []
    pos = prefs.get("positioning", {})

    def position(airport: str) -> float:
        if airport in pos:
            return float(pos[airport] or 0)
        flags.append(f"positioning to/from {airport} unknown (assumed A$300 pp)")
        return 300.0

    arrival = f.out_date
    if f.back_date and f.segments:
        arrival = next((s["arr"][:10] for s in f.segments if s.get("to") == f.dest and s.get("arr")), arrival)
    stay = stay_days(arrival, f.back_date)
    covers_both = False
    if f.trip in ("return", "openjaw") and stay is not None:
        lo, hi = prefs.get("min_stay", 150), prefs.get("bargain_stay", 190)
        covers_both = lo <= stay <= hi
        if covers_both and stay > prefs.get("max_stay", 180):
            flags.append(f"⚠️ {stay}-day stay (over {prefs.get('max_stay', 180)})")
        if covers_both:
            flags.append("verify max stay in fare rules (Google shows none)")

    positioning = position(f.origin) + position(f.dest)
    if f.trip in ("return", "openjaw"):
        positioning += position(f.back_origin or f.dest) + position(f.origin)
    if covers_both:
        directions = 2
        per_dir = (f.pp + positioning) / 2
    else:
        directions = 1
        per_dir = f.pp + positioning
        if f.trip != "oneway":
            flags.append("⚠️ return used one-way (throw-away: airlines may object)" if stay is not None
                         else "return dates unknown")

    eco = float(prefs.get("economy_ref") or rules.get("cash_economy_benchmark_aud_pp") or 1250)
    out_off = in_window(f.out_date, prefs.get("back_window" if f.direction == "back" else "out_window"))
    if out_off:
        flags.append(f"⚠️ departs {out_off} days outside preferred dates")
    if f.back_date and covers_both:
        back_off = in_window(f.back_date, prefs.get("back_window"))
        if back_off:
            flags.append(f"⚠️ returns {back_off} days outside preferred dates")
    if not f.verified:
        blocking.append("unverified (feed/LLM price)")
    if not f.segments or mixed_cabin(f.segments, prefs.get("cabin", "business")):
        blocking.append("mixed cabin (a lower class on a long segment)")
    if f.pax != prefs.get("pax", 2):
        blocking.append("priced for another number of travellers")

    b = band(per_dir, rules)
    # soft preferences never drop a fare; out-of-preference fares only push when they are urgent-cheap
    if any(x.startswith("⚠️") for x in flags) and b not in ("urgent",):
        blocking.append("outside preferences and not cheap enough to override")
    bench = float(rules.get("cash_business_benchmark_aud_pp") or 4750)
    return Assessment(round(per_dir, 2), directions, b, flags, blocking, stay,
                      saving_pct=round(100 * (1 - per_dir / bench), 1), over_economy=round(per_dir - eco, 2),
                      economy_ref=eco)


def saving_line(a: Assessment, rules: dict) -> str:
    bench = float(rules.get("cash_business_benchmark_aud_pp") or 4750)
    more = (f"A${a.over_economy:,.0f} pp more than economy (≈A${a.economy_ref:,.0f})" if a.over_economy >= 0
            else f"A${-a.over_economy:,.0f} pp LESS than economy (≈A${a.economy_ref:,.0f})")
    return f"{a.saving_pct:.0f}% below a typical business one-way (≈A${bench:,.0f} pp) · {more}"


def dedupe_key(f: Fare, direction: str) -> str:
    d = dt.date.fromisoformat(f.out_date[:10])
    bucket = d.toordinal() // 7  # ~±3 days
    return f"{direction}|{'/'.join(sorted(f.carriers))}|{f.origin}|{f.dest}|{f.trip}|{bucket}"


def should_realert(prev: dict | None, per_direction: float, now: dt.datetime, drop_pct: float = 5,
                   days: int = 7) -> bool:
    if not prev:
        return True
    if per_direction <= prev["per_direction"] * (1 - drop_pct / 100):
        return True
    return (now - dt.datetime.fromisoformat(prev["at"])).days >= days
