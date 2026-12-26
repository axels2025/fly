"""Flexible searches ("watches") for anyone in vault/People. Deterministic maths; the LLM is not involved.

A watch note (vault/Watches/<title>.md) holds the request in frontmatter:
  owner, from [..], to [..], trip (return | oneway), depart_from, depart_to, stay_min, stay_max,
  cabin (economy | premium | business | first), pax, children (of those), max_price_aud_pp, sources [cash, award],
  status (active | paused), id, shared_with [..], home [..], back_from, back_to, and the flight rules max_stops,
  max_wait_hours, min_stopover_hours, max_stopover_hours, stopover_airports, max_journey_hours, avoid_airlines
and fly writes the latest results back (best_cash_*, best_award_*, checked_*, alerted_pp).

Cash: trips.py searches real flights with the fare service. Only when its allowance is used up, one Google Flights
calendar search per check (cheapest date in the window, priced for the whole party, flights not checked).
Award: one seats.aero cached search per direction, the right cabin with enough seats, priced at the program's
current points price plus taxes (cautious estimate per cabin).
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass, field

CABINS = {"economy": ("Y", "1"), "premium": ("W", "2"), "business": ("J", "3"), "first": ("F", "4")}
TAX_ESTIMATE = {"economy": 250.0, "premium": 350.0, "business": 600.0, "first": 800.0}  # A$ pp per direction
AWARD_EVERY_DAYS = 2
MIN_CASH_EVERY_DAYS = 3
HORIZON_DAYS = 330  # Google shows ~11 months ahead
MAX_FROM, MAX_TO = 5, 8
STOP_KEYS = ("max_stops", "max_wait_hours", "min_stopover_hours", "max_stopover_hours", "stopover_airports",
             "max_journey_hours", "avoid_airlines")


@dataclass
class Watch:
    title: str
    owner: str
    origins: list[str]
    dests: list[str]
    depart: tuple[str, str]
    trip: str = "return"
    stay: tuple[int, int] = (7, 21)
    cabin: str = "economy"
    pax: int = 1
    max_pp: float | None = None
    sources: list[str] = field(default_factory=lambda: ["cash", "award"])
    status: str = "active"
    name: str = ""  # what its owner calls it; the note's title also names the owner
    id: str = ""
    children: int = 0
    shared: list[str] = field(default_factory=list)
    home: list[str] = field(default_factory=list)
    back: tuple[str, str] | None = None
    stops: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return self.status == "active"

    @property
    def adults(self) -> int:
        return self.pax - self.children


def _codes(v, most: int = MAX_TO) -> list[str]:
    if isinstance(v, str):
        v = v.replace(",", " ").split()
    return list(dict.fromkeys(str(x).strip().upper() for x in v or [] if str(x).strip()))[:most]


def new_id(title: str) -> str:
    """For notes written before ids existed, or by hand. Kept in the note from its first search on."""
    return hashlib.sha256(title.encode()).hexdigest()[:10]


def parse(title: str, m: dict) -> Watch:
    return Watch(
        title=title, owner=str(m.get("owner") or ""), origins=_codes(m.get("from"), MAX_FROM), dests=_codes(m.get("to")),
        depart=(str(m.get("depart_from"))[:10], str(m.get("depart_to") or m.get("depart_from"))[:10]),
        trip="oneway" if str(m.get("trip")).lower() in ("oneway", "one-way", "one way") else "return",
        stay=(int(m.get("stay_min") or 7), int(m.get("stay_max") or m.get("stay_min") or 21)),
        cabin=str(m.get("cabin") or "economy").lower() if str(m.get("cabin") or "economy").lower() in CABINS
        else "economy",
        pax=max(1, int(m.get("pax") or 1)),
        max_pp=float(m["max_price_aud_pp"]) if m.get("max_price_aud_pp") else None,
        sources=[s for s in (m.get("sources") or ["cash", "award"]) if s in ("cash", "award")],
        status=str(m.get("status") or "active"), name=str(m.get("name") or title), id=str(m.get("id") or new_id(title)),
        children=max(0, min(int(m.get("children") or 0), max(1, int(m.get("pax") or 1)) - 1)),
        shared=[str(x) for x in m.get("shared_with") or []], home=_codes(m.get("home")),
        back=(str(m["back_from"])[:10], str(m["back_to"])[:10]) if m.get("back_from") and m.get("back_to") else None,
        stops={k: m[k] for k in STOP_KEYS if m.get(k) is not None}, meta=dict(m),
    )


def problems(w: Watch) -> list[str]:
    out = []
    if not w.owner:
        out.append("no owner")
    if not w.origins or not w.dests:
        out.append("from/to missing")
    if set(w.origins) & set(w.dests):
        out.append("the same airport is in both lists")
    if not all(c.isascii() and c.isalnum() for c in w.id):
        out.append("bad id")
    try:
        a, b = (dt.date.fromisoformat(x) for x in w.depart)
        if b < a:
            out.append("depart_to is before depart_from")
    except ValueError:
        out.append("dates must be YYYY-MM-DD")
    if w.trip == "return" and w.stay[1] < w.stay[0]:
        out.append("stay_max is below stay_min")
    return out


def window(w: Watch, today: dt.date) -> tuple[str, str] | None:
    """Departure window clipped to today+1 … the Google horizon."""
    lo = max(w.depart[0], (today + dt.timedelta(days=1)).isoformat())
    hi = min(w.depart[1], (today + dt.timedelta(days=HORIZON_DAYS)).isoformat())
    return (lo, hi) if lo <= hi else None


# ---------------------------------------------------------------- cash (fallback without the fare service)
def cash_params(w: Watch, win: tuple[str, str]) -> dict:
    p = {"engine": "google_flights_calendar", "departure_id": ",".join(w.origins[:3]), "arrival_id": ",".join(w.dests[:3]),
         "travel_class": CABINS[w.cabin][1], "adults": str(w.adults), "type": "2",
         **({"children": str(w.children)} if w.children else {}),
         "date_range_start": win[0], "date_range_end": win[1]}
    if w.trip == "return":
        p.update(type="1", round_trip_days=str((w.stay[0] + w.stay[1]) // 2))
    return p


def best_cash(rows: list[dict], w: Watch) -> dict | None:
    """Cheapest calendar row; Google's price is for the whole party."""
    ok = [r for r in rows if r.get("price") and r.get("outbound_date") and (w.trip == "oneway" or r.get("return_date"))]
    if not ok:
        return None
    r = min(ok, key=lambda r: r["price"])
    return {"pp": round(r["price"] / w.pax, 2), "date": r["outbound_date"], "back": r.get("return_date"),
            "total": r["price"]}


# ---------------------------------------------------------------- award
def award_rows(items: list[dict], cabin: str, pax: int) -> list[dict]:
    letter = CABINS[cabin][0]
    out = []
    for a in items:
        seats, cost = a.get(f"{letter}RemainingSeats") or 0, int(a.get(f"{letter}MileageCost") or 0)
        if not a.get(f"{letter}Available") or seats < pax or cost <= 0:
            continue
        r = a.get("Route") or {}
        out.append({"source": a.get("Source"), "date": a.get("Date"), "origin": r.get("OriginAirport"),
                    "dest": r.get("DestinationAirport"), "points_pp": cost, "seats": seats,
                    "airlines": a.get(f"{letter}Airlines") or ""})
    return out


def price_award(rows: list[dict], prices: dict[str, tuple[str, float]], cabin: str) -> list[dict]:
    """prices: seats.aero source → (program title, A$ per 1,000). Unpriced programs are dropped."""
    tax = TAX_ESTIMATE[cabin]
    out = []
    for r in rows:
        prog = prices.get(r["source"])
        if not prog or not prog[1]:
            continue
        out.append({**r, "program": prog[0], "pp": round(r["points_pp"] / 1000 * prog[1] + tax, 2)})
    return sorted(out, key=lambda r: r["pp"])


def best_award(outs: list[dict], backs: list[dict], w: Watch) -> dict | None:
    if not outs:
        return None
    if w.trip == "oneway":
        o = outs[0]
        return {"pp": o["pp"], "out": o, "back": None}
    best = None
    for o in outs[:100]:
        for b in backs[:100]:
            stay = (dt.date.fromisoformat(b["date"][:10]) - dt.date.fromisoformat(o["date"][:10])).days
            if w.stay[0] <= stay <= w.stay[1] and (best is None or o["pp"] + b["pp"] < best["pp"]):
                best = {"pp": round(o["pp"] + b["pp"], 2), "out": o, "back": b, "stay": stay}
    return best


def describe_award(b: dict) -> str:
    def leg(r):
        return f"{r['origin']}→{r['dest']} {r['date'][:10]} ({r['program']}, {r['points_pp']:,} pts)"
    return leg(b["out"]) + (f" + {leg(b['back'])}" if b.get("back") else "")


# ---------------------------------------------------------------- schedule & alerts
def _ago(iso: str | None, now: dt.datetime) -> float:
    if not iso:
        return 1e9
    return (now - dt.datetime.fromisoformat(str(iso)[:19])).total_seconds() / 86400


def cash_every_days(allowance: int, n_cash_watches: int) -> float:
    """Spread a person's monthly cash searches over their active cash watches."""
    if allowance <= 0 or n_cash_watches <= 0:
        return 1e9
    return max(MIN_CASH_EVERY_DAYS, 30 * n_cash_watches / allowance)


def due(w: Watch, now: dt.datetime, cash_every: float) -> list[str]:
    out = []
    if not w.active:
        return out
    if "award" in w.sources and _ago(w.meta.get("checked_award"), now) >= AWARD_EVERY_DAYS - 0.1:
        out.append("award")
    if "cash" in w.sources and _ago(w.meta.get("checked_cash"), now) >= cash_every - 0.1:
        out.append("cash")
    return out


def should_alert(w: Watch, best_pp: float | None) -> bool:
    """Only at or below the owner's max, and only for a new low (≥3% under the last alerted price)."""
    if best_pp is None or w.max_pp is None or best_pp > w.max_pp:
        return False
    last = w.meta.get("alerted_pp")
    return last is None or best_pp < float(last) * 0.97


def alert_text(w: Watch, kind: str, pp: float, detail: str, link: str | None = None) -> str:
    cab = {"premium": "premium economy"}.get(w.cabin, w.cabin)
    lines = [(f"**≈A${pp:,.0f} pp** {'return' if w.trip == 'return' else 'one way'} · {cab} · {w.pax} traveller"
              f"{'s' if w.pax > 1 else ''} · your max A${w.max_pp:,.0f}"),
             f"{'/'.join(w.origins)} → {'/'.join(w.dests)} · {detail}",
             "Points price uses today's buy price plus estimated taxes; check seats and taxes before buying."
             if kind == "award" else "Listed on Google Flights. The flights and stops have not been checked against your rules.",
             "fly only reads and tells you about prices; it never books or buys."]
    if link:
        lines.append(link)
    return "\n".join(lines)


def results_section(w: Watch) -> str:
    m = w.meta
    rows = ["## Latest results (fly updates this)", ""]
    if m.get("best_cash_pp"):
        rows.append(f"- **Cash** ≈A${m['best_cash_pp']:,.0f} pp · {m.get('best_cash_detail', '')} · checked "
                    f"{str(m.get('checked_cash', ''))[:16]}")
    elif m.get("checked_cash"):
        rows.append(f"- Cash: no fares found · checked {str(m['checked_cash'])[:16]}")
    if m.get("best_award_pp"):
        rows.append(f"- **Points** ≈A${m['best_award_pp']:,.0f} pp · {m.get('best_award_detail', '')} · checked "
                    f"{str(m.get('checked_award', ''))[:16]}")
    elif m.get("checked_award"):
        rows.append(f"- Points: no seats for {w.pax} found · checked {str(m['checked_award'])[:16]}")
    if m.get("problem"):
        rows.append(f"- ⚠️ {m['problem']}")
    return "\n".join(rows) + "\n"


# ---------------------------------------------------------------- runner (network; used by the agent each run)
def load(v) -> list[tuple]:
    out = []
    for p, post in v.list("watch") if (v.root / "Watches").exists() else []:
        try:
            out.append((p, post, parse(p.stem, post.metadata)))
        except (TypeError, ValueError):  # a typo in one note, edited by hand, must not stop the others
            continue
    return out


def write_results(p, post, w: Watch) -> None:
    import frontmatter
    body = post.content
    cut = body.find("## Latest results (fly updates this)")
    body = (body[:cut] if cut >= 0 else body.rstrip() + "\n\n") + results_section(w)
    post.metadata.update({k: v for k, v in w.meta.items()})
    post.content = body
    p.write_text(frontmatter.dumps(post) + "\n", encoding="utf-8")


def watch_cash_cap(plan: int, main_cap: int) -> int:
    """SerpApi searches left for watches after the main trip's share (5 kept back as a margin)."""
    return max(0, plan - main_cap - 5)


def run(agent, now: dt.datetime | None = None) -> str:
    from . import ignav, seatsaero, secrets, serpapi, trips
    from . import people as ppl
    from .agent import _set_state, _state
    from .cash import CashWatcher

    now = now or dt.datetime.now()
    if not load(agent.v):
        return "family trips: none"
    first = ""
    if getattr(agent, "family_turn", False):
        try:
            first = trips.search_next(agent, now) + " · "
        except Exception as e:  # noqa: BLE001 - points checks must still run
            first = f"family trip search failed ({type(e).__name__}) · "
    live = ignav.available(agent.s)
    items = load(agent.v)  # again: the search above has written its results
    folks = ppl.load(agent.v)
    month = now.strftime("%Y-%m")
    usage = _state("watch_usage", {})
    if usage.get("month") != month:
        usage = {"month": month, "people": {}, "total": 0}
    plan = int(_state("serpapi_plan", {}).get("searches_per_month") or 250)
    cap = watch_cash_cap(plan, CashWatcher(agent).caps(include_watches=False)["monthly_cap"])
    prices = {post.get("seatsaero_source"): (t, agent.price_aud_per_1000(post))
              for t, (_, post) in agent.programs().items() if post.get("seatsaero_source")}
    has_sa, has_serp = secrets.has("seatsaero", "api_key"), secrets.has("serpapi", "api_key")
    done, sent = [], []
    for p, post, w in items:
        bad = problems(w)
        w.meta["problem"] = "; ".join(bad) if bad else None
        if bad or not w.active:
            if bad:
                write_results(p, post, w)
            continue
        person = folks.get(w.owner)
        mine = [x for _, _, x in items if x.owner == w.owner and x.active and "cash" in x.sources]
        every = cash_every_days(person.searches_per_month if person else 0, len(mine))
        win = window(w, now.date())
        if not win:
            w.meta["problem"] = "dates are in the past or beyond what airlines sell yet (~11 months)"
            write_results(p, post, w)
            continue
        stamp = now.isoformat(timespec="seconds")
        for kind in due(w, now, every):
            try:
                if kind == "award" and has_sa:
                    outs = price_award(award_rows(seatsaero.cached_search(w.origins, w.dests, *win, cabins=w.cabin,
                                                                          max_pages=2), w.cabin, w.pax),
                                       prices, w.cabin)
                    backs = []
                    if w.trip == "return" and outs:
                        lo = (dt.date.fromisoformat(win[0]) + dt.timedelta(days=w.stay[0])).isoformat()
                        hi = (dt.date.fromisoformat(win[1]) + dt.timedelta(days=w.stay[1])).isoformat()
                        backs = price_award(award_rows(seatsaero.cached_search(w.dests, w.origins, lo, hi,
                                                                               cabins=w.cabin, max_pages=2),
                                                       w.cabin, w.pax), prices, w.cabin)
                    b = best_award(outs, backs, w)
                    w.meta.update(checked_award=stamp, best_award_pp=b and b["pp"],
                                  best_award_detail=b and describe_award(b))
                    if should_alert(w, b and b["pp"]) and not agent.dry_run:
                        sent.append(ppl.send(agent.s, folks, w.owner, f"fly · {w.title}",
                                             alert_text(w, "award", b["pp"], describe_award(b))))
                        w.meta["alerted_pp"] = b["pp"]
                elif kind == "cash" and has_serp and not live:
                    used_me = usage["people"].get(w.owner, 0)
                    if usage["total"] >= cap or (person and used_me >= person.searches_per_month):
                        continue
                    data = serpapi.search(cash_params(w, win), monthly_cap=plan - 5, run_cap=3,
                                          run_id=f"watch-{now:%Y%m%d%H}")
                    usage["people"][w.owner] = used_me + 1
                    usage["total"] += 1
                    c = best_cash(data.get("prices") or [], w)
                    detail = c and (f"{c['date']}" + (f" → {c['back']}" if c.get("back") else ""))
                    w.meta.update(checked_cash=stamp, best_cash_pp=c and c["pp"], best_cash_detail=detail)
                    if should_alert(w, c and c["pp"]) and not agent.dry_run:
                        link = ("https://www.google.com/travel/flights?q=" + "+".join(
                            [w.origins[0], "to", w.dests[0], c["date"]] + ([c["back"]] if c.get("back") else [])))
                        sent.append(ppl.send(agent.s, folks, w.owner, f"fly · {w.title}",
                                             alert_text(w, "cash", c["pp"], detail, link)))
                        w.meta["alerted_pp"] = c["pp"]
                done.append(f"{w.title}:{kind}")
            except serpapi.BudgetExceeded as e:
                w.meta["problem"] = f"cash check postponed: {e}"
            except Exception as e:  # noqa: BLE001 - one watch must not stop the others
                w.meta["problem"] = f"{kind} check failed: {type(e).__name__}"
        write_results(p, post, w)
    _set_state("watch_usage", usage)
    return (f"{first}watches: {len(done)} checks ({', '.join(done[:6])}{'…' if len(done) > 6 else ''}); "
            f"cash searches this month {usage['total']}/{cap}" + (f"; alerts: {'; '.join(sent)}" if sent else ""))
