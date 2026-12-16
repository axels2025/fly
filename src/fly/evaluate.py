"""Deterministic cost maths. The LLM never does arithmetic on money."""

from __future__ import annotations

from dataclasses import dataclass, field

BANDS = [("urgent", "urgent_max_aud_pp"), ("high", "high_max_aud_pp"),
         ("normal", "notify_max_aud_pp"), ("digest", "digest_max_aud_pp")]


@dataclass
class Candidate:
    program: str
    route: str
    date: str
    points_pp: int
    price_aud_per_1000: float
    taxes_aud_pp: float | None
    seats: int
    airlines: str
    award_id: str = ""
    options: list = field(default_factory=list)  # flight options (itinerary.from_seatsaero_trip), if checked

    updated: str = ""

    @property
    def points_cost_pp(self) -> float:
        return self.points_pp / 1000 * self.price_aud_per_1000

    @property
    def total_pp(self) -> float:
        # Unknown taxes: assume a conservative A$600 pp so we never under-state the cost.
        return self.points_cost_pp + (self.taxes_aud_pp if self.taxes_aud_pp is not None else 600)


GREEN_BANDS = ("urgent", "high", "normal")


def label(b: str | None) -> str:
    """Human colour: green = alert straight away; yellow = listed in digest/weekly only."""
    return "🟢 GREEN" if b in GREEN_BANDS else "🟡 yellow" if b == "digest" else "⚪"


def band(total_pp: float, rules: dict) -> str | None:
    for name, key in BANDS:
        if total_pp <= rules[key]:
            return name
    return None


def saving_pct(total_pp: float, rules: dict) -> float:
    return 100 * (1 - total_pp / rules["cash_business_benchmark_aud_pp"])


@dataclass
class Journey:
    direction: str  # "outbound" | "return"
    legs: list[Candidate]
    ground_pp: float = 0.0  # positioning at both ends: MEL↔AU/NZ departure city + Europe airport↔home region

    @property
    def start(self) -> str:
        return self.legs[0].route.split("-")[0]

    @property
    def end(self) -> str:
        return self.legs[-1].route.split("-")[1]

    @property
    def europe_airport(self) -> str:
        return self.end if self.direction == "outbound" else self.start

    @property
    def au_airport(self) -> str:
        return self.start if self.direction == "outbound" else self.end

    @property
    def depart_date(self) -> str:
        return self.legs[0].date

    @property
    def arrive_date(self) -> str:
        plan = self.plan()
        return plan.end["arr"][:10] if plan and plan.end.get("arr") else self.legs[-1].date

    @property
    def total_pp(self) -> float:
        return sum(leg.total_pp for leg in self.legs) + self.ground_pp

    @property
    def key(self) -> str:
        return "|".join(f"{leg.program}:{leg.route}:{leg.date}" for leg in self.legs)

    def plan(self, rules: dict | None = None):
        """The actual flights (itinerary.Plan), or None when the trip detail has not been checked yet."""
        from .itinerary import pick
        return pick([leg.options for leg in self.legs], rules)

    @property
    def workable(self) -> bool:
        """False only when the checked flights can't connect; unchecked journeys count as workable."""
        p = self.plan()
        return p is None or p.workable

    @property
    def minutes(self) -> float | None:
        p = self.plan()
        return p.minutes if p else None

    def describe(self) -> str:
        out = " + ".join(f"{leg.route} {leg.date} ({leg.program}, {leg.points_pp:,} pts)" for leg in self.legs)
        if self.ground_pp:
            out += f" + ~A${self.ground_pp:,.0f} pp positioning ({self.positioning})"
        return out

    @property
    def positioning(self) -> str:
        parts = []
        if self.au_airport != "MEL":
            parts.append(f"MEL→{self.au_airport}" if self.direction == "outbound" else f"{self.au_airport}→MEL")
        parts.append(f"{self.europe_airport}→home region" if self.direction == "outbound"
                     else f"home region→{self.europe_airport}")
        return ", ".join(parts)


def build_journeys(legs: list[Candidate], origins: set[str], dests: set[str], stops: set[str],
                   direction: str, max_gap_days: int = 7, per_route_limit: int = 3,
                   ground: dict[str, float] | None = None) -> list[Journey]:
    """Complete trips only: direct origin→dest awards, or origin→stop + stop→dest within max_gap_days.

    ground: extra A$ pp to reach each end airport (economy positioning flight etc.); journeys whose start or end
    airport is not listed are dropped. Both ends are added.
    """
    import datetime as dt

    def split(c: Candidate) -> tuple[str, str]:
        a, b = c.route.split("-")
        return a, b

    out: list[Journey] = []
    first = [c for c in legs if split(c)[0] in origins and split(c)[1] in stops]
    second = [c for c in legs if split(c)[0] in stops and split(c)[1] in dests]
    for c in legs:
        a, b = split(c)
        if a in origins and b in dests:
            out.append(Journey(direction, [c]))
    # Keep distinct starting airports, dates and programmes through positioning.
    best_first: dict[tuple, Candidate] = {}
    for c in first:
        k = (split(c)[1], c.date, split(c)[0], c.program)
        if k not in best_first or c.total_pp < best_first[k].total_pp:
            best_first[k] = c
    best_second: dict[tuple, Candidate] = {}
    for c in second:
        k = (split(c)[0], split(c)[1], c.date, c.program)
        if k not in best_second or c.total_pp < best_second[k].total_pp:
            best_second[k] = c
    onward = {}
    for (stop, _, day, _program), leg in best_second.items():
        onward.setdefault((stop, day), []).append(leg)
    for (stop, d1, _origin, _prog), c1 in best_first.items():
        day1 = dt.date.fromisoformat(d1)
        for gap in range(max_gap_days + 1):
            day = str(day1 + dt.timedelta(days=gap))
            for c2 in onward.get((stop, day), []):
                out.append(Journey(direction,[c1,c2]))
    if ground is not None:
        out = [j for j in out if j.start in ground and j.end in ground]
        for j in out:
            j.ground_pp = float(ground[j.start] or 0) + float(ground[j.end] or 0)
    out.sort(key=lambda j: j.total_pp)
    # de-duplicate near-identical options: max N per route signature
    seen: dict[str, int] = {}
    result = []
    for j in out:
        sig = j.depart_date[:7]+" "+" ".join(leg.route for leg in j.legs)
        if seen.get(sig, 0) < per_route_limit:
            seen[sig] = seen.get(sig, 0) + 1
            result.append(j)
    return result


@dataclass
class Funding:
    program: str
    need: int            # points for all pax
    have: int            # household balance
    buyable_now: int | None  # under annual caps × accounts; None = cap unknown
    shortfall: int       # still missing after buying the max now (0 if cap unknown)

    def line(self) -> str:
        if self.buyable_now is None:
            return f"{self.program}: need {self.need:,} (have {self.have:,}), purchase cap unknown"
        status = "within nominal caps, check eligibility" if self.shortfall == 0 else f"short {self.shortfall:,} → needs a later promo ⏳"
        return (f"{self.program}: need {self.need:,} (have {self.have:,}), "
                f"estimated capacity {self.buyable_now:,} → {status}")


def funding_plan(journey: Journey, info: dict[str, dict], pax: int = 2, accounts: int = 2) -> list[Funding]:
    """info[program] = {"cap_year": int|None, "balance": int|None}. Caps are per account."""
    need: dict[str, int] = {}
    for leg in journey.legs:
        need[leg.program] = need.get(leg.program, 0) + leg.points_pp * pax
    out = []
    for prog, n in need.items():
        i = info.get(prog, {})
        have = int(i.get("balance") or 0)
        missing = max(0, n - have)
        cap = i.get("cap_year")
        if cap:
            buy = min(missing, int(cap) * accounts)
            out.append(Funding(prog, n, have, buy, missing - buy))
        else:
            out.append(Funding(prog, n, have, None, 0))
    return out


@dataclass
class RoundTrip:
    out: Journey
    back: Journey
    stay_days: int
    bargain_stretch: bool  # beyond the normal stay limit, allowed only because the return is a bargain

    @property
    def total_pp(self) -> float:
        return self.out.total_pp + self.back.total_pp


def pair_trips(outs: list[Journey], backs: list[Journey], min_stay: int, max_stay: int, bargain_stay: int,
               bargain_max_pp: float, limit: int = 15) -> list[RoundTrip]:
    """Pair outbound + return so the time in Europe fits the stay rule (bargain returns may stretch it)."""
    import datetime as dt
    pairs = []
    for o in outs:
        arrive = dt.date.fromisoformat(o.arrive_date)
        for b in backs:
            stay = (dt.date.fromisoformat(b.depart_date) - arrive).days
            if stay < min_stay or stay > bargain_stay:
                continue
            stretch = stay > max_stay
            if stretch and b.total_pp > bargain_max_pp:
                continue
            pairs.append(RoundTrip(o, b, stay, stretch))
    pairs.sort(key=lambda p: p.total_pp)
    seen, result = set(), []
    for p in pairs:  # one pair per (outbound route, return route) to keep the list varied
        sig = (" ".join(x.route for x in p.out.legs), " ".join(x.route for x in p.back.legs))
        if sig not in seen:
            seen.add(sig)
            result.append(p)
        if len(result) >= limit:
            break
    return result
