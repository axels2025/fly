"""Combine independently priced tickets, preserving through-ticket and household boundaries."""

from __future__ import annotations

import datetime as dt
import itertools
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from . import cabins, funding, itinerary
from .cash import recent
from .cashfare import in_window, mixed_cabin, stay_days


@dataclass(frozen=True)
class Ticket:
    origin: str
    dest: str
    dep: str
    arr: str
    cash: float  # per person, including tax, excluding any new points purchases
    source: str
    observed: str
    flights: str
    program: str = ""
    points: int = 0
    rate: float = 0
    back: str = ""  # intact return ticket
    jaw: str = ""
    warning: str = ""
    deadline: str = ""
    back_dep: str = ""
    back_arr: str = ""


@dataclass(frozen=True)
class Result:
    tickets: tuple[Ticket, ...]
    cash: float  # all travellers together
    value: float
    notes: tuple[str, ...]
    valid: bool
    stay: int | None
    deadline: str
    estimate: bool = False  # only the points purchase is unconfirmed
    feeder: str = ""  # reminder about unpriced flights to the departure city
    pax: int = 2

    @property
    def total(self):
        return round(self.cash + self.value, 2)

    @property
    def kind(self):
        if all(t.program for t in self.tickets):
            return "points"
        if any(t.program for t in self.tickets):
            return "cash + points"
        return "cash"

    @property
    def key(self):
        return "|".join(
            f"{t.origin}-{t.dest}-{t.dep}-{t.back}-{t.jaw}-{t.program}-{t.flights}" for t in self.tickets
        )

    def describe(self):
        parts = []
        for t in self.tickets:
            ret = f" / {t.jaw or t.dest}–{t.origin} {t.back}" if t.back else ""
            parts.append(f"{t.origin}–{t.dest} {t.dep[:10]}{ret} {t.flights} {t.program}".strip())
        expiry = f" · deadline {self.deadline}" if self.deadline else ""
        return (
            f"{self.kind} · A${self.total / self.pax:,.2f} pp · A${self.total:,.2f} for {cabins.party(self.pax)} · "
            f"cash A${self.cash:,.2f}, points used valued at A${self.value:,.2f}{expiry}\n" + " + ".join(parts)
            + (f" · {self.feeder}" if self.feeder else "")
        )


def cash_tickets(records, hours, rules=None, want="business", pax=2):
    for f in records:
        if not f.get("verified") or f["pax"] != pax or not recent(f["observed_at"], hours):
            continue
        segs = f["segments"]
        if not segs or mixed_cabin(segs, want) or f["total_aud"] <= 0:
            continue
        if any(itinerary.stop_problem(p, rules) for p in itinerary.directions(segs)):
            continue
        b = f.get("back_date") or ""
        d = f["dest"]
        arrival = next((s["arr"] for s in segs if s["to"] == d), None)
        if not arrival or (
            b
            and (
                segs[-1]["to"] != f["origin"]
                or not any(s["from"] == (f.get("back_origin") or d) and s["dep"][:10] == b for s in segs)
            )
        ):
            continue
        inbound = next(
            (s["dep"] for s in segs if s["from"] == (f.get("back_origin") or d) and s["dep"][:10] == b), ""
        )
        yield Ticket(
            f["origin"],
            d,
            segs[0]["dep"],
            arrival,
            f["total_aud"] / pax,
            f["source"],
            f["observed_at"],
            " ".join(s["flight"] for s in segs),
            back=b,
            jaw=f.get("back_origin") or "",
            warning=f.get("warning", ""),
            deadline=f.get("deadline", ""),
            back_dep=inbound,
            back_arr=segs[-1]["arr"] if b else "",
        )


def manual_tickets(quotes, hours, today, pax=2):
    """Time-limited seller confirmations, including companion, through-stopover and upgrade quotes."""
    for q in quotes:
        if not (
            q.get("confirmed")
            and q.get("business_all_long_legs")
            and q.get("pax") == pax
            and q.get("source", "").startswith("https://")
            and q.get("until", "") >= today
            and q.get("total_aud", 0) > 0
            and recent(q.get("observed"), hours)
        ):
            continue
        if q.get("type") == "upgrade" and not q.get("upgrade_confirmed_for_two"):
            continue
        if q.get("back") and (not q.get("max_stay_days") or stay_days(q["arr"], q["back"]) > q["max_stay_days"]):
            continue
        yield Ticket(
            q["origin"],
            q["dest"],
            q["dep"],
            q["arr"],
            q["total_aud"] / pax,
            q["source"],
            q["observed"],
            q["flights"],
            q.get("program", ""),
            q.get("points_pp", 0),
            q.get("rate", 0),
            q.get("back", ""),
            q.get("jaw", ""),
            deadline=q["until"],
        )


def award_tickets(candidates, details, hours, now, rules=None, pax=2):
    """Only dated, flight-specific options can graduate from the estimates note."""
    for c in candidates:
        det = details.get(c.award_id, {})
        if det.get("updated") != c.updated or not c.updated:
            continue
        stamp = dt.datetime.fromisoformat(c.updated).astimezone()
        if not dt.timedelta() <= now.astimezone() - stamp <= dt.timedelta(hours=hours):
            continue
        for opt in det.get("options", []):
            fl = opt["flights"]
            if (
                not fl
                or opt.get("seats", 0) < pax
                or not opt.get("points")
                or opt.get("mixed")
                or opt.get("aud") is None
                or opt["aud"] < 0
                or not all(s.get("no") and s.get("dep") and s.get("arr") for s in fl)
            ):
                continue
            if f"{fl[0]['from']}-{fl[-1]['to']}" != c.route or fl[0]["dep"][:10] != c.date:
                continue
            if any(a["to"] != b["from"] or a["arr"] >= b["dep"] for a, b in itertools.pairwise(fl)):
                continue
            if itinerary.stop_problem(fl, rules):
                continue
            yield Ticket(
                fl[0]["from"],
                fl[-1]["to"],
                fl[0]["dep"],
                fl[-1]["arr"],
                opt["aud"],
                "https://seats.aero/search",
                c.updated,
                " ".join(s["no"] for s in fl),
                c.program,
                int(opt["points"]),
                c.price_aud_per_1000,
            )


def compare(tickets, prefs, accounts, au, eu, today, target=5000):
    """Return tickets, and pairs of one-ways. Each direction is a single booking, never split on the way."""
    pax = prefs.get("pax", 2)
    outs, backs, returns = [], [], []
    for t in tickets:
        if t.deadline and t.deadline < today or t.cash < 0 or t.points < 0 or bool(t.points) != bool(t.program):
            continue
        if t.back:
            if t.origin in au and t.dest in eu and (t.jaw or t.dest) in eu:
                returns.append(t)
        elif t.origin in au and t.dest in eu and not in_window(t.dep, prefs["out_window"]):
            outs.append(t)
        elif t.origin in eu and t.dest in au and not in_window(t.dep, prefs["back_window"]):
            backs.append(t)

    @lru_cache(maxsize=8192)
    def quote(prog, amount, rate):
        return funding.fund(prog, amount, accounts.get(prog, []), rate, today, pax)

    def price(parts, stay, position):
        need = defaultdict(int)
        rates = {}
        notes = []
        valid = funded = True
        deadlines = [t.deadline for t in parts if t.deadline]
        paid = pax * (sum(t.cash for t in parts) + position)
        value = 0
        if position:
            notes.append(f"Positioning estimate A${position:,.0f} pp included")
        for t in parts:
            if t.warning:
                notes.append(t.warning)
                valid = False
            if t.program:
                need[t.program] += pax * t.points
                rates[t.program] = t.rate
        costs = {prog: quote(prog, n, rates[prog]) for prog, n in need.items()}
        for c in costs.values():
            paid += c.cash
            value += c.value
            funded &= c.valid
            notes.append(c.detail)
            if c.deadline:
                deadlines.append(c.deadline)
        for prog, n in need.items():
            c = costs[prog]
            space = pax * (target if stay else target / 2) - paid - value + c.cash + c.value
            if space < 0:
                notes.append(f"{prog} · other costs already exceed the target by A${-space:,.2f}")
                continue
            notes.append(
                f"{prog} budget A${space:,.2f} for {n:,} points · ceiling A${max(0, space) * 1000 / n:.2f}/1,000 before rounding"
            )
        return Result(parts, round(paid, 2), round(value, 2), tuple(notes), valid and funded, stay, min(deadlines, default=""), valid and not funded,
                      itinerary.own_flight(*[x for p in parts for x in (p.origin, p.dest) if x in au]).removeprefix(" · "), pax)

    for t in returns:
        stay = stay_days(t.arr, t.back)
        if (
            not in_window(t.dep, prefs["out_window"])
            and not in_window(t.back, prefs["back_window"])
            and prefs["min_stay"] <= stay <= prefs["max_stay"]
        ):
            yield price((t,), stay, au[t.origin] * 2 + eu[t.dest] + eu[t.jaw or t.dest])
    for b in backs:
        yield price((b,), None, eu[b.origin] + au[b.dest])
    for o in outs:
        there = au[o.origin] + eu[o.dest]
        yield price((o,), None, there)
        for b in backs:
            stay = stay_days(o.arr, b.dep)
            if prefs["min_stay"] <= stay <= prefs["max_stay"]:
                yield price((o, b), stay, there + eu[b.origin] + au[b.dest])
