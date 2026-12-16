"""Combine independently priced tickets, preserving through-ticket and household boundaries."""

from __future__ import annotations

import datetime as dt
import itertools
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from . import funding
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
    cash: float  # both travellers
    value: float
    notes: tuple[str, ...]
    valid: bool
    stay: int | None
    deadline: str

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
            f"{self.kind} · A${self.total / 2:,.2f} pp · A${self.total:,.2f} for two · "
            f"cash A${self.cash:,.2f}, points used valued at A${self.value:,.2f}{expiry}\n" + " + ".join(parts)
        )


def cash_tickets(records, hours):
    for f in records:
        if not f.get("verified") or f["pax"] != 2 or not recent(f["observed_at"], hours):
            continue
        segs = f["segments"]
        if not segs or mixed_cabin(segs) or f["total_aud"] <= 0:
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
            f["total_aud"] / 2,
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


def manual_tickets(quotes, hours, today):
    """Time-limited seller confirmations, including companion, through-stopover and upgrade quotes."""
    for q in quotes:
        if not (
            q.get("confirmed")
            and q.get("business_all_long_legs")
            and q.get("pax") == 2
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
            q["total_aud"] / 2,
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


def award_tickets(candidates, details, hours, now):
    """Only dated, flight-specific options can graduate from the estimates note."""
    for c in candidates:
        det = details.get(c.award_id, {})
        if not recent(det.get("at"), hours) or det.get("updated") != c.updated or not c.updated:
            continue
        stamp = dt.datetime.fromisoformat(c.updated).astimezone()
        if not dt.timedelta() <= now.astimezone() - stamp <= dt.timedelta(hours=hours):
            continue
        for opt in det.get("options", []):
            fl = opt["flights"]
            if (
                not fl
                or opt.get("seats", 0) < 2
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


def compare(tickets, prefs, cfg, accounts, au, eu, stops, today, target=5000):
    by_origin = defaultdict(list)
    returns = []
    outer = []
    inner = []
    for t in tickets:
        if t.deadline and t.deadline < today or t.cash < 0 or t.points < 0 or bool(t.points) != bool(t.program):
            continue
        if t.back:
            if t.origin in au and t.dest in eu and (t.jaw or t.dest) in eu:
                returns.append(t)
            elif t.origin in au and t.dest in stops and not t.jaw and t.back_dep:
                outer.append(t)
            elif t.origin in stops and t.dest in eu and (t.jaw or t.dest) in eu and t.back_arr:
                inner.append(t)
        else:
            by_origin[t.origin].append(t)

    def paths(start, end, window):
        for origin in start:
            for t in by_origin[origin]:
                if in_window(t.dep, window):
                    continue
                if t.dest in end:
                    yield (t,)
                elif t.dest in stops:
                    for u in by_origin[t.dest]:
                        if u.dest not in end:
                            continue
                        wait = dt.datetime.fromisoformat(u.dep) - dt.datetime.fromisoformat(t.arr)
                        if dt.timedelta(hours=cfg.get("min_transfer_hours", 3)) <= wait <= dt.timedelta(days=7):
                            yield (t, u)

    @lru_cache(maxsize=8192)
    def quote(prog, amount, rate):
        return funding.fund(prog, amount, accounts.get(prog, []), rate, today)

    def price(parts, stay, position, extra):
        need = defaultdict(int)
        rates = {}
        notes = []
        valid = True
        deadlines = [t.deadline for t in parts if t.deadline]
        paid = 2 * (sum(t.cash for t in parts) + position + extra)
        value = 0
        if position:
            notes.append(f"Positioning estimate A${position:,.0f} pp included")
        if extra:
            notes.append(
                f"Separate tickets · bags and buffer nights ≈A${extra:,.0f} pp included. No connection protection."
            )
        for t in parts:
            if t.warning:
                notes.append(t.warning)
                valid = False
            if t.program:
                need[t.program] += 2 * t.points
                rates[t.program] = t.rate
        costs = {prog: quote(prog, n, rates[prog]) for prog, n in need.items()}
        for c in costs.values():
            paid += c.cash
            value += c.value
            valid &= c.valid
            notes.append(c.detail)
            if c.deadline:
                deadlines.append(c.deadline)
        for prog, n in need.items():
            c = costs[prog]
            space = 2 * (target if stay else target / 2) - paid - value + c.cash + c.value
            if space < 0:
                notes.append(f"{prog} · other costs already exceed the target by A${-space:,.2f}")
                continue
            notes.append(
                f"{prog} budget A${space:,.2f} for {n:,} points · ceiling A${max(0, space) * 1000 / n:.2f}/1,000 before rounding"
            )
        return Result(parts, round(paid, 2), round(value, 2), tuple(notes), valid, stay, min(deadlines, default=""))

    def costs(path):
        position = prefs["positioning"][path[0].origin] + prefs["positioning"][path[-1].dest]
        extra = 0
        for a, b in itertools.pairwise(path):
            nights = stay_days(a.arr, b.dep)
            extra += cfg["bags_pp"] + cfg["buffer_night_pp"] * max(1, nights)
        return position, extra

    # Two independently priced business returns can nest around a stopover in each direction.
    for a in outer:
        for b in inner:
            if (
                a.dest != b.origin
                or in_window(a.dep, prefs["out_window"])
                or in_window(b.back, prefs["back_window"])
            ):
                continue
            stay = stay_days(b.arr, b.back)
            if not prefs["min_stay"] <= stay <= prefs["max_stay"]:
                continue
            times = [(a.arr, b.dep), (b.back_arr, a.back_dep)]
            if not all(
                dt.timedelta(hours=cfg.get("min_transfer_hours", 3))
                <= dt.datetime.fromisoformat(end) - dt.datetime.fromisoformat(start)
                <= dt.timedelta(days=7)
                for start, end in times
            ):
                continue
            extras = sum(cfg["bags_pp"] + cfg["buffer_night_pp"] * max(1, stay_days(x, y)) for x, y in times)
            yield price((a, b), stay, au[a.origin] * 2 + eu[b.dest] + eu[b.jaw or b.dest], extras)

    for t in returns:
        stay = stay_days(t.arr, t.back)
        if (
            not in_window(t.dep, prefs["out_window"])
            and not in_window(t.back, prefs["back_window"])
            and prefs["min_stay"] <= stay <= prefs["max_stay"]
        ):
            yield price((t,), stay, au[t.origin] * 2 + eu[t.dest] + eu[t.jaw or t.dest], 0)
    backs = list(paths(eu, au, prefs["back_window"]))
    for b in backs:
        yield price(b, None, *costs(b))
    for o in paths(au, eu, prefs["out_window"]):
        pos, extra = costs(o)
        yield price(o, None, pos, extra)
        for b in backs:
            stay = stay_days(o[-1].arr, b[0].dep)
            if prefs["min_stay"] <= stay <= prefs["max_stay"]:
                pos2, extra2 = costs(b)
                yield price(o + b, stay, pos + pos2, extra + extra2)
