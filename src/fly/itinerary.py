"""Actual flights of a trip: times, connections, waits, aircraft, door-to-door time, comfort warnings.

Deterministic, no LLM. All times are LOCAL airport times as naive "YYYY-MM-DDTHH:MM" strings (seats.aero
labels them with a "Z" but they are local; Google Flights gives local times too). A wait is always at one
airport, so arrival and next departure share a time zone and can be subtracted. Door-to-door time is the sum
of the bookings' own durations plus the waits between bookings, so time zones never matter.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import itertools
import re
from dataclasses import dataclass, field

CITY = {
    "MEL": "Melbourne", "SYD": "Sydney", "BNE": "Brisbane", "PER": "Perth", "ADL": "Adelaide", "CBR": "Canberra",
    "OOL": "Gold Coast", "CNS": "Cairns", "DRW": "Darwin", "AKL": "Auckland", "CHC": "Christchurch",
    "SIN": "Singapore", "KUL": "Kuala Lumpur", "BKK": "Bangkok", "HKG": "Hong Kong", "TPE": "Taipei",
    "NRT": "Tokyo", "HND": "Tokyo", "ICN": "Seoul", "PVG": "Shanghai", "PEK": "Beijing", "CAN": "Guangzhou",
    "MNL": "Manila", "CGK": "Jakarta", "DPS": "Bali", "SGN": "Ho Chi Minh City", "HAN": "Hanoi", "DEL": "Delhi",
    "BOM": "Mumbai", "CMB": "Colombo", "DOH": "Doha", "DXB": "Dubai", "AUH": "Abu Dhabi", "MCT": "Muscat",
    "BAH": "Bahrain", "RUH": "Riyadh", "JED": "Jeddah", "CAI": "Cairo", "IST": "Istanbul", "ADD": "Addis Ababa",
    "FRA": "Frankfurt", "MUC": "Munich", "DUS": "Düsseldorf", "HAM": "Hamburg", "BER": "Berlin", "CGN": "Cologne",
    "STR": "Stuttgart", "AMS": "Amsterdam", "CDG": "Paris", "ORY": "Paris", "BRU": "Brussels", "LHR": "London",
    "ZRH": "Zurich", "VIE": "Vienna", "HEL": "Helsinki", "CPH": "Copenhagen", "FCO": "Rome", "MXP": "Milan",
    "SZX": "Shenzhen", "XMN": "Xiamen", "CTU": "Chengdu", "TFU": "Chengdu", "WUH": "Wuhan", "CKG": "Chongqing",
    "PKX": "Beijing", "KIX": "Osaka", "TAO": "Qingdao", "KMG": "Kunming", "HKT": "Phuket", "DAC": "Dhaka",
    "KTM": "Kathmandu", "MLE": "Malé", "BLR": "Bangalore", "MAA": "Chennai", "KWI": "Kuwait", "AMM": "Amman",
    "NBO": "Nairobi", "JNB": "Johannesburg", "SCL": "Santiago", "LAX": "Los Angeles", "SFO": "San Francisco",
    "YVR": "Vancouver", "NAN": "Nadi", "GVA": "Geneva", "ZHT": "Geneva station", "MAD": "Madrid", "BCN": "Barcelona", "LIS": "Lisbon", "ATH": "Athens", "WAW": "Warsaw", "PRG": "Prague",
    "AVV": "Avalon", "HBA": "Hobart", "LST": "Launceston", "NTL": "Newcastle", "MCY": "Sunshine Coast", "TSV": "Townsville",
    "WLG": "Wellington", "ZQN": "Queenstown", "PPT": "Tahiti", "NOU": "Nouméa", "RAR": "Rarotonga", "APW": "Samoa", "VLI": "Port Vila",
    "LGW": "London Gatwick", "STN": "London Stansted", "MAN": "Manchester", "EDI": "Edinburgh", "DUB": "Dublin", "NCE": "Nice",
    "LYS": "Lyon", "BUD": "Budapest", "KRK": "Krakow", "ARN": "Stockholm", "OSL": "Oslo", "KEF": "Reykjavik", "VCE": "Venice",
    "NAP": "Naples", "OPO": "Porto", "AGP": "Malaga", "SAW": "Istanbul Sabiha", "NUE": "Nuremberg", "HAJ": "Hanover", "LEJ": "Leipzig",
    "BRE": "Bremen", "DTM": "Dortmund", "FMO": "Münster", "NRN": "Weeze", "DRS": "Dresden", "FKB": "Karlsruhe", "EIN": "Eindhoven",
    "RTM": "Rotterdam", "GRQ": "Groningen", "MST": "Maastricht", "LUX": "Luxembourg", "CRL": "Charleroi", "BSL": "Basel",
    "CTS": "Sapporo", "FUK": "Fukuoka", "OKA": "Okinawa", "NGO": "Nagoya", "PUS": "Busan", "DAD": "Da Nang", "PNH": "Phnom Penh",
    "SAI": "Siem Reap", "CNX": "Chiang Mai", "USM": "Koh Samui", "LGK": "Langkawi", "PEN": "Penang", "CEB": "Cebu", "DMK": "Bangkok Don Mueang",
    "MFM": "Macau", "LOP": "Lombok", "SUB": "Surabaya", "HYD": "Hyderabad", "CCU": "Kolkata", "GOI": "Goa", "DWC": "Dubai World Central",
    "SHJ": "Sharjah", "DMM": "Dammam", "TLV": "Tel Aviv", "CPT": "Cape Town", "MRU": "Mauritius", "RUN": "Réunion", "CMN": "Casablanca",
    "JFK": "New York", "EWR": "New York Newark", "BOS": "Boston", "IAD": "Washington", "ORD": "Chicago", "DFW": "Dallas", "IAH": "Houston",
    "MIA": "Miami", "MCO": "Orlando", "SEA": "Seattle", "LAS": "Las Vegas", "SAN": "San Diego", "HNL": "Honolulu", "OGG": "Maui",
    "YYZ": "Toronto", "YUL": "Montreal", "YYC": "Calgary", "MEX": "Mexico City", "CUN": "Cancún", "GRU": "São Paulo", "GIG": "Rio de Janeiro",
    "EZE": "Buenos Aires", "LIM": "Lima", "BOG": "Bogotá",
}
# single-aisle jets: on a long flight the "business" seat is often a recliner, not a flat bed
NARROWBODY = re.compile(r"\b(737|7M8|A?3(19|20|21)(neo)?|A220|E1[79]\d|E2|CRJ|Embraer|Airbus A3(19|20|21))", re.IGNORECASE)

DEFAULTS = {"max_hours": 30, "long_wait_hours": 6, "min_self_transfer_hours": 3, "narrowbody_hours": 3, "short_connection_minutes": 60,
            "early_hour": 6, "tie_aud_pp": 150}


# Stops the travellers accept. Unlike the comfort flags these are strict: a trip that breaks them is not shown.
STOPS = {
    "max_wait_hours": 6,  # longer than this must be a real city stop
    "min_stopover_hours": 24,
    "max_stopover_hours": 48,
    "stopover_airports": ["BKK", "DMK", "SIN", "HAN", "DOH", "DXB", "DWC", "SHJ", "AUH", "MCT", "BAH", "KWI",
                          "RUH", "JED", "DMM", "AMM"],  # ["ANY"] = every city, [] = none
    "max_stops": 2,  # per direction; 0 = direct flights only
    "max_journey_hours": None,  # longest travel time per direction, city stopovers not counted
    "avoid_airlines": [],  # two-letter codes, e.g. ["MU"]
}


def stop_rules(rules: dict | None) -> dict:
    return {**STOPS, **((rules or {}).get("stops") or {})}


def stop_problem(flights: list[dict], rules: dict | None = None) -> str | None:
    """Why the flights in one direction are not acceptable, or None. Unknown times count as a problem."""
    r = stop_rules(rules)
    if len(flights) - 1 > int(r["max_stops"]):
        n = len(flights) - 1
        return f"{n} stop{'s' if n > 1 else ''} on the way"
    avoid = {str(x).upper() for x in r["avoid_airlines"] or []}
    for f in flights if avoid else []:
        code = str(f.get("flight") or f.get("no") or "").strip().upper()[:2]
        if code in avoid:
            return f"flies with {f.get('airline') or code}"
    moving = 0
    for a, b in itertools.pairwise(flights):
        m, where = _gap(a, b), city(a.get("to"))
        if m is None:
            return f"unknown connection time in {where}"
        if m < 0:
            return f"doesn't connect in {where}"
        moving += m if m < r["min_stopover_hours"] * 60 else 0
        if m <= r["max_wait_hours"] * 60:
            continue
        if m < r["min_stopover_hours"] * 60:
            return f"{hours(m)} wait in {where}"
        if m > r["max_stopover_hours"] * 60:
            return f"{hours(m)} stop in {where}"
        if a.get("to") not in (r["stopover_airports"] or []) and "ANY" not in (r["stopover_airports"] or []):
            return f"{hours(m)} stop in {where}, not a stopover city"
    longest = r["max_journey_hours"]
    if longest:
        flying = [f.get("minutes") or f.get("min") for f in flights]
        if all(flying) and sum(flying) + moving > float(longest) * 60:
            return f"{hours(sum(flying) + moving)} journey"
    return None


def directions(flights: list[dict], stay_days: int = 5) -> list[list[dict]]:
    """Split a return itinerary at the turnaround: by the direction stored with each flight, or, for fares stored
    before that existed, at any gap of 5+ days."""
    if flights and all("leg" in f for f in flights):
        return [list(g) for _, g in itertools.groupby(flights, key=lambda f: f["leg"])]
    parts: list[list[dict]] = []
    for f in flights:
        gap = _gap(parts[-1][-1], f) if parts else None
        if not parts or (gap is not None and gap >= stay_days * 1440):
            parts.append([])
        parts[-1].append(f)
    return parts


HOME = ("MEL", "AVV")
_home = contextvars.ContextVar("home", default=HOME)


def home() -> tuple:
    """Airports that need no feeder flight for the trip being worked on, the main one first."""
    return _home.get()


class home_is:
    """with home_is(["SYD"]): everything inside treats Sydney as home. Per thread, so requests don't mix."""

    def __init__(self, airports):
        self.airports = tuple(airports or ()) or HOME

    def __enter__(self):
        self.token = _home.set(self.airports)

    def __exit__(self, *_):
        _home.reset(self.token)


def set_home(airports) -> None:
    _home.set(tuple(airports or ()) or HOME)


def own_flight(*airports: str) -> str:
    """Reminder that getting between home and another departure airport isn't in the price. Empty from home."""
    away = [city(a) for a in dict.fromkeys(airports) if a not in home()]
    return f" · plus your own flights {city(home()[0])}–{' and '.join(away)}" if away else ""


EUROPE = {
    "FRA", "MUC", "DUS", "HAM", "BER", "CGN", "STR", "NUE", "HAJ", "LEJ", "BRE", "DTM", "FMO", "NRN", "DRS",
    "FKB", "AMS", "EIN", "RTM", "GRQ", "MST", "CDG", "ORY", "NCE", "LYS", "BRU", "CRL", "LUX", "LHR", "LGW",
    "STN", "MAN", "EDI", "DUB", "ZRH", "GVA", "BSL", "VIE", "BUD", "PRG", "WAW", "KRK", "HEL", "CPH", "ARN",
    "OSL", "FCO", "MXP", "VCE", "NAP", "MAD", "BCN", "LIS", "OPO", "ATH", "IST", "SAW",
}
AUSTRALIA = {
    "MEL", "AVV", "SYD", "CBR", "ADL", "BNE", "OOL", "PER", "CNS", "DRW", "HBA", "AKL", "WLG", "CHC", "ZQN",
}


def region(codes) -> str:
    """A short name for a set of airports: a region if they are all in one, else the first few cities."""
    codes = list(codes)
    if len(codes) > 3 and set(codes) <= EUROPE:
        return "Europe"
    if len(codes) > 3 and set(codes) <= AUSTRALIA:
        return "Australia"
    names = list(dict.fromkeys(city(c) for c in codes))
    return ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")


def comfort_rules(rules: dict | None) -> dict:
    return {**DEFAULTS, **((rules or {}).get("comfort") or {})}


def city(code: str | None) -> str:
    return CITY.get(code or "", code or "?")


def _t(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "").replace(" ", "T")[:16])
    except ValueError:
        return None


def hm(minutes: float | None) -> str:
    if minutes is None:
        return "?"
    m = round(minutes)
    if 0 < m < 60:
        return f"{m} min"
    return f"{m // 60}h{m % 60:02d}" if m % 60 else f"{m // 60} h"


def hours(minutes: float) -> str:
    return f"{minutes / 60:.0f} h" if minutes >= 600 else hm(minutes)


# ------------------------------------------------------------------ sources
def from_seatsaero_trip(t: dict) -> dict:
    """One seats.aero /trips entry → a booking option: flights, total minutes, points, taxes (cents + currency)."""
    segs = sorted(t.get("AvailabilitySegments") or [], key=lambda s: s.get("Order") or 0)
    flights = [{"no": s.get("FlightNumber"), "from": s.get("OriginAirport"), "to": s.get("DestinationAirport"),
                "dep": str(s.get("DepartsAt") or "").replace("Z", "")[:16],
                "arr": str(s.get("ArrivesAt") or "").replace("Z", "")[:16],
                "min": s.get("Duration"), "plane": s.get("AircraftName") or s.get("AircraftCode")}
               for s in segs]
    return {"flights": flights, "minutes": t.get("TotalDuration"), "points": t.get("MileageCost"),
            "taxes": t.get("TotalTaxes"), "currency": t.get("TaxesCurrency"), "seats": t.get("RemainingSeats")}


def from_serpapi(segments: list[dict]) -> list[dict]:
    """serpapi.flatten() segments → flights."""
    return [{"no": s.get("flight"), "from": s.get("from"), "to": s.get("to"),
             "dep": str(s.get("dep") or "").replace(" ", "T")[:16], "arr": str(s.get("arr") or "").replace(" ", "T")[:16],
             "min": s.get("minutes"), "plane": s.get("plane"), "cabin": s.get("cabin")} for s in segments]


# ------------------------------------------------------------------ plan
@dataclass
class Plan:
    flights: list[dict]
    waits: list[dict]            # after flights[i]: {"i", "airport", "minutes", "self_transfer"}
    minutes: float | None        # door to door
    warnings: list[str] = field(default_factory=list)

    @property
    def workable(self) -> bool:
        """False when a flight leaves before the previous one lands (award dates that don't really connect)."""
        return not any(w["minutes"] is not None and w["minutes"] < 0 for w in self.waits)

    @property
    def start(self) -> dict:
        return self.flights[0]

    @property
    def end(self) -> dict:
        return self.flights[-1]


def build(bookings: list[dict], rules: dict | None = None) -> Plan | None:
    """bookings: options from from_seatsaero_trip (or {"flights": [...], "minutes": None}), in travel order.
    Between bookings is a self-transfer (separate tickets)."""
    if not bookings or any(not b.get("flights") for b in bookings):
        return None
    flights: list[dict] = []
    waits: list[dict] = []
    total: float | None = 0.0
    for b in bookings:
        fl = b["flights"]
        if flights:
            gap = _gap(flights[-1], fl[0])
            waits.append({"i": len(flights) - 1, "airport": fl[0]["from"], "minutes": gap, "self_transfer": True})
            total = None if total is None or gap is None else total + gap
        for k in range(len(fl) - 1):
            waits.append({"i": len(flights) + k, "airport": fl[k + 1]["from"], "minutes": _gap(fl[k], fl[k + 1]),
                          "self_transfer": False})
        own = b.get("minutes")
        if own is None:  # sum of flights + waits inside this booking
            parts = [f.get("min") for f in fl] + [w["minutes"] for w in waits if w["i"] >= len(flights)
                                                   and not w["self_transfer"]]
            own = None if any(p is None for p in parts) else sum(parts)
        total = None if total is None or own is None else total + own
        flights.extend(fl)
    p = Plan(flights, waits, total)
    if not p.workable:
        p.minutes = None
    p.warnings = warnings(p, rules)
    return p


def _gap(a: dict, b: dict) -> float | None:
    ta, tb = _t(a.get("arr")), _t(b.get("dep"))
    return None if ta is None or tb is None else (tb - ta).total_seconds() / 60


def pick(options_per_leg: list[list[dict]], rules: dict | None = None) -> Plan | None:
    """Prefer feasible combinations, then the shortest elapsed time."""
    from itertools import product
    if not options_per_leg or any(not o for o in options_per_leg):
        return None
    minimum = comfort_rules(rules)["min_self_transfer_hours"] * 60

    def score(p):
        unsafe = any(w["self_transfer"] and (w["minutes"] is None or w["minutes"] < minimum) for w in p.waits)
        return not p.workable, unsafe, p.minutes or 1e9

    return min(
        (p for combo in product(*options_per_leg) if (p := build(list(combo), rules))), key=score, default=None
    )


def _overnight(arr: str | None, minutes: float) -> bool:
    t = _t(arr)
    if t is None or minutes < 240:
        return False
    end = t + dt.timedelta(minutes=minutes)
    night = dt.datetime.combine(t.date(), dt.time(2)) if t.hour < 2 else \
        dt.datetime.combine(t.date() + dt.timedelta(days=1), dt.time(2))
    return t <= night <= end


def recliner_risk(f: dict, rules: dict | None = None) -> bool:
    """A long flight on a single-aisle jet, where business is often a recliner."""
    long = (f.get("min") or 0) >= comfort_rules(rules)["narrowbody_hours"] * 60
    return bool(f.get("plane") and long and NARROWBODY.search(str(f["plane"])))


def issues(p: Plan, rules: dict | None = None) -> list[tuple[int, str, str]]:
    """Comfort flags (never blocking) as (rank, short, long); rank 0 = matters most."""
    c = comfort_rules(rules)
    out: list[tuple[int, str, str]] = []
    if p.minutes is not None and p.minutes > c["max_hours"] * 60:
        out.append((3, f"{hours(p.minutes)} trip", f"{hours(p.minutes)} door to door"))
    for w in p.waits:
        m = w["minutes"]
        where = city(w["airport"])
        if m is None:
            continue
        if m < 0:
            out.append((0, "doesn't connect", (f"the flight from {where} leaves before you land there: "
                                               "not a workable pair")))
        elif w["self_transfer"]:
            nights = (_t(p.flights[w["i"] + 1]["dep"]).date() - _t(p.flights[w["i"]]["arr"]).date()).days
            stay = f"{nights} night{'s' if nights > 1 else ''}" if nights else hours(m)
            risk = " (tight!)" if m < c["min_self_transfer_hours"] * 60 else ""
            out.append((1, f"self-transfer {where}{risk}",
                        f"self-transfer in {where}, {stay}{risk}: separate bookings, no protection if late"))
        elif m < c["short_connection_minutes"]:
            out.append((1, f"{hm(m)} to change in {where}", f"only {hm(m)} to change planes in {where}"))
        elif _overnight(p.flights[w["i"]]["arr"], m):
            out.append((2, f"overnight wait {where}", f"{hours(m)} overnight wait in {where}"))
        elif m >= c["long_wait_hours"] * 60:
            out.append((4, f"{hours(m)} wait {where}", f"{hours(m)} wait in {where}"))
    for w in p.waits:
        a, b = p.flights[w["i"]]["to"], p.flights[w["i"] + 1]["from"]
        if a != b:
            out.append((5, f"airport change {city(a)}", f"change from {city(a)} ({a}) to {city(b)} ({b}) on your own"))
    for f in p.flights:
        if recliner_risk(f, rules):
            out.append((6, f"{short_plane(f['plane']).split()[0]} for {hm(f['min'])} {f['from']}→{f['to']}",
                        (f"{f.get('no') or 'a flight'} {f['from']}→{f['to']} is a {short_plane(f['plane'])} for "
                        f"{hm(f['min'])} (business may be a recliner)")))
    starts = [p.flights[0]] + [p.flights[w["i"] + 1] for w in p.waits if w["self_transfer"]]
    for f in starts:
        t = _t(f.get("dep"))
        if t is not None and t.hour < c["early_hour"]:
            out.append((7, f"{t:%H:%M} start", f"leaves {city(f['from'])} at {t:%H:%M}"))
    for f in p.flights:
        if re.search(r"train|rail|\bTRN\b|\bICE\b|\bTGV\b", str(f.get("plane") or ""), re.IGNORECASE):
            out.append((8, "train leg", f"{f.get('no') or 'one leg'} {city(f['from'])}→{city(f['to'])} is a train"))
    return out


def warnings(p: Plan, rules: dict | None = None) -> list[str]:
    """All comfort flags in words (for the details)."""
    return [x[2] for x in issues(p, rules)]


def flags(p: Plan, rules: dict | None = None, top: int = 2) -> str:
    """The few that matter most, very short, for the always-visible line: 'self-transfer Bangkok, night in Muscat airport'."""
    xs = [x[1] for x in sorted(issues(p, rules), key=lambda x: x[0]) if x[0] != 3]  # hours are shown already
    return ", ".join(xs[:top]) + (" …" if len(xs) > top else "")


def short_plane(name: str | None) -> str:
    s = re.sub(r"^(Airbus|Boeing)\s+", "", str(name or "")).replace("  All", "").strip()
    return s or "?"


# ------------------------------------------------------------------ rendering
def _clock(s: str | None) -> str:
    t = _t(s)
    return "?" if t is None else f"{t:%H:%M}"


def _day(s: str | None) -> str:
    t = _t(s)
    return "?" if t is None else f"{t.day} {t:%b}"


def route(p: Plan) -> str:
    """'via Perth, Singapore, Bangkok (2 nights, self-transfer), Muscat'"""
    stops = []
    for w in p.waits:
        name = city(w["airport"])
        if w["self_transfer"]:
            name += " (self-transfer)"
        elif w["minutes"] is not None and w["minutes"] >= 360:
            name += f" ({hours(w['minutes'])})"
        stops.append(name)
    return ("via " + ", ".join(stops)) if stops else "nonstop"


def headline(p: Plan) -> str:
    """'2 May 21:45 → 5 May 18:15 · 68 h · via …' (local times)."""
    span = f"{_day(p.start['dep'])} {_clock(p.start['dep'])} → {_day(p.end['arr'])} {_clock(p.end['arr'])}"
    dur = f" · {hours(p.minutes)}" if p.minutes is not None else ""
    return f"{span}{dur} · {route(p)}"


def lines(p: Plan) -> list[str]:
    """One line per flight, then the wait that follows it (local times; +1 = next day)."""
    out = []
    waits = {w["i"]: w for w in p.waits}
    for i, f in enumerate(p.flights):
        d, a = _t(f.get("dep")), _t(f.get("arr"))
        plus = (a.date() - d.date()).days if d and a else 0
        out.append(f"{_day(f.get('dep'))} {_clock(f.get('dep'))} {f['from']}→{f['to']} {_clock(f.get('arr'))}"
                   + (f"+{plus}" if plus > 0 else "")
                   + f" · {f.get('no') or '?'}" + (f" · {short_plane(f['plane'])}" if f.get("plane") else "")
                   + f" · {hm(f.get('min'))}")
        w = waits.get(i)
        if w:
            m = w["minutes"]
            if w["self_transfer"]:
                out.append(f"   🏨 {hours(m) if m is not None else '?'} in {city(w['airport'])}: new booking, check in again")
            else:
                arrived = f["to"]
                move = f" (to {city(w['airport'])} {w['airport']})" if arrived != w["airport"] else ""
                out.append(f"   ⏱ {hm(m)} in {city(arrived)}{move}")
    return out


def table(p: Plan) -> str:
    """Markdown table for vault notes."""
    rows = ["| date | flight | from → to | departs | arrives | aircraft | flying | then |",
            "|---|---|---|---|---|---|---|---|"]
    waits = {w["i"]: w for w in p.waits}
    for i, f in enumerate(p.flights):
        w = waits.get(i)
        then = ""
        if w:
            then = (f"🏨 {hours(w['minutes']) if w['minutes'] is not None else '?'} self-transfer in {city(w['airport'])}"
                    if w["self_transfer"] else f"{hm(w['minutes'])} in {city(w['airport'])}")
        rows.append(f"| {_day(f.get('dep'))} | {f.get('no') or '?'} | {city(f['from'])} → {city(f['to'])} | "
                    f"{_clock(f.get('dep'))} | {_day(f.get('arr'))} {_clock(f.get('arr'))} | "
                    f"{short_plane(f.get('plane')) if f.get('plane') else ''} | {hm(f.get('min'))} | {then} |")
    return "\n".join(rows)
