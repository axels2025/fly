"""Family trips: a person's own trip, searched by the same engine and rules as the main one.

A trip is a note in vault/Watches (see watches.py for its fields). `FamilyTrip` gives scan, fareview and board what
CashWatcher gives them for the main trip: prefs, rules, airports, and its own saved results in state/trips/<id>/.
All trips share one search allowance, so runs take turns: one for the main trip, one for a family trip.
"""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

from . import (
    board,
    cabins,
    fares,
    fareview,
    ignav,
    itinerary,
    people,
    scan,
    store,
    watches,
)
from .config import ROOT

STATE = ROOT / "state"
MEMBER_CHECKS = 3  # "Check now" per member and day; each takes 2–4 requests


class FamilyTrip:
    main = False

    def __init__(self, settings, w: watches.Watch):
        self.watch, self.id, self.title, self.owner, self.shared = w, w.id, w.title, w.owner, w.shared
        self.log: list[str] = []
        self.run_id = f"trip-{w.id}-{dt.datetime.now():%Y%m%d%H%M%S}"
        self.cfg = {"gateways": w.dests, "alternates": [], "every_route": True}
        limit = w.max_pp or 0
        self.r = {"stops": w.stops, "green_return_max_aud_pp": limit, "notify_max_aud_pp": limit}
        self.a = SimpleNamespace(s=settings, au_airports=lambda: dict.fromkeys(w.origins, 0.0),
                                 europe_airports=lambda: dict.fromkeys(w.dests, 0.0))
        # A new class, party or trip type starts with fresh results. The old ones stay on disk.
        self.dir = STATE / "trips" / w.id / f"{w.cabin}-{w.adults}-{w.children}-{w.trip}"

    @property
    def target(self) -> float | None:
        return self.watch.max_pp

    def home(self) -> list[str]:
        return self.watch.home or self.watch.origins

    def prefs(self) -> dict:
        w = self.watch
        lo, hi = (dt.date.fromisoformat(x) for x in w.depart)
        back = w.back or (str(lo + dt.timedelta(days=w.stay[0])), str(hi + dt.timedelta(days=w.stay[1] + 1)))
        return {"cabin": w.cabin, "adults": w.adults, "children": w.children, "pax": w.pax,
                "max_stops": int(itinerary.stop_rules(self.r)["max_stops"]), "home": self.home(), "starts": w.origins,
                "near": w.dests, "out_window": w.depart, "back_window": back, "min_stay": w.stay[0],
                "max_stay": w.stay[1], "positioning": dict.fromkeys([*w.origins, *w.dests], 0.0),
                "oneway": w.trip == "oneway"}

    def get(self, name: str, default):
        return store.read(self.dir / f"{name}.json", default)

    def put(self, name: str, value) -> None:
        store.write(self.dir / f"{name}.json", value)

    def best(self) -> list[dict]:
        hidden = fares.marked(self.get("trip_marks", {}), "hide")
        return fares.ranked(self.get("best_fares", {}), self.prefs(), self.r, not self.prefs()["oneway"], hidden)


def load(v, settings) -> list[FamilyTrip]:
    return [FamilyTrip(settings, w) for _, _, w in watches.load(v) if not watches.problems(w)]


def main_trip(agent):
    from .cash import CashWatcher
    return CashWatcher(agent)


def main_shared(agent) -> list[str]:
    return [str(x) for x in agent.rules().get("shared_with") or []]


def may_see(who: people.Person, trip) -> bool:
    return who.admin or who.name == trip.owner or who.name in trip.shared


def may_edit(who: people.Person, trip) -> bool:
    return who.admin or who.name == trip.owner


def allow_check(who: people.Person, state_get, state_set, today: str) -> bool:
    """Count one "Check now". Members have a few a day, so nobody uses up everyone's allowance."""
    used = state_get("member_checks", {})
    used = used if used.get("day") == today else {"day": today, "people": {}}
    if not who.admin and used["people"].get(who.name, 0) >= MEMBER_CHECKS:
        return False
    used["people"][who.name] = used["people"].get(who.name, 0) + 1
    state_set("member_checks", used)
    return True


# ---------------------------------------------------------------- the family's turn
def waiting(agent, now: dt.datetime) -> list[FamilyTrip]:
    """Active trips that can still be searched, whose owner still uses fly. Longest-waiting person first."""
    from .agent import _state
    served, folks = _state("family_served", {}), people.load(agent.v)
    todo = [t for t in load(agent.v, agent.s) if t.watch.active and t.owner in folks and watches.window(t.watch, now.date())]
    return sorted(todo, key=lambda t: (served.get("people", {}).get(t.owner, ""), served.get("trips", {}).get(t.id, "")))


def is_family_turn(agent, now: dt.datetime | None = None) -> bool:
    from .agent import _state
    return ignav.available(agent.s) and _state("scan_turn", {}).get("last") != "family" and bool(
        waiting(agent, now or dt.datetime.now()))


def search_next(agent, now: dt.datetime | None = None) -> str:
    """Search the trip that has waited longest. One with nothing to look up passes its turn on."""
    from .agent import _set_state, _state
    now = now or dt.datetime.now()
    out = []
    for t in waiting(agent, now)[:3]:
        before = ignav.usage()["total"]
        with itinerary.home_is(t.home()):
            note = scan.run(t, t.get, t.put, now)
            told = alerts(agent, t, now)
            _note_best(agent, t, now)
        served = _state("family_served", {})
        for kind, k in (("people", t.owner), ("trips", t.id)):
            served.setdefault(kind, {})[k] = now.isoformat(timespec="seconds")
        _set_state("family_served", served)
        out.append(f"{t.title}: {note}" + (f", {told} message(s)" if told else "")
                   + (f" ({'; '.join(t.log)})" if t.log else ""))
        if ignav.usage()["total"] > before:
            break
    return "family trips · " + (" | ".join(out) or "none waiting")


def alerts(agent, t: FamilyTrip, now: dt.datetime) -> int:
    """Messages to the owner and the people the trip is shared with."""
    if agent.dry_run:
        return 0
    folks = people.load(agent.v)

    def push(title, text, priority):
        for name in dict.fromkeys([t.owner, *(n for n in t.shared if n in folks)]):
            people.send(agent.s, folks, name, title, f"{t.title}\n{text}", priority)

    who, sent, prefs = SimpleNamespace(_push=push), t.get("trip_alerts", {}), t.prefs()
    book, target = t.get("best_fares", {}), t.target or 0
    n = board.saved_alerts(who, book, t.get("trip_marks", {}), sent, now, prefs)
    if target:
        n += board.lost_alerts(who, book, sent, target, prefs, now)
        n += board.fare_push(who, t.best(), sent, target, t.r, now, 24, quiet=True)
    t.put("trip_alerts", sent)
    return n


def _note_best(agent, t: FamilyTrip, now: dt.datetime) -> None:
    """Write the best real fare into the trip's note, so it also shows in Obsidian and in Telegram's /list."""
    for p, post, w in watches.load(agent.v):
        if w.id != t.id:
            continue
        best = t.best()
        f = next((f for f in best if fares.proven(f)), best[0] if best else None)
        w.meta.update(id=t.id, checked_cash=now.isoformat(timespec="seconds"), best_cash_pp=f and f["landed_pp"],
                      best_cash_detail=f and _line(f), problem=None)
        watches.write_results(p, post, w)


def _line(f: dict) -> str:
    o, d = f["route"].split("-")
    when = fareview.day(f["out"], not f["back"]) + (f" – {fareview.day(f['back'], True)}" if f["back"] else "")
    return f"{itinerary.city(o)} – {itinerary.city(d)}, {when}, {'/'.join(f['airlines'][:2])}"


def summary(t: FamilyTrip) -> str:
    """What is searched, in one line."""
    w, s = t.watch, itinerary.stop_rules(t.r)
    stops = {0: "direct only", 1: "up to 1 stop"}.get(int(s["max_stops"]), "up to 2 stops")
    stay = f" · {w.stay[0]}–{w.stay[1]} days" if w.trip == "return" else " · one way"
    return (f"{'/'.join(itinerary.city(c) for c in w.origins)} to {'/'.join(dict.fromkeys(itinerary.city(c) for c in w.dests))} · "
            f"leave {fareview.day(w.depart[0])} to {fareview.day(w.depart[1], True)}{stay} · {cabins.LABEL[w.cabin]} · "
            f"{cabins.travellers(w.adults, w.children)} · {stops}")
