"""The proactive agent loop.

One `run()`:
  1. build context from the Obsidian vault (goals, rules, journal, sources, programs, awards, leads)
  2. the planner LLM picks the next actions from a fixed menu
  3. actions execute: check a source, research on the web, sweep award space, record leads/sources
  4. deterministic evaluation of award space × points prices → notify per Decision Rules
  5. everything is written back to the vault (memory for the next run)

Read + notify only: there is deliberately no purchase/booking action.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import traceback
from pathlib import Path

import frontmatter

from . import (
    cabins,
    dashboard,
    fx,
    ignav,
    itinerary,
    llm,
    notify,
    people,
    promos,
    sameflight,
    seatsaero,
    secrets,
    store,
    watches,
    web,
)
from .config import ROOT, Settings, load_settings
from .evaluate import (
    Candidate,
    Journey,
    RoundTrip,
    band,
    build_journeys,
    funding_plan,
    pair_trips,
)
from .vault import Vault, slug

STATE = ROOT / "state"
MAX_ACTIONS = 6
MAX_PUSHES_PER_RUN = 3
EU_HUBS = ["AMS", "FRA", "BER", "BRU", "CDG", "MUC", "ZRH", "VIE", "LHR", "HEL", "CPH", "IST"]
AU = ["BNE", "SYD", "MEL"]


# ---------------------------------------------------------------- helpers
def comfort_order(journeys: list[Journey], tie: float = 150) -> list[Journey]:
    """Cheapest first (per direction), but among trips within A$`tie` pp of each other the shorter door-to-door
    trip goes first. Re-orders only: nothing is dropped, and a much cheaper trip always stays ahead."""
    def by_time(g: list[Journey]) -> list[Journey]:
        return sorted(g, key=lambda x: x.minutes if x.minutes is not None else 1e9)

    out: list[Journey] = []
    for dr in dict.fromkeys(j.direction for j in journeys):
        group: list[Journey] = []
        for j in sorted((j for j in journeys if j.direction == dr), key=lambda j: j.total_pp):
            if group and j.total_pp - group[0].total_pp > tie:
                out += by_time(group)
                group = []
            group.append(j)
        out += by_time(group)
    return out


def _now() -> dt.datetime:
    return dt.datetime.now()


def _parse_dt(v) -> dt.datetime | None:
    if not v:
        return None
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime.combine(v, dt.time())
    try:
        return dt.datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _save(path: Path, post: frontmatter.Post) -> None:
    post["updated"] = _now().isoformat(timespec="seconds")
    path.write_text(frontmatter.dumps(post) + "\n", encoding="utf-8")


def _state(name: str, default):
    return store.read(store.locate(STATE, name), default)


def _set_state(name: str, value) -> None:
    store.write(store.locate(STATE, name), value)


def _day(d: str) -> str:
    return dt.date.fromisoformat(str(d)[:10]).strftime("%-d %b")


def _short(j: Journey) -> str:
    progs = "/".join(dict.fromkeys(leg.program.split(" (")[0] for leg in j.legs))
    return f"{j.start}→{j.end} {_day(j.depart_date)}, {progs}"


def bonus_price(program: dict | None, bonus_pct) -> float | None:
    """Effective A$/1000 of a 'buy miles with X% bonus' sale when the post states no price:
    the program's normal price ÷ (1 + X/100). None if the normal price is unknown."""
    try:
        base, bonus = float((program or {}).get("base_price_aud_per_1000") or 0), float(bonus_pct)
    except (TypeError, ValueError):
        return None
    return round(base / (1 + bonus / 100), 2) if base > 0 and 0 < bonus <= 300 else None


def usable_price(program: dict, offer: dict) -> bool:
    """Can an Australian member pay this price? `price_currency` in a program note is what they are charged in."""
    audience = str(offer.get("audience") or "unknown").lower()
    if audience in ("targeted", "new_members") or (
        audience.startswith("residents_of:") and "australia" not in audience and not audience.endswith(":au")
    ):
        return False
    charged, quoted = program.get("price_currency"), str(offer.get("currency") or "AUD").upper()
    return not (charged and offer.get("price_per_1000")) or quoted in (charged, "AUD")


HOTELS = ("marriott", "bonvoy", "hilton", "hyatt", "accor", "ihg")


def other_program(program: str, url) -> bool:
    """A hotel-points sale page is not evidence of an airline program's price."""
    return any(h in str(url or "").lower() and h not in program.lower() for h in HOTELS)


def expired(valid_to) -> bool:
    """True when an offer's end date has passed (old articles are re-found by searches all the time)."""
    d = _parse_dt(valid_to)
    return d is not None and d.date() < dt.date.today()


def trip_lines(j: Journey, rules: dict | None = None, title: bool = True) -> tuple[list[str], list[str]]:
    """(always-visible summary, collapsible details) for one journey: real flights when known."""
    p = j.plan(rules)
    pts = " + ".join(f"{leg.program} {leg.points_pp:,}" for leg in j.legs) + " pts pp"
    head = f"**{itinerary.city(j.start)} → {itinerary.city(j.end)}**" if title else ""
    if p is None:
        return ([x for x in (head, f"{j.describe()} (flight times not checked yet)") if x], [])
    summary = [x for x in (f"{head} · {itinerary.headline(p)}" if head else itinerary.headline(p),) if x]
    if p.warnings:
        summary.append("⚠️ " + itinerary.flags(p, rules, top=3))
    details = [*itinerary.lines(p), *(["⚠️ Watch out:"] + [f"• {w}" for w in p.warnings] if p.warnings else []),
               f"Points: {pts}"]
    if j.ground_pp:
        details.append(f"+ ~A${j.ground_pp:,.0f} pp getting there/home ({j.positioning})")
    if j.own_flight:
        details.append(j.own_flight.removeprefix(" · "))
    return summary, details


class Agent:
    def __init__(self, settings: Settings | None = None, dry_run: bool = False):
        self.s = settings or load_settings()
        self.v = Vault(self.s)
        self.dry_run = dry_run
        self.log: list[str] = []
        self.pushes = 0
        self.family_turn = False
        itinerary.set_home(self.home())

    # ------------------------------------------------------------ vault views
    def home(self) -> tuple:
        """Where the travellers live: departures from here need no feeder flight."""
        note = self.v.read("strategy", "Decision Rules")
        return tuple((note.metadata if note else {}).get("home_airports") or itinerary.HOME)

    def party(self) -> dict:
        """Class and travellers of the main trip, from the Goal notes."""
        g = next(iter(sorted(self.goals(), key=lambda g: not g.get("outbound_window"))), {})
        pax, kids = int(g.get("pax") or 2), int(g.get("children") or 0)
        return {"cabin": cabins.clean(g.get("cabin")), "adults": max(1, pax - kids), "children": kids, "pax": pax}

    def trip_text(self) -> str:
        """The main trip in one sentence, for prompts and headings."""
        p, r = self.party(), self.rules()
        w = {k: g[k] for g in self.goals() for k in ("outbound_window", "return_window") if g.get(k)}
        when = ", ".join(f"{word} between {w[k][0]} and {w[k][1]}" for k, word in
                         (("outbound_window", "leaving"), ("return_window", "home")) if k in w)
        return (f"{cabins.travellers(p['adults'], p['children'])} in {cabins.name(p['cabin'])} class from "
                f"{itinerary.city(self.home()[0])} (or {itinerary.region(self.au_airports())}) to "
                f"{itinerary.region(self.europe_airports())} and back, {when}, "
                f"staying {r.get('min_stay_days', 150)}-{r.get('max_stay_days', 180)} days")

    def stops_text(self) -> str:
        s = itinerary.stop_rules(self.rules())
        n, places = int(s["max_stops"]), s["stopover_airports"] or []
        text = "direct flights only" if n == 0 else f"at most {n} stop{'s' if n > 1 else ''} per direction of up to {s['max_wait_hours']} hours"
        if n and places:
            where = "any city" if "ANY" in places else ", ".join(dict.fromkeys(itinerary.city(c) for c in places))
            text += f", or {s['min_stopover_hours']}-{s['max_stopover_hours']} hours in {where}"
        return text

    def rules(self) -> dict:
        return self.v.read("strategy", "Decision Rules").metadata

    def europe_airports(self) -> dict[str, float]:
        """European airports we can use, with extra A$ pp to get there from the base (Decision Rules)."""
        m = self.rules().get("europe_airports")
        return {k: float(v or 0) for k, v in m.items()} if isinstance(m, dict) and m else dict.fromkeys(EU_HUBS, 0.0)

    def au_airports(self) -> dict[str, float]:
        """Departure airports we can use (Decision Rules). Always A$0: the travellers find their own flight
        between home and another departure airport, so it is mentioned with the trip but never priced."""
        m = self.rules().get("au_airports")
        return dict.fromkeys(m if isinstance(m, dict) and m else AU, 0.0)

    def endpoints(self, direction: str) -> tuple[set[str], set[str], dict[str, float]]:
        eu, au = self.europe_airports(), self.au_airports()
        o, d = (set(au), set(eu)) if direction == "outbound" else (set(eu), set(au))
        return o, d, {**eu, **au}

    def goals(self) -> list[frontmatter.Post]:
        return [p for _, p in self.v.list("goal") if p.get("status") == "active"]

    def programs(self) -> dict[str, tuple[Path, frontmatter.Post]]:
        return {p.stem: (p, post) for p, post in self.v.list("program") if post.get("type") == "program"}

    def sources(self) -> dict[str, tuple[Path, frontmatter.Post]]:
        return {p.stem: (p, post) for p, post in self.v.list("source") if post.get("type") == "source"}

    def resolve_program(self, name: str | None) -> str | None:
        """Map a loosely written program name (from the LLM) to the vault's Program note title."""
        if not name:
            return None
        n = name.strip("[] ").lower()
        titles = list(self.programs())
        for t in titles:
            if t.lower() == n:
                return t
        hits = [t for t in titles if t.lower().startswith(n) or n.startswith(t.lower().split(" (")[0])]
        return hits[0] if len(hits) == 1 else None

    def price_aud_per_1000(self, post: frontmatter.Post) -> float | None:
        promo, valid_to = post.get("buy_price_aud_per_1000"), _parse_dt(post.get("buy_price_valid_to"))
        if promo and valid_to and valid_to.date() >= dt.date.today():
            return float(promo)
        base = post.get("base_price_aud_per_1000")
        return float(base) if base else None

    @staticmethod
    def sale_price(post) -> float | None:
        """Typical sale price: the median of the last two years' sales, or today's price if that is lower.

        Prices above normal or under a quarter of it are misreadings (e.g. cents taken for dollars)."""
        base, since = post.get("base_price_aud_per_1000"), str(dt.date.today() - dt.timedelta(days=730))
        seen = sorted(float(h["price_aud_per_1000"]) for h in post.get("promo_history") or []
                      if base and h.get("price_aud_per_1000") and str(h.get("valid_to") or "") >= since
                      and str(h["valid_to"])[:1] == "2" and 0.25 * base <= h["price_aud_per_1000"] < base)
        return seen[len(seen) // 2] if len(seen) >= 3 else None

    def sale_prices(self) -> dict[str, float]:
        """Program → typical sale price, only where it beats today's price."""
        out = {}
        for t, (_, post) in self.programs().items():
            sale, now = self.sale_price(post), Agent.price_aud_per_1000(self, post)
            if sale and now and sale < now:
                out[t] = sale
        return out

    def source_schedule(self):
        """Keep unsupported sources visible without scheduling impossible checks."""
        due, manual = [], {}
        attempts, failures = _state("source_attempts", {}), _state("source_failures", {})
        now = _now()
        for title, (_, post) in self.sources().items():
            url = post.get("feed") or post.get("url")
            if title != "Seats.aero award search":
                if post.get("kind") == "award_availability":
                    manual[title] = "no automated award search"
                elif post.get("login_required"):
                    manual[title] = "login required"
                elif not url:
                    manual[title] = "missing URL or feed"
                elif (bad := failures.get(title, {})).get("n", 0) >= 3 and bad["at"] > (now - dt.timedelta(days=14)).isoformat():
                    manual[title] = f"{bad['why']}, next try in up to two weeks"
                if title in manual:
                    continue
            hours = post.get("cadence_hours") or 24
            if hours == 24 and title.lower().endswith((" guide", " explainer", " fees policy", " terms")):
                hours = 168
            last = _parse_dt(post.get("last_checked"))
            if not last or now - last >= dt.timedelta(hours=hours):
                # A failed check goes to the back without changing its last success.
                attempt = _parse_dt(attempts.get(title)) or dt.datetime.min
                due.append((max(last or dt.datetime.min, attempt), title))
        return [title for _, title in sorted(due)], manual

    def overdue_sources(self) -> list[str]:
        return self.source_schedule()[0]

    def _check_or_count(self, title: str) -> str:
        """Pages that refuse automated visits or are gone get a rest after three tries, so others get their turn."""
        failures = _state("source_failures", {})
        try:
            res = self.check_source(title)
        except ValueError as exc:
            if m := re.search(r"HTTP (401|403|404|410)", str(exc)):
                why = "the page no longer exists" if m[1] in ("404", "410") else "the site refuses automated visits"
                failures[title] = {"n": failures.get(title, {}).get("n", 0) + 1, "why": why, "at": _now().isoformat()}
                _set_state("source_failures", failures)
            raise
        if failures.pop(title, None):
            _set_state("source_failures", failures)
        return res

    def check_due_pages(self):
        attempts = _state("source_attempts", {})
        pages = [t for t in self.overdue_sources() if t != "Seats.aero award search"]
        for title in pages[:6]:
            attempts[title] = _now().isoformat(timespec="seconds")
            _set_state("source_attempts", attempts)
            self._safe(lambda t=title: self._check_or_count(t), title)
        return f"Source rotation attempted {len(pages[:6])} pages"

    def context(self) -> str:
        today = dt.date.today()
        goals = "\n\n".join(f"{p.metadata}\n{p.content[:1200]}" for p in self.goals())
        rules = self.v.read("strategy", "Decision Rules")
        journal = ""
        for d in (today - dt.timedelta(days=2), today - dt.timedelta(days=1), today):
            p = self.v.root / "Journal" / f"{d}.md"
            if p.exists():
                journal += p.read_text()[-3000:]
        srcs = []
        for t, (_, post) in self.sources().items():
            srcs.append(f"- {t} | kind={post.get('kind')} | url={post.get('url') or 'MISSING'} | "
                        f"last={post.get('last_checked')} | every {post.get('cadence_hours')}h | "
                        f"yield={post.get('yield_score')}")
        progs = []
        for t, (_, post) in self.programs().items():
            if post.get("tier") in ("A", "B"):
                progs.append(f"- {t} [tier {post.get('tier')}, owned={post.get('owned')}] "
                             f"price_aud/1000={self.price_aud_per_1000(post)} "
                             f"checked={post.get('buy_price_checked')} sells={post.get('sells_points')}")
        leads = [f"- {p.stem} ({post.get('status')}, {post.get('priority')})"
                 for p, post in self.v.list("lead") if post.get("status") in ("open", "investigating")]
        awards = self.v.root / "Awards" / "Award Space Latest.md"
        award_txt = awards.read_text()[:4000] if awards.exists() else "No award sweep yet."
        return (f"TODAY: {today}\n\n# GOALS\n{goals}\n\n# DECISION RULES\n{rules.content}\n{rules.metadata}\n\n"
                f"# OVERDUE SOURCES\n{self.overdue_sources()}\n\n# ALL SOURCES\n" + "\n".join(srcs) +
                "\n\n# PROGRAMS (tier A/B) — buy prices known so far\n" + "\n".join(progs) +
                "\n\n# OPEN LEADS\n" + ("\n".join(leads) or "none") +
                f"\n\n# LATEST AWARD SPACE\n{award_txt}\n\n# RESEARCH ALREADY DONE (14 days, do not ask again)\n{self.research_done()}\n\n"
                f"# PROGRAMS AT THEIR WEEKLY RESEARCH LIMIT\n{', '.join(self.research_full()) or 'none'}\n\n"
                f"# RECENT JOURNAL\n{journal or 'empty'}\n"
                f"\n# CAPABILITIES\nseats.aero key present: {secrets.has('seatsaero', 'api_key')}")

    # ------------------------------------------------------------ planner
    PLANNER_SYSTEM = """You are the planning brain of 'fly', an agent that finds the cheapest way to make this trip:
<TRIP>. Compare full-trip costs for all travellers
equally across cash, rewards and combinations. Research airline and specialist cash sales, companion fares,
confirmed upgrades, transfer bonuses, hotel conversions, stopover awards and discounted redemptions. Record
time-sensitive cash deals with restrictions and source URLs as leads. Never assume seats or pricing. No credit cards.
Each direction must be ONE booking all the way: never pair a ticket or award to a city on the way with a separate one
onwards. Stops: <STOPS>.
Put cash fares first: at least one research action per run should look for bookable, dated returns in that class
with that stay (fare rules, maximum stay, agency fares), unless nothing new can be learned.
You are proactive: decide what to look at next to make progress, using memory (journal, sources, programs, awards).
Priorities: (1) know award space for everyone in that class; (2) know the current price to buy points in each program that
has that space (base price and any promo, in the program's currency); (3) find promos/bonuses/sales early;
(4) learn each relevant program's purchase caps (per transaction / per year, per account) and its promo history
(how often buy-points promos recur and at what price) — purchases are often spread over several promos and
the travellers' accounts, so cadence knowledge decides 'buy now' vs 'wait'; (5) discover new sources and avenues. Fill missing URLs and missing buy prices via research.
Available actions (max 6 per run, of which at most 2 research), as JSON objects:
 Source checks and award sweeps run automatically. Do not schedule them.
 {"action":"research","question":"...","purpose":"..."}     -- web search; use to find buy-points prices, promo pages,
                                                               RSS feeds, sweet spots, taxes/surcharges
 {"action":"create_lead","title":"...","idea":"...","next_step":"...","priority":"high|medium|low"}
 {"action":"note","text":"..."}                             -- write an observation to the journal
Never propose purchases or bookings. Prefer cheap, high-yield actions. Don't repeat research done in the last 2 days
unless something changed. Return {"thinking":"<2-4 sentences>","actions":[...]}."""

    def planner_system(self) -> str:
        return self.PLANNER_SYSTEM.replace("<TRIP>", self.trip_text()).replace("<STOPS>", self.stops_text())

    def plan(self) -> dict:
        return llm.chat_json(self.s, self.planner_system(), self.context(), role="planner")

    # ------------------------------------------------------------ actions
    def act(self, a: dict) -> str:
        kind = a.get("action")
        if kind == "award_sweep":
            return self.award_sweep()
        if kind == "check_source":
            return self.check_source(a.get("source", ""))
        if kind == "research":
            return self.research(a.get("question", ""), a.get("purpose", ""))
        if kind == "create_lead":
            return self.create_lead(a)
        if kind == "note":
            return f"note: {a.get('text', '')}"
        return f"unknown action {kind}"

    def create_lead(self, a: dict) -> str:
        title = a.get("title", "Untitled lead")[:90]
        if self.v.read("lead", title) or (self.v.root / "Leads" / "Archive" / f"{slug(title)}.md").exists():
            return f"lead exists: {title}"
        self.v.write("lead", title, {"status": "open", "priority": a.get("priority", "medium"),
                                     "created": _now().isoformat(timespec="seconds")},
                     f"# {title}\n\n## Idea\n{a.get('idea', '')}\n\n## Next step\n{a.get('next_step', '')}\n")
        return f"lead created: [[{slug(title)}]]"

    # ---- sources
    EXTRACT_SYSTEM = """Extract concrete, currently valid frequent-flyer points offers from the page text.
Only offers relevant to acquiring airline points/miles WITHOUT credit cards (buy points promos, bonus on purchase,
transfer bonuses from hotel/other programs, hotel points sales, award sales/discounted redemptions, status matches).
Use EXACT program titles from PROGRAM LIST when possible. Return
{"offers":[{"program":"...","kind":"buy_points|transfer_bonus|hotel_sale|award_sale|other","headline":"...",
"bonus_pct":number|null,"discount_pct":number|null,"price_per_1000":number|null,"currency":"AUD|USD|...|null",
"audience":"everyone|targeted|new_members|residents_of:<country>|unknown",
"is_base_price":true|false,"valid_to":"YYYY-MM-DD"|null,"url":"...","details":"1-3 sentences"}]}
price_per_1000 must be explicitly quoted. Never do arithmetic. Distinguish percentage off from bonus. Use this field and ONLY for
a cash purchase from the program itself (or its official points sale) that Australian residents can use. NEVER give a
price for credit-card spend, card-payment platforms (CardUp, ipaymy, PayAll, HeyMax…), bank-point conversions or
country-restricted schemes: those are not usable here.
If nothing relevant, return {"offers":[]}."""

    def check_source(self, title: str) -> str:
        srcs = self.sources()
        if title not in srcs:
            return f"no such source: {title}"
        path, post = srcs[title]
        if post.get("kind") == "award_availability":
            return self.award_sweep()
        url = post.get("feed") or post.get("url")
        if not url:
            return f"{title}: no url yet (research needed)"
        if url.lower().split("?")[0].endswith(".pdf"):
            post["last_checked"] = _now().isoformat(timespec="seconds")
            post["cadence_hours"] = 24 * 30  # reference documents rarely change
            _save(path, post)
            return f"{title}: PDF reference document, not a promo page (rechecked monthly)"
        text = web.feed_text(url) if post.get("feed") else web.page_text(url)
        if not text.strip():
            raise ValueError("Source returned no readable content")
        prog_list = ", ".join(self.programs())
        data = llm.chat_json(self.s, self.EXTRACT_SYSTEM,
                             f"PROGRAM LIST: {prog_list}\nSOURCE: {title} ({url})\n\nPAGE TEXT:\n{text}")
        offers = data.get("offers", [])
        notes = []
        for o in offers:
            try:
                notes.append(self._record_offer(o, url))
            except (TypeError, ValueError) as exc:  # one odd offer must not lose the rest of the page
                notes.append(f"skipped an unclear offer ({exc})")
        post["last_checked"] = _now().isoformat(timespec="seconds")
        y = float(post.get("yield_score") or 0.5)
        post["yield_score"] = round(0.8 * y + 0.2 * (1.0 if offers else 0.0), 3)
        _save(path, post)
        return f"checked {title}: {len(offers)} offers " + ", ".join(n for n in notes if n)

    def _record_offer(self, o: dict, source_url: str) -> str:
        o["program"] = self.resolve_program(o.get("program")) or o.get("program")
        title = f"{o.get('program', '?')} — {o.get('headline', 'offer')}"[:100]
        aud = None
        derived = False
        if o.get("kind")=="buy_points" and o.get("price_per_1000"):
            aud = fx.to_aud(float(o["price_per_1000"]), o.get("currency"))
        elif o.get("kind") == "buy_points" and o.get("discount_pct"):
            from .funding import effective

            base = self.programs().get(o["program"], (None, {}))[1].get("base_price_aud_per_1000")
            if base:
                aud=effective(float(base),float(o.get("bonus_pct") or 0),float(o["discount_pct"]))
        elif o.get("kind") == "buy_points" and o.get("bonus_pct"):
            aud = bonus_price(self.programs().get(o["program"], (None, {}))[1], o["bonus_pct"])
            derived = aud is not None
        meta = {"program": f"[[{o.get('program')}]]", "kind": o.get("kind"), "bonus_pct": o.get("bonus_pct"),
                "price_aud_per_1000": round(aud, 2) if aud else None, "valid_to": o.get("valid_to"),
                "source": o.get("url") or source_url, "seen": _now().isoformat(timespec="seconds"),
                "notified": False}
        if derived:
            meta["price_note"] = f"derived from the bonus: normal price ÷ (1 + {o['bonus_pct']}%)"
        if expired(o.get("valid_to")):
            meta["expired"] = True  # an old article: kept as history, never treated as a live sale
        existing = self.v.read("offer", title)
        if existing:
            meta["first_seen"] = existing.get("first_seen") or existing.get("seen")
            meta["notified"] = existing.get("notified", False)
        else:
            meta["first_seen"] = meta["seen"]
        self.v.write("offer", title, meta, f"# {title}\n\n{o.get('details', '')}\n\nSource: {meta['source']}\n")
        if aud and usable_price(self.programs().get(o["program"], (None, {}))[1], o):
            self._update_program_price(o.get("program"), aud, o.get("is_base_price", False),
                                       o.get("valid_to"), meta["source"])
        return f"[[{slug(title)}]]"

    def _update_program_price(self, program: str | None, aud_per_1000: float, is_base: bool,
                              valid_to: str | None, source: str) -> None:
        progs = self.programs()
        program = self.resolve_program(program) or program
        if program not in progs:
            return
        if other_program(program, source):
            return
        path, post = progs[program]
        stamp = _now().isoformat(timespec="seconds")
        base = float(post.get("base_price_aud_per_1000") or 0)
        if not 0 < aud_per_1000 < 500 or (
            base and not 0.3 * base <= aud_per_1000 <= 1.5 * base
        ):  # best real sale ever seen ≈ 33% of normal (+200% bonus)
            self.v.journal(f"⚠️ ignored implausible price for [[{program}]]: A${aud_per_1000:.2f}/1000 outside expected range for "
                           f"normal A${base:.2f} (probably a credit-card or country-only trick) — {source}")
            return
        if valid_to:  # anything with an end date is a promo, whatever the LLM labelled it
            is_base = False
        ended = expired(valid_to)
        if is_base:
            post["base_price_aud_per_1000"] = round(aud_per_1000, 2)
        else:
            hist = list(post.get("promo_history") or [])
            if not any(h.get("valid_to") == valid_to and abs((h.get("price_aud_per_1000") or 0) - aud_per_1000) < 0.5
                       for h in hist):
                hist.append({"seen": stamp[:10], "valid_to": valid_to,
                             "price_aud_per_1000": round(aud_per_1000, 2), "source": source})
                post["promo_history"] = hist
                _save(path, post)
            if not _parse_dt(valid_to) or ended:
                return  # an ended sale only goes into promo_history
            # Pages disagree. Use the middle of the last two weeks' quotes for running sales, not the lowest ever read.
            since = str(dt.date.today() - dt.timedelta(days=14))
            quotes = {q["source"]: q for q in post.get("price_quotes") or []
                      if q["seen"] >= since and not expired(q["valid_to"])}
            quotes[source] = {"source": source, "seen": stamp[:10], "valid_to": valid_to, "aud": round(aud_per_1000, 2)}
            post["price_quotes"] = list(quotes.values())
            pick = sorted(quotes.values(), key=lambda q: q["aud"])[len(quotes) // 2]
            aud_per_1000, valid_to, source = pick["aud"], pick["valid_to"], pick["source"]
            post["buy_price_aud_per_1000"] = aud_per_1000
            post["buy_price_valid_to"] = valid_to
            post["last_promo_seen"] = stamp[:10]
        post["buy_price_checked"] = stamp
        post["buy_price_source"] = source
        post["sells_points"] = True
        _save(path, post)
        self.v.journal(f"💲 [[{program}]] price → A${aud_per_1000:.2f}/1000 "
                       f"({'base' if is_base else 'promo'}, to {valid_to}) — {source}")

    # ---- research
    RESEARCH_PER_DAY, RESEARCH_PER_PROGRAM_WEEK = 8, 3

    def programs_in(self, text: str) -> list[str]:
        low = text.lower()
        return [p for p in self.programs() if p.split(" (")[0].lower() in low]

    def _research_since(self, days: int) -> list[dict]:
        start = (_now() - dt.timedelta(days=days)).isoformat()
        return [x for x in _state("research_log", []) if x["at"] > start]

    def research_done(self) -> str:
        rows = self._research_since(14)[-60:]
        return "\n".join(f"- {x['at'][:10]} {x['q'][:160]} → {x['answer'][:120]}" for x in rows) or "none"

    def research_full(self) -> list[str]:
        used = [p for x in self._research_since(7) for p in x["programs"]]
        return sorted({p for p in used if used.count(p) >= self.RESEARCH_PER_PROGRAM_WEEK})

    def research_refused(self, question: str) -> str | None:
        """Hard limits, because asking the planner not to repeat itself did not work."""
        if len([x for x in self._research_since(1) if x["at"][:10] == str(_now().date())]) >= self.RESEARCH_PER_DAY:
            return "daily limit"
        full = set(self.programs_in(question)) & set(self.research_full())
        if full:
            return f"enough on {', '.join(sorted(full))} this week"
        words = set(re.findall(r"[a-z]{4,}", question.lower()))
        for x in self._research_since(14):
            old = set(re.findall(r"[a-z]{4,}", x["q"].lower()))
            if words and len(words & old) / len(words | old) >= 0.6:
                return f"already asked on {x['at'][:10]}"
        return None

    RESEARCH_SCHEMA = """{"summary":"...",
 "program_prices":[{"program":"<exact title from list>","sells_points":true|false,"price_per_1000":number|null,
   "currency":"USD|AUD|... as charged to an Australian member","audience":"everyone|targeted|new_members|residents_of:<country>|unknown",
   "is_base_price":true|false,"valid_to":"YYYY-MM-DD"|null,"source_url":"..."}],
 "purchase_caps":[{"program":"<exact title>","per_transaction":number|null,"per_year":number|null,
   "note":"per account, posting time, family pooling rules","source_url":"..."}],
 "past_promos":[{"program":"<exact title>","start":"YYYY-MM-DD","end":"YYYY-MM-DD","bonus_pct":number|null,
   "price_per_1000":number|null,"currency":"USD|...","source_url":"..."}],
 "sources (max 4, only pages worth re-checking regularly, not terms/FAQ pages)":[{"title":"<short name>","url":"https://...","feed":"https://... rss or null","kind":"program_promo|blog|
   award_availability|acquisition","cadence_hours":24,"why":"..."}],
 "leads (max 2; ONLY concrete actionable next steps, never rules/cautions — those belong in summary)":
   [{"title":"...","idea":"...","next_step":"...","priority":"high|medium|low"}]}"""

    def research(self, question: str, purpose: str) -> str:
        if not question:
            return "research: empty question"
        refused = self.research_refused(question)
        if refused:
            return f"research skipped ({refused}): {question[:80]}"
        q = (
            f"Context: Australians want this trip: {self.trip_text()}, "
            f"at the lowest complete price with cash, points or both, no credit cards. Today is {dt.date.today()}.\n"
            f"Known program titles: {', '.join(self.programs())}\nQuestion: {question}\nPurpose: {purpose}"
        )
        data = llm.research(self.s, q, self.RESEARCH_SCHEMA)
        done = [*_state("research_log", []), {"at": _now().isoformat(timespec="seconds"), "q": question,
                                               "programs": self.programs_in(question),
                                               "answer": str(data.get("summary", ""))[:200]}]
        _set_state("research_log", done[-300:])
        out = [f"research: {question[:80]} → {str(data.get('summary', ''))[:300]}"]
        for pp in data.get("program_prices") or []:
            prog = pp.get("program")
            if prog in self.programs() and pp.get("sells_points") is False:
                path, post = self.programs()[prog]
                post["sells_points"] = False
                _save(path, post)
            if pp.get("price_per_1000"):
                if pp.get("valid_to") or not pp.get("is_base_price"):
                    # time-limited promo → keep an Offer note so it shows in digests and history
                    out.append(self._record_offer({
                        "program": prog, "kind": "buy_points", "headline": f"buy promo until {pp.get('valid_to')}",
                        "price_per_1000": pp["price_per_1000"], "currency": pp.get("currency"),
                        "is_base_price": False, "valid_to": pp.get("valid_to"), "url": pp.get("source_url"),
                        "audience": pp.get("audience"),
                        "details": "Found by web research."}, pp.get("source_url", "")))
                else:
                    aud = fx.to_aud(float(pp["price_per_1000"]), pp.get("currency"))
                    if aud and usable_price(self.programs().get(prog, (None, {}))[1], pp):
                        self._update_program_price(prog, aud, True, None, pp.get("source_url", ""))
        for cap in data.get("purchase_caps") or []:
            if cap.get("program") in self.programs():
                path, post = self.programs()[cap["program"]]
                post["buy_cap_per_transaction"] = cap.get("per_transaction") or post.get("buy_cap_per_transaction")
                post["buy_cap_per_year"] = cap.get("per_year") or post.get("buy_cap_per_year")
                post["buy_cap_note"] = f"{cap.get('note', '')} ({cap.get('source_url', '')})"
                _save(path, post)
                out.append(f"caps {cap['program']}: {cap.get('per_transaction')}/tx, {cap.get('per_year')}/yr")
        for promo in data.get("past_promos") or []:
            if promo.get("program") in self.programs() and not other_program(promo["program"], promo.get("source_url")):
                path, post = self.programs()[promo["program"]]
                hist = list(post.get("promo_history") or [])
                if not any(h.get("valid_to") == promo.get("end") for h in hist):
                    aud = (fx.to_aud(float(promo["price_per_1000"]), promo.get("currency"))
                           if promo.get("price_per_1000") else None)
                    hist.append({"seen": promo.get("start"), "valid_to": promo.get("end"),
                                 "bonus_pct": promo.get("bonus_pct"),
                                 "price_aud_per_1000": round(aud, 2) if aud else None,
                                 "source": promo.get("source_url")})
                    post["promo_history"] = sorted(hist, key=lambda h: str(h.get("seen")))
                    _save(path, post)
        existing = self.sources()
        new_sources = 0
        for src in data.get("sources") or []:
            title = slug(src.get("title", ""))[:80]
            if not title or not src.get("url"):
                continue
            if title in existing:
                path, post = existing[title]
                if not post.get("url"):
                    post["url"] = src["url"]
                if src.get("feed") and not post.get("feed"):
                    post["feed"] = src["feed"]
                _save(path, post)
            else:
                if new_sources >= 4:  # keep the registry lean; yield_score decides what survives
                    continue
                new_sources += 1
                self.v.write("source", title, {"kind": src.get("kind", "blog"), "url": src["url"],
                                               "feed": src.get("feed"),
                                               "cadence_hours": src.get("cadence_hours", 24),
                                               "last_checked": None, "yield_score": 0.5,
                                               "login_required": False},
                             f"# {title}\n{src.get('why', '')}\n")
            out.append(f"source [[{title}]]")
        for lead in (data.get("leads") or [])[:2]:  # leads are actionable next steps, not rules
            out.append(self.create_lead(lead))
        return "; ".join(out)

    # ---- award space
    def award_sweep(self) -> str:
        if not secrets.has("seatsaero", "api_key"):
            return "award_sweep skipped: no seats.aero key"
        rows: list[dict] = []
        unknown = []
        party = self.party()
        for g in self.goals():
            if g.get("outbound_window"):
                a, b = [str(x) for x in g["outbound_window"]]
                orig_set, dest_set, _ = self.endpoints("outbound")
            elif g.get("return_window"):
                a, b = [str(x) for x in g["return_window"]]
                orig_set, dest_set, _ = self.endpoints("return")
            else:
                continue
            # Month by month, so a page limit in one month can't hide seats in the next.
            lo = dt.date.fromisoformat(a)
            while str(lo) <= b:
                nxt = (lo.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
                hi = min(b, str(nxt - dt.timedelta(days=1)))
                items = seatsaero.cached_search(sorted(orig_set), sorted(dest_set), str(lo), hi, cabins=party["cabin"], max_pages=10)
                if getattr(items, "truncated", False):
                    self.v.journal(f"⚠️ award search {lo} to {hi} hit the page limit: some seats are missing")
                found = seatsaero.business_with_seats(items, pax=party["pax"], unknown=unknown, letter=cabins.SEATS[party["cabin"]])
                direction = "out" if g.get("outbound_window") else "back"
                seatsaero.save_snapshot(f"{direction}-{str(lo)[:7]}", found)
                rows += found
                lo = nxt
        _set_state("unknown_seats",unknown)
        _set_state("awards_latest", rows)
        cands, unpriced = self._candidates(rows)
        journeys = self.scored_journeys(cands)
        pairs = self.round_trips(journeys)
        sales = self.sale_prices()
        _set_state("round_trip_best", [{"total": p.total_pp, "stay": p.stay_days, "stretch": p.bargain_stretch,
                                        "sale": round(p.out.at_prices(sales) + p.back.at_prices(sales), 2),
                                        "doubts": [f"{n}: {x}" for n, j in (("Out", p.out), ("Home", p.back)) for x in j.doubts],
                                        "out": p.out.describe(), "back": p.back.describe()} for p in pairs[:3]])
        self._write_award_note(rows, journeys, unpriced, pairs)
        self._mark_source_checked("Seats.aero award search")
        self._safe(self.compare, "compare")
        best = {dr: next((j for j in journeys if j.direction == dr), None) for dr in ("outbound", "return")}
        summary = ", ".join(f"best {dr} ≈ A${j.total_pp:,.0f} pp" for dr, j in best.items() if j)
        return f"award_sweep: {len(rows)} legs, {len(journeys)} complete journeys; {summary}"

    def _candidates(self, rows: list[dict]):
        by_source = {post.get("seatsaero_source"): (t, post) for t, (_, post) in self.programs().items()
                     if post.get("seatsaero_source")}
        cands, unpriced = [], {}
        prices={key:self.price_aud_per_1000(post) for key,(_,post) in by_source.items()}
        au = set(self.au_airports())
        guesses = self.tax_guesses(rows, by_source, au)
        for r in rows:
            prog = by_source.get(r["source"])
            price = prices.get(r["source"])
            if price is None and prog:
                accounts = self.s.raw.get("funding", {}).get(prog[0], [])
                prices_for_accounts = [
                    a["value_per_1000"] / a.get("ratio", 1)
                    for a in accounts
                    if a.get("eligible") and a.get("value_per_1000") is not None and a.get("ratio", 1) > 0
                ]
                prices_for_accounts.extend(
                    t["per_1000"]
                    for a in accounts
                    if a.get("eligible")
                    for t in a.get("tiers", [])
                    if t.get("per_1000") and not expired(t.get("until"))
                )
                price=min(prices_for_accounts,default=None)
            if price is None:
                key = prog[0] if prog else r["source"]
                if key not in unpriced or r["points_pp"] < unpriced[key]["points_pp"]:
                    unpriced[key] = r
                continue
            tax = prog[1].get("taxes_aud_pp_estimate")
            home = r["origin"] in au
            cands.append(Candidate(prog[0], f"{r['origin']}-{r['dest']}", r["date"], r["points_pp"], price,
                                   float(tax) if tax is not None else None, r["seats"], r["airlines"] or "",
                                   r["id"], updated=r.get("updated") or "",
                                   tax_guess=guesses.get((prog[0], home, r["airlines"]), guesses.get((prog[0], home)))))
        cands.sort(key=lambda c: c.total_pp)
        return cands, unpriced

    @staticmethod
    def tax_guesses(rows, by_source, au) -> dict:
        """Typical taxes (median of the real ones already looked up) per program and direction, and per airline."""
        cache, seen = _state("trip_detail_cache", {}), {}
        for r in rows:
            prog = by_source.get(r["source"])
            real = [o["aud"] for o in cache.get(r["id"], {}).get("options", []) if o.get("aud") is not None]
            if prog and real:
                for k in ((prog[0], r["origin"] in au), (prog[0], r["origin"] in au, r["airlines"])):
                    seen.setdefault(k, []).append(min(real))
        return {k: sorted(v)[len(v) // 2] for k, v in seen.items() if len(v) >= 3}

    def _apply_real_taxes(self, journeys, top_n=12):
        """Screen with the cheapest complete priced option. The comparator retains every option."""
        from .cash import recent
        cache, party = _state("trip_detail_cache", {}), self.party()
        now = _now()
        for i,j in enumerate(journeys):
            for leg in j.legs:
                det = cache.get(leg.award_id, {})
                # Taxes and flights belong to one sighting of the seats: valid until seats.aero updates it.
                active = det.get("updated") == leg.updated and (det.get("options") or recent(det.get("at"), 24, now))
                if not active:
                    # Flights from an earlier look that broke the rules count until a new look shows better ones.
                    before = [itinerary.stop_problem(o["flights"], self.stop_rules()) for o in det.get("options", [])]
                    leg.blocked = f"{before[0]} (earlier look)" if before and all(before) else ""
                    if i >= top_n or getattr(self, "detail_calls", 0) >= 80:
                        continue
                    source_time = _parse_dt(leg.updated)
                    if (
                        source_time
                        and (_now().astimezone() - source_time.astimezone()).total_seconds()
                        > self.s.raw["trip"].get("award_fresh_hours", 72) * 3600
                    ):
                        continue
                    self.detail_calls=getattr(self,"detail_calls",0)+1
                    try:
                        data = seatsaero.trips(leg.award_id)
                    except Exception:  # noqa: BLE001, S112 - do not reuse a stale detail
                        continue
                    leg.blocked = ""
                    det = {"at": now.isoformat(timespec="seconds"), "updated": leg.updated, "options": []}
                    for trip in data.get("data", []):
                        if (
                            trip.get("Cabin") != party["cabin"]
                            or (trip.get("RemainingSeats") or 0) < party["pax"]
                            or not trip.get("MileageCost")
                            or trip.get("MixedCabinPct")
                            or not trip.get("AvailabilitySegments")
                        ):
                            continue
                        opt = itinerary.from_seatsaero_trip(trip)
                        opt["aud"] = None
                        if opt["currency"] and opt["taxes"] is not None:
                            aud=fx.to_aud(opt["taxes"]/100,opt["currency"])
                            if aud is not None:
                                opt["aud"] = round(aud, 2)
                        det["options"].append(opt)
                    cache[leg.award_id] = det
                fits = [o for o in det.get("options", []) if not itinerary.stop_problem(o["flights"], self.stop_rules())]
                if not fits:
                    why = [itinerary.stop_problem(o["flights"], self.stop_rules()) for o in det.get("options", [])]
                    leg.blocked = why[0] if why else f"no flights fully in {cabins.name(party['cabin'])} with {cabins.party(party['pax'])} seats"
                else:
                    best = min(
                        fits,
                        key=lambda o: (
                            o["aud"] is None,
                            o["points"] * leg.price_aud_per_1000 / 1000 + (o["aud"] or 0),
                        ),
                    )
                    leg.points_pp = int(best["points"])
                    leg.taxes_aud_pp = best["aud"]
                    leg.options = [
                        o for o in fits if (o["points"], o["aud"]) == (best["points"], best["aud"])
                    ]
        _set_state("trip_detail_cache", cache)
        return sorted(journeys, key=lambda j: j.total_pp)

    def stop_rules(self) -> dict:
        if not hasattr(self, "_stops"):
            self._stops = self.rules()
        return self._stops

    def compare(self):
        from .board import publish

        return publish(self)

    def round_trips(self, journeys: list[Journey], limit: int = 15) -> list[RoundTrip]:
        """Outbound + return pairs that respect the stay rule in Decision Rules (bargains may stretch it)."""
        r = self.rules()
        outs = [j for j in journeys if j.direction == "outbound"][:200]
        backs = [j for j in journeys if j.direction == "return"][:200]
        return pair_trips(outs, backs, int(r.get("min_stay_days", 150)), int(r.get("max_stay_days", 180)),
                          int(r.get("max_stay_days", 180)), float(r.get("high_max_aud_pp", 2500)), limit)

    @staticmethod
    def round_trip_gap(best: dict, rt, lo: int, hi: int, bargain: int = 190, bargain_max: float = 2500) -> str:
        """Explain why the best round trip costs more than the cheapest outbound + cheapest return."""
        o, b = best.get("outbound"), best.get("return")
        if not o or not b or (o.key == rt.out.key and b.key == rt.back.key):
            return ""
        total = o.total_pp + b.total_pp
        if rt.total_pp <= total + 1:
            return ""
        stay = (dt.date.fromisoformat(b.depart_date) - dt.date.fromisoformat(o.arrive_date)).days
        if stay < 0:
            reason = "The return leaves before the outbound arrives."
        else:
            reason = f"Those dates mean {stay} days there ({_day(o.arrive_date)} → {_day(b.depart_date)})"
            if hi < stay <= bargain:
                reason += (f": over {hi}. Up to {bargain} is only allowed when the return is a bargain "
                           f"(≤A${bargain_max:,.0f}), and this one is A${b.total_pp:,.0f}.")
            else:
                reason += f", outside the {lo}–{hi}-day stay."
        return (f"Why not A${total:,.0f} (cheapest out + cheapest return)? {reason} "
                f"The cheapest pair that fits costs A${rt.total_pp - total:,.0f} pp more.")

    def overview_table(self, journeys: list[Journey] | None = None) -> str:
        """Best known option per direction: points (award) vs cash, same scale (A$ pp per direction, all-in)."""
        if journeys is None:
            journeys = self.scored_journeys()
        from .cash import recent

        cash = {k: v for k, v in _state("cash_best", {}).items() if recent(v.get("at"), 48)}
        rows = ["| direction | best with points | one-way calendar estimate · unverified |", "|---|---|---|"]
        for dr, kinds in (("outbound", ("out",)), ("return", ("back",))):
            j = next((x for x in journeys if x.direction == dr), None)
            pts = f"A${j.total_pp:,.0f} · {j.describe()}" if j else "—"
            cands = [(k, v) for k, v in cash.items() if k.split(":")[0] in kinds]
            if cands:
                k, v = min(cands, key=lambda kv: kv[1]["per_direction"])
                c = (f"A${v['per_direction']:,.0f} · {k.split(':')[1]} {v['date']}"
                     + (" (return ticket, halved)" if k.startswith("rt:") else ""))
            else:
                c = "—"
            rows.append(f"| {dr} | {pts} | {c} |")
        return "\n".join(rows)

    def funding_info(self) -> dict[str, dict]:
        return {t: {"cap_year": post.get("buy_cap_per_year"), "balance": post.get("household_balance")}
                for t, (_, post) in self.programs().items()}

    def _write_award_note(self, rows, journeys: list[Journey], unpriced, pairs: list[RoundTrip] | None = None) -> None:
        rules, party = self.rules(), self.party()
        parts = [
            (
                f"# Award Space Latest\n\nSwept {_now():%Y-%m-%d %H:%M} — {len(rows)} {cabins.name(party['cabin'])} legs with ≥{party['pax']} seats.\n"
                "Indicative estimates only. See [[Trip comparison]] for current matches. Each trip is one booking per direction. "
                f"Stops: {self.stops_text()}. " "Total = Σ(points × buy price + taxes) per person. Unknown taxes use the program's typical tax, or A$600. Plus getting on from the "
                "arrival airport (see `europe_airports` "
                "in [[Decision Rules]]). Your own flights to the departure city are not included.\n"
            )
        ]
        parts.append("\n## Points vs cash — best per direction (A$ pp, all-in)\n" + self.overview_table(journeys)
                     + "\n\nCash details: [[Cash Fares Latest]].")
        r = self.rules()
        parts.append(f"\n## Wider-window estimates · {r.get('min_stay_days',150)}–{r.get('max_stay_days',180)} days\n")
        parts.append("| total A$ pp | in a typical points sale | days there | outbound | return | not known yet |\n|---|---|---|---|---|---|")
        sales = self.sale_prices()
        for p in pairs or []:
            flag = " ⚠️ stretch (bargain)" if p.bargain_stretch else ""
            doubts = "; ".join(dict.fromkeys(p.out.doubts + p.back.doubts)) or "—"
            sale = p.out.at_prices(sales) + p.back.at_prices(sales)
            parts.append(f"| {p.total_pp:,.0f} | {sale:,.0f} | {p.stay_days}{flag} | A${p.out.total_pp:,.0f}: {p.out.describe()} | "
                         f"A${p.back.total_pp:,.0f}: {p.back.describe()} | {doubts} |")
        if not pairs:
            parts.append("| — | | | none yet | | |")
        for direction in ("outbound", "return"):
            js = [j for j in journeys if j.direction == direction][:25]
            parts.append(f"\n## {direction.title()} — cheapest complete journeys\n")
            parts.append("| total A$ pp | band | legs | seats | funding (one account each) |\n|---|---|---|---|---|")
            info = self.funding_info()
            for j in js:
                legs = "<br>".join(f"{leg.route} {leg.date} · [[{leg.program}]] · {leg.points_pp:,} pts × "
                                   f"{leg.price_aud_per_1000:.2f} + tax {leg.taxes_aud_pp if leg.taxes_aud_pp is not None else f'~{leg.tax_guess or 600:.0f}'}"
                                   f" · {leg.airlines}" for leg in j.legs)
                if j.ground_pp:
                    legs += f"<br>+ A${j.ground_pp:,.0f} pp positioning ({j.positioning})"
                legs += j.own_flight
                seats = min(leg.seats for leg in j.legs)
                fund = "<br>".join(f.line() for f in funding_plan(j, info, party["pax"], party["pax"]))
                parts.append(f"| {j.total_pp:,.0f} | {band(j.total_pp, rules) or '—'} | {legs} | {seats} | {fund} |")
        for direction in ("outbound", "return"):
            parts.append(f"\n## {direction.title()} — actual flights of the top 5 (local times)\n")
            for n, j in enumerate([j for j in journeys if j.direction == direction][:5], 1):
                p = j.plan(rules)
                parts.append(f"### {n}. ≈ A${j.total_pp:,.0f} pp · {itinerary.city(j.start)} → {itinerary.city(j.end)}")
                if p is None:
                    parts.append("Flight times not checked yet.\n")
                    continue
                parts.append(itinerary.headline(p) + (f"\n⚠️ {' · '.join(p.warnings)}" if p.warnings else "")
                             + "\n\n" + itinerary.table(p) + "\n")
        parts.append("\n## Space found but buy price unknown (research these!)\n| program | cheapest points pp | route | date |\n|---|---|---|---|")
        for k, r in sorted(unpriced.items(), key=lambda kv: kv[1]["points_pp"]):
            parts.append(f"| {k} | {r['points_pp']:,} | {r['origin']}-{r['dest']} | {r['date']} |")
        p = self.v.root / "Awards" / "Award Space Latest.md"
        p.parent.mkdir(exist_ok=True)
        p.write_text(f"---\ntype: awards\nupdated: {_now().isoformat(timespec='seconds')}\n---\n" + "\n".join(parts) + "\n")

    def _mark_source_checked(self, title: str) -> None:
        src = self.sources().get(title)
        if src:
            src[1]["last_checked"] = _now().isoformat(timespec="seconds")
            _save(*src)

    # ------------------------------------------------------------ notifications
    def same_flight_ref(self, j=None, rt=None):
        return sameflight.exact(
            _state("cash_verified", {}).values(), [j] if j else [rt.out, rt.back], self.s.raw["trip"]["fresh_hours"],
            self.party()["cabin"], self.party()["pax"]
        )

    def _push(self, title: str, msg: str, priority: str) -> None:
        if self.dry_run:
            return
        self.v.journal(f"📣 push ({priority}): {title} — {notify.plain(msg)}")
        try:
            failed = notify.send(self.s, title, msg, priority=priority, tags=["airplane"])
        except RuntimeError:
            # All channels failed. Do not consume the dedupe key unless a retry succeeds.
            failed = notify.send(self.s, title, msg, priority=priority, tags=["airplane"])
        if failed:
            providers = [e.split(":", 1)[0] for e in failed]
            retry = Settings({**self.s.raw, "notify": {**self.s.notify, "providers": providers}}, self.s.root)
            try:
                failed = notify.send(retry, title, msg, priority=priority, tags=["airplane"])
            except RuntimeError:
                self.v.journal(f"Delivery failed twice on {', '.join(providers)}. Other channels delivered.")
        self.pushes += 1

    def scored_journeys(self, cands: list[Candidate] | None = None, per_route_limit: int = 3) -> list[Journey]:
        """All complete journeys, both directions, with the top ones verified against seats.aero trip detail."""
        if cands is None:
            cands, _ = self._candidates(_state("awards_latest", []))
        journeys = []
        for g in self.goals():
            direction = "outbound" if g.get("outbound_window") else "return"
            o, d, ground = self.endpoints(direction)
            built = build_journeys(
                cands,
                o,
                d,
                direction,
                per_route_limit=per_route_limit,
                ground=ground,
            )
            journeys += built
        cfg = self.s.raw["trip"]
        # Include fresh direct and gateway awards even if their other half is only available for cash.
        if cands and not getattr(self, "seeded", False):
            self.seeded = True
            au, eu = self.au_airports(), self.europe_airports()
            fresh = []
            now_utc = dt.datetime.now(dt.UTC)
            for c in cands:
                stamp = _parse_dt(c.updated)
                if (
                    not stamp
                    or stamp.tzinfo is None
                    or not 0 <= (now_utc - stamp).total_seconds() <= cfg.get("award_fresh_hours", 72) * 3600
                ):
                    continue
                start, end = c.route.split("-")
                if c.date.startswith(cfg["out_month"]) and start in au and end in eu:
                    dr = "outbound"
                elif c.date.startswith(cfg["back_month"]) and start in eu and end in au:
                    dr = "return"
                else:
                    continue
                position = sum(au.get(k, eu.get(k, 0)) for k in (start, end))
                fresh.append(Journey(dr, [c], position))
            for dr in ("outbound", "return"):
                ordered = sorted((j for j in fresh if j.direction == dr), key=lambda j: j.total_pp)
                groups = {}
                for j in ordered:
                    groups.setdefault(j.legs[0].route, []).append(j)
                ranked = sorted(
                    ((i, j.total_pp, j) for group in groups.values() for i, j in enumerate(group)),
                    key=lambda x: x[:2],
                )
                self._apply_real_taxes([x[-1] for x in ranked[:12]], 12)

        def priority(j):
            month = cfg["out_month" if j.direction == "outbound" else "back_month"]
            return (not j.depart_date.startswith(month), j.total_pp)

        journeys.sort(key=priority)
        # verify the leading journeys per direction; repeat because corrected points can let an unchecked trip rise
        for _ in range(2):
            journeys = [j for dr in ("outbound", "return")
                        for j in self._apply_real_taxes(sorted([j for j in journeys if j.direction == dr],key=priority), 20)]
        # award dates can look connectable but aren't (the onward flight leaves before you land): impossible, drop
        journeys = [j for j in journeys if j.workable]
        journeys.sort(key=lambda j: j.total_pp)
        return sorted(comfort_order(journeys, itinerary.comfort_rules(self.rules())["tie_aud_pp"]),key=lambda j:priority(j)[0])

    def best_journeys(self, top: int = 5) -> dict[str, list[Journey]]:
        """Cheapest complete journeys per direction from the latest award sweep, at current point prices."""
        js = self.scored_journeys(per_route_limit=10)
        return {dr: [j for j in js if j.direction == dr] for dr in ("outbound", "return")}

    def assess_offers(self, offers: list[tuple[Path, frontmatter.Post]]) -> list[dict]:
        """Deterministic verdict per program: does this offer get us a business seat under the green target?"""
        rules = self.rules()
        progs = self.programs()
        journeys = self.best_journeys()
        by_prog: dict[str, list[str]] = {}
        for p, post in offers:
            raw = str(post.get("program") or "").strip("[]") or p.stem.split(" — ")[0]
            name = self.resolve_program(raw) or raw
            by_prog.setdefault(name, []).append(p.stem)
        out = []
        for name, titles in by_prog.items():
            post = progs.get(name, (None, None))[1]
            row = {"program": name, "offers": titles, "price": None, "valid_to": None,
                   "verdict": "skip", "why": "", "best": None}
            if post is None or not post.get("seatsaero_source"):
                row["why"] = ("no linked award pricing yet, check any available transfer route"
                              if post is None else "no award-space data for this program yet")
                out.append(row)
                continue
            row["price"] = self.price_aud_per_1000(post)
            row["valid_to"] = post.get("buy_price_valid_to")
            best = []
            for js in journeys.values():
                mine = [j for j in js if any(leg.program == name for leg in j.legs)][:5]
                if mine:  # check real points, taxes and flights of this program's few best (seats.aero, cached)
                    mine = [j for j in self._apply_real_taxes(mine, len(mine))
                            if j.workable]
                if mine:
                    best.append(min(mine, key=lambda j: j.total_pp))
            if not best:
                row["why"] = "no seats for everyone in your dates and class via this program"
                out.append(row)
                continue
            b = min(best, key=lambda j: j.total_pp)
            row["best"] = {"direction": b.direction, "total": b.total_pp}
            row["trips"] = []
            row["journeys"] = sorted(best, key=lambda j: j.direction != "outbound")
            for j in row["journeys"]:
                progs_used = sorted({leg.program for leg in j.legs})
                row["trips"].append(
                    f"{j.direction.title()}: ≈ A${j.total_pp:,.0f} pp — "
                    f"{j.describe()}"
                    + (" — taxes partly estimated" if any(leg.taxes_aud_pp is None for leg in j.legs) else "")
                    + (f" — needs points in {len(progs_used)} programs" if len(progs_used) > 1 else ""))
            each = " · ".join(f"{j.direction} ≈A${j.total_pp:,.0f}" for j in sorted(best, key=lambda j: j.direction != "outbound"))
            if b.total_pp <= rules["notify_max_aud_pp"]:
                row["verdict"] = "look"
                row["why"] = f"{each} pp"
            elif b.total_pp <= rules["digest_max_aud_pp"]:
                row["verdict"] = "close"
                row["why"] = f"{each} pp"
            else:
                row["why"] = f"best ≈ A${b.total_pp:,.0f} pp"
            out.append(row)
        order = {"look": 0, "close": 1, "skip": 2}
        out.sort(key=lambda r: (order[r["verdict"]], r["best"]["total"] if r["best"] else 1e9))
        return out

    def daily_digest(self, force: bool = False) -> str:
        today = dt.date.today().isoformat()
        st = _state("digest", {})
        if not force and (st.get("last") == today or _now().hour < 18):
            return "digest: not due"
        offers = [(p, post) for p, post in self.v.list("offer")
                  if str(post.get("first_seen", ""))[:10] == today and not expired(post.get("valid_to"))]
        from .cash import recent

        latest = _state("trip_watch", {})
        current = recent(latest.get("at"), 24)
        watch = latest.get("lines", []) if current else []
        fresh = [x for x in watch if x not in st.get("watch", [])]  # only push what the last digest didn't have
        fare = latest.get("fare") if current else None
        if fare:
            watch = [fare["line"], *watch]
            if fare["pp"] <= 0.97 * st.get("fare_pp", 1e9):  # only when the best real fare got clearly cheaper
                fresh = [fare["line"], *fresh]
                st["fare_pp"] = fare["pp"]
        rows = self.assess_offers(offers) if offers else []
        rules = self.rules()
        icon = {"look": "✅", "close": "🟡", "skip": "⚪"}
        look = [r for r in rows if r["verdict"] == "look"]
        close = [r for r in rows if r["verdict"] == "close"]
        skip = [r for r in rows if r["verdict"] == "skip"]

        def until(r) -> str:
            return f" until {_day(str(r['valid_to'])[:10])}" if r["valid_to"] and not expired(r["valid_to"]) else ""

        def line(r) -> list[str]:
            price = f" · A${r['price']:.2f}/1000" if r["price"] else ""
            out = [f"{icon[r['verdict']]} **{r['program']}**{price}{until(r)}"]
            details = []
            for j in [j for j in r.get("journeys", []) if j.total_pp <= near]:
                p = j.plan(rules)
                ref = self.same_flight_ref(j)
                disc = sameflight.pct_text(j.total_pp, ref, rules) if ref else "same flights unpriced"
                hrs = f" · {itinerary.hours(p.minutes)}" if p and p.minutes else " · times not checked" if not p else ""
                out.append(f"   {'Out' if j.direction == 'outbound' else 'Back'} **≈A${j.total_pp:,.0f}** pp · {disc}"
                           f"\n   {itinerary.city(j.start)} → {itinerary.city(j.end)} {_day(j.depart_date)}{hrs}"
                           + (f"\n   ⚠️ {itinerary.flags(p, rules)}" if p and p.warnings else ""))
                summary, det = trip_lines(j, rules)
                details += [summary[0], disc, *det, ""]
            if details:
                out.append(notify.more(details[:-1]))
            return out

        # Telegram/ntfy only carry trips close to the target; everything else is in the vault note
        near = float(rules.get("telegram_max_aud_pp") or rules["notify_max_aud_pp"] + 500)
        shown = [r for r in look + close if any(j.total_pp <= near for j in r.get("journeys", []))]
        above = [r for r in look + close if r not in shown]
        msg = fresh[:5]+[x for r in shown for x in line(r)]
        if above:
            msg.append(f"🟡 Also checked, all trips above A${near:,.0f} pp: {', '.join(r['program'] for r in above)}")
        if skip:
            msg.append(f"⚪ Not useful for the trip: {', '.join(r['program'] for r in skip)}")
        msg.append(f"🟢 target: return ≤ A${rules.get('green_return_max_aud_pp', 5000):,} pp or one way "
                   f"≤ A${rules['notify_max_aud_pp']:,}. Details: Digest/{today}")
        title = (f"fly daily: {len(look)} offer(s) worth a look" if look
                 else f"fly daily: {len(offers)} new offers, none reach the target")
        body = [f"# Daily digest {today}\n",
                (f"{len(offers)} new offers seen today across {len(rows)} programs. Each program is judged on the "
                f"**cheapest complete trip for everyone** it could pay for, from the latest award sweep, at its "
                f"indicative points price and taxes, sometimes estimated. 🟢 target: return ≤ A${rules.get('green_return_max_aud_pp', 5000):,} pp "
                f"(≈ A${rules['notify_max_aud_pp']:,} each way); a normal cash return in this class is "
                f"A${(rules.get('cash_business_return_range_aud_pp') or [7000, 12000])[0]:,}–"
                f"{(rules.get('cash_business_return_range_aud_pp') or [7000, 12000])[1]:,} pp.\n")]
        if fresh:
            title = "fly daily · trip watch"
        if watch:
            body+=["## Trip watch",*watch,"See [[Trip comparison]]"]
        for label, group in (("✅ Worth a look", look), ("🟡 Close, not there yet", close), ("⚪ Not useful for this trip", skip)):
            body.append(f"\n## {label}\n")
            if not group:
                body.append("none\n")
            for r in group:
                body.append(f"### [[{r['program']}]]\n- Verdict: {r['why']}")
                if r["price"]:
                    body.append(f"- Points price now: A${r['price']:.2f}/1000" + until(r))
                for t in r.get("trips", []):
                    body.append(f"- {t}")
                for j in r.get("journeys", []):
                    p = j.plan(rules)
                    if p:
                        body.append(f"\n**{j.direction.title()}** {itinerary.headline(p)}"
                                    + (f"\n⚠️ {' · '.join(p.warnings)}" if p.warnings else "")
                                    + f"\n\n{itinerary.table(p)}\n")
                body.append("- Offers: " + ", ".join(f"[[{t}]]" for t in r["offers"]) + "\n")
        p = self.v.root / "Digest" / f"{today}.md"
        p.parent.mkdir(exist_ok=True)
        p.write_text(f"---\ntype: digest\ndate: {today}\n---\n" + "\n".join(body))
        if look or shown or fresh:
            self._push(title, "\n".join(msg), "normal" if look else "low")
        else:  # nothing near the target: no message today, the note is still written
            self.v.journal(f"🔕 daily digest not sent: nothing new on the trip watch and no trip ≤ A${near:,.0f} pp among {len(offers)} new offers "
                           f"(see [[Digest/{today}]])")
        if not self.dry_run:
            st.update(last=today, watch=latest.get("lines", []))
            _set_state("digest", st)
        return f"digest: {len(look)} look, {len(close)} close, {len(skip)} skip"

    def weekly_summary(self, force: bool = False) -> str:
        """Sunday summary push + vault note. Deterministic, no LLM."""
        now = _now()
        week = now.strftime("%G-W%V")
        st = _state("weekly", {})
        if not force and (now.weekday() != 6 or now.hour < 9 or st.get("last") == week):
            return "weekly: not due"
        rules = self.rules()
        rows = _state("awards_latest", [])
        cands, _ = self._candidates(rows)
        info = self.funding_info()
        lines = []
        party = self.party()
        push = ["Best price per person, without your own flights to the departure city:"]
        best_dir: dict[str, Journey] = {}
        scored = self.scored_journeys(cands)
        for direction in ("outbound", "return"):
            js = [j for j in scored if j.direction == direction]
            if js:
                j = js[0]
                gap = j.total_pp - rules["notify_max_aud_pp"]
                verdict = "check price and funding" if gap <= 0 else f"🟡 A${gap:,.0f} above"
                lines.append(f"### {direction.title()}: ≈ A${j.total_pp:,.0f} pp ({verdict})\n{j.describe()}\n" +
                             "\n".join(f"- {f.line()}" for f in funding_plan(j, info, party["pax"], party["pax"])))
                best_dir[direction] = j
                ref = self.same_flight_ref(j)
                disc = (
                    sameflight.discount_text(j.total_pp, ref, rules, short=True) if ref else "Same flights unpriced"
                )
                lines[-1] += f"\n- {disc}"
                push.append(f"✈️ **Points {direction}: ≈A${j.total_pp:,.0f}** · {_short(j)} ({verdict})\n   {disc}")
                summary, det = trip_lines(j, rules, title=False)
                push += [f"   {x}" for x in summary]
                push.append(notify.more(det))
                plan = j.plan(rules)
                if plan:
                    lines[-1] += f"\n\n{itinerary.headline(plan)}\n" + (
                        f"⚠️ {' · '.join(plan.warnings)}\n" if plan.warnings else "") + f"\n{itinerary.table(plan)}"
            else:
                lines.append(f"### {direction.title()}: no complete journey found yet")
                push.append(f"✈️ Points {direction}: nothing complete yet")
        lo, hi = int(rules.get("min_stay_days", 150)), int(rules.get("max_stay_days", 180))
        rts = self.round_trips(scored)
        if rts:
            r0 = rts[0]
            why = self.round_trip_gap(best_dir, r0, lo, hi, int(rules.get("bargain_stay_days", 190)),
                                      float(rules.get("high_max_aud_pp", 2500)))
            lines.insert(0, f"### Best round trip: ≈ A${r0.total_pp:,.0f} pp for both directions, {r0.stay_days} days "
                            f"there" + (" ⚠️ stretch (bargain return)" if r0.bargain_stretch else "")
                            + f"\n- Out: {r0.out.describe()}\n- Back: {r0.back.describe()}" + (f"\n\n{why}" if why else ""))
            dot = "Estimate"
            ref = self.same_flight_ref(rt=r0)
            disc = (
                sameflight.discount_text(r0.total_pp, ref, rules, directions=2, short=True)
                if ref
                else "Same flights unpriced"
            )
            lines[0] += "\n- " + disc
            why = f"{disc}\n   {why}" if why else disc
            push.append(f"🔁 {dot} Points round trip that fits your {lo}–{hi}-day stay: ≈A${r0.total_pp:,.0f} "
                        f"({r0.stay_days} days)" + (f"\n   {why}" if why else ""))
        from .cash import recent

        latest = _state("trip_watch", {})
        watch = latest.get("lines", []) if recent(latest.get("at"), 24) else []
        from .cash import CashWatcher
        lines += ["## Current trip watch", *watch, "See [[Trip comparison]] for current complete prices."]
        from . import fares
        book = CashWatcher(self).best_fares()[:3]
        real = [f"💵 {fares.describe(f)}" + ("" if fares.proven(f) else f" · ⚠️ {cabins.name(party['cabin'])} not confirmed") for f in book] or ["No real cash fare fits the dates and stops yet."]
        lines += ["## Best real cash fares", *real]
        push = ["**Best real cash returns** (dated, one ticket):", *real, *watch[:4], ""] + push
        soon = []
        for t, (_, post) in self.programs().items():
            vt = _parse_dt(post.get("buy_price_valid_to"))
            if vt and 0 <= (vt.date() - now.date()).days <= 7:
                soon.append(f"- [[{t}]] A${post.get('buy_price_aud_per_1000')}/1000 until {vt.date()}")
        human = [f"- [[{p.stem}]]" for p, post in self.v.list("lead")
                 if post.get("status") in ("open", "investigating") and post.get("priority") == "high"]
        body = (f"# Weekly summary {week}\n\nTarget: ≤ A${rules['notify_max_aud_pp']:,} pp one-way, all-in.\n\n"
                + "\n\n".join(lines) + "\n\n## Sales ending within 7 days\n" + ("\n".join(soon) or "none") +
                "\n\n## High-priority leads (may need you)\n" + ("\n".join(human) or "none") + "\n")
        p = self.v.root / "Weekly" / f"{week}.md"
        p.parent.mkdir(exist_ok=True)
        p.write_text(f"---\ntype: weekly\nweek: {week}\n---\n{body}")
        msg = ("\n".join(push) + f"\n🟢 = return ≤A${rules.get('green_return_max_aud_pp', 5000):,} pp "
               f"(≈A${rules['notify_max_aud_pp']:,} each way), alerted straight away. 🟡 = everything else."
               f"\nPoints sales ending within 7 days: {len(soon)} · open leads needing you: {len(human)}"
               f"\nDetails: Weekly/{week} in Obsidian.")
        self._push(f"🗓️ fly weekly {week}", msg, "low")
        if not self.dry_run:
            st["last"] = week
            _set_state("weekly", st)
        return f"weekly summary sent ({week})"

    CONSOLIDATE_SYSTEM = """You curate the open leads of a points-hunting agent. Goal: a short, useful list.
Close leads that are duplicates, rules/cautions rather than actions, already answered, or stale.
Merge near-duplicates into the best one. Keep at most 3 'high' priority leads; downgrade the rest.
Return {"close":[{"title":"<exact>","reason":"..."}],
        "merge":[{"into":"<exact title kept>","from":["<exact>",...],"note":"merged insight, 1-2 sentences"}],
        "priority":[{"title":"<exact>","priority":"high|medium|low"}]}"""

    def consolidate_leads(self) -> str:
        leads = {p.stem: (p, post) for p, post in self.v.list("lead")
                 if post.get("status") in ("open", "investigating")}
        if len(leads) < 6:
            return "leads: nothing to consolidate"
        listing = "\n\n".join(f"## {t} [{post.get('priority')}, {post.get('status')}]\n{post.content[:400]}"
                               for t, (_, post) in leads.items())
        data = llm.chat_json(self.s, self.CONSOLIDATE_SYSTEM, f"GOALS: see Home.\n\nOPEN LEADS:\n{listing}",
                             role="planner")
        closed = merged = 0
        stamp = _now().isoformat(timespec="seconds")
        for c in data.get("close") or []:
            if c.get("title") in leads:
                p, post = leads[c["title"]]
                post["status"] = "closed"
                post.content += f"\n\n**Closed {stamp[:10]}:** {c.get('reason', '')}\n"
                _save(p, post)
                closed += 1
        for m in data.get("merge") or []:
            if m.get("into") not in leads:
                continue
            p_into, into = leads[m["into"]]
            for src in m.get("from") or []:
                if src in leads and src != m["into"]:
                    p, post = leads[src]
                    post["status"] = "merged"
                    post.content += f"\n\n**Merged into [[{m['into']}]] {stamp[:10]}.**\n"
                    _save(p, post)
                    merged += 1
            into.content += f"\n\n**Merged {stamp[:10]}:** {m.get('note', '')}\n"
            _save(p_into, into)
        for pr in data.get("priority") or []:
            if pr.get("title") in leads and leads[pr["title"]][1].get("status") in ("open", "investigating"):
                p, post = leads[pr["title"]]
                post["priority"] = pr.get("priority", post.get("priority"))
                _save(p, post)
        archive = self.v.root / "Leads" / "Archive"
        archive.mkdir(exist_ok=True)
        for p, post in self.v.list("lead"):
            if post.get("status") in ("closed", "merged", "dead", "acted"):
                p.rename(archive / p.name)
        return f"leads consolidated: {closed} closed, {merged} merged, {len(leads) - closed - merged} remain"

    def backup_vault(self, keep: int = 30) -> None:
        """Daily tar.gz snapshot of the vault (iCloud syncs, it does not back up)."""
        import tarfile
        bdir = STATE / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        target = bdir / f"vault-{dt.date.today()}.tar.gz"
        if target.exists():
            return
        with tarfile.open(target, "w:gz") as tar:
            tar.add(self.v.root, arcname="vault",
                    filter=lambda ti: None if "/.obsidian/workspace" in ti.name or "/.trash" in ti.name else ti)
        for old in sorted(bdir.glob("vault-*.tar.gz"))[:-keep]:
            old.unlink()

    def live_promos(self) -> list[promos.Promo]:
        covered = {a.get("source") for a in _state("awards_latest", [])}
        return promos.live({t: post for t, (_, post) in self.programs().items()}, covered)

    def promo_best(self, live: list[promos.Promo]) -> dict[str, list]:
        """Cheapest one-way trip pp per running sale, at the sale price. Saved for the dashboard."""
        js = self.scored_journeys(per_route_limit=10) if live else []
        best = {}
        for p in live:
            uses = [j for j in js if any(leg.program == p.program for leg in j.legs)]
            if uses:
                j = min(uses, key=lambda j: j.total_pp)
                best[p.program] = [round(j.total_pp, 2), j.describe()]
        _set_state("promo_best", {"at": _now().isoformat(timespec="seconds"), "best": best})
        return best

    def price_needed(self) -> dict[str, dict]:
        """Per program: the points price (A$/1,000) at which its best one-way trip meets the target."""
        target, out = float(self.rules()["notify_max_aud_pp"]), {}
        for j in self.scored_journeys(per_route_limit=10):
            points = {}
            for leg in j.legs:
                points[leg.program] = points.get(leg.program, 0) + leg.points_pp
            if len(points) != 1:
                continue
            (prog, n), = points.items()
            other = j.total_pp - sum(leg.points_cost_pp for leg in j.legs)
            need = round((target - other) * 1000 / n, 2)
            if need > out.get(prog, {}).get("need", 0):
                out[prog] = {"need": need, "points": n, "other": round(other, 2), "trip": j.describe()}
        _set_state("price_needed", out)
        return out

    def promo_alerts(self) -> str:
        """Push a points sale when it brings a real trip near the target, once per sale unless it gets 5% cheaper."""
        rules, sent = self.rules(), _state("promo_alerts", {})
        live = self.live_promos()
        best = self.promo_best(live)
        needed = self.price_needed()
        target = float(rules["notify_max_aud_pp"])
        near = float(rules.get("telegram_max_aud_pp") or target + 500)

        def told(p):
            old = [float(k.rsplit("|", 1)[1]) for k in sent if k.startswith(f"{p.program}|{p.valid_to}|")]
            return bool(old) and p.price > 0.95 * min(old)

        new = [p for p in live if p.program in best and best[p.program][0] <= near and not told(p)]
        if not new:
            return "promo alerts: nothing new near the target"
        title = (f"fly · {new[0].program} points sale" if len(new) == 1
                 else f"fly · {len(new)} points sales worth a look")
        cheap = any(best[p.program][0] <= target for p in new)
        self._push(title, "\n\n".join(
            promos.alert_text(p, best.get(p.program), target, needed.get(p.program, {}).get("need")) for p in new),
                   "normal" if cheap else "low")
        if not self.dry_run:
            sent.update({p.key(): _now().isoformat(timespec="seconds") for p in new})
            _set_state("promo_alerts", sent)
        return f"promo alerts: {', '.join(p.program for p in new)}"

    def best_case(self) -> str:
        """Cheapest return in the wanted class in the trip windows at today's prices, and at every program's
        typical and best-ever sale prices (sales rarely coincide). Saved for the dashboard."""
        rules = self.rules()
        goals = {("out" if g.get("outbound_window") else "back"): g for g in self.goals()}
        ow = [str(x)[:10] for x in goals["out"]["outbound_window"]]
        bw = [str(x)[:10] for x in goals["back"]["return_window"]]
        lo, hi = int(rules.get("min_stay_days", 150)), int(rules.get("max_stay_days", 180))

        def best_ever(post):
            vals = [Agent.price_aud_per_1000(self, post),
                    *(h["price_aud_per_1000"] for h in post.get("promo_history") or [] if h.get("price_aud_per_1000"))]
            vals = [float(v) for v in vals if v]
            return min(vals) if vals else None

        def pair():
            js = self.scored_journeys(per_route_limit=10)
            pick = lambda dr, w: [(j.total_pp, str(j.arrive_date if dr == "outbound" else j.depart_date)[:10],
                                   " · ".join([j.describe(), *j.doubts])) for j in js
                                  if j.direction == dr and w[0] <= str(j.depart_date)[:10] <= w[1]]
            return dashboard.best_return(pick("outbound", ow), pick("return", bw), lo, hi)

        now = pair()
        try:
            self.price_aud_per_1000 = best_ever  # instance override, removed below
            ever = pair()
            sale = {post.get("seatsaero_source"): self.sale_price(post) for _, post in self.programs().values()}
            self.price_aud_per_1000 = lambda post: min(
                (x for x in (sale.get(post.get("seatsaero_source")), Agent.price_aud_per_1000(self, post)) if x), default=None)
            typical = pair()
        finally:
            del self.price_aud_per_1000
        _set_state("best_case", {"at": _now().isoformat(timespec="seconds"), "now": now, "typical": typical, "best_ever": ever})
        return (f"best case: today A${now['total']:,.0f} pp" if now else "best case: no pair today") + (
            f", typical sale A${typical['total']:,.0f} pp" if typical else "") + (
            f", best-ever sale prices A${ever['total']:,.0f} pp" if ever else "")

    # ------------------------------------------------------------ run
    def run(self) -> str:
        lock = STATE / "run.lock"
        STATE.mkdir(exist_ok=True)
        if lock.exists() and _now().timestamp() - lock.stat().st_mtime < 3600:
            return "another run in progress"
        lock.write_text(str(os.getpid()))
        try:
            self.v.journal("🛫 run started")
            self._safe(self.check_profile, "class and travellers")
            # Mandatory: award sweep when overdue and possible.
            sa = self.sources().get("Seats.aero award search")
            if sa and "Seats.aero award search" in self.overdue_sources() and secrets.has("seatsaero", "api_key"):
                self._safe(self.award_sweep, "award_sweep")
            self._safe(self.whose_turn, "turn")
            if secrets.has("serpapi", "api_key") or ignav.available(self.s):
                from .cash import CashWatcher
                self._safe(lambda: CashWatcher(self).run(), "cash_fares")
            self._safe(self.compare, "compare")
            self._safe(self.check_due_pages, "source rotation")
            self._safe(lambda: "telegram invites: " + (", ".join(people.handle_updates(self.v, _state, _set_state))
                                                       or "none"), "telegram invites")
            self._safe(lambda: watches.run(self), "watches")
            try:
                plan = self.plan()
            except Exception as exc:  # noqa: BLE001 - the digest must still run
                self.log.append(f"Planner unavailable ({type(exc).__name__})")
                plan = {}
            self.v.journal(f"🧠 plan: {plan.get('thinking', '')}")
            for a in (plan.get("actions") or [])[:MAX_ACTIONS]:
                if a.get("action") in ("award_sweep", "check_source"):
                    continue
                self._safe(lambda a=a: self.act(a), json.dumps(a)[:120])
            self._safe(self.promo_alerts, "promo alerts")
            self._safe(self.best_case, "best case")
            self._safe(self.daily_digest,"daily digest")
            open_leads = [1 for _, post in self.v.list("lead") if post.get("status") in ("open", "investigating")]
            if len(open_leads) > 20 or (_now().weekday() == 6 and _state("weekly", {}).get("last") != _now().strftime("%G-W%V")):
                self._safe(lambda: self.consolidate_leads(), "consolidate_leads")
            self._safe(lambda: self.weekly_summary(), "weekly_summary")
            self._safe(lambda: self.backup_vault() or "vault backup ok", "backup")
            _set_state("heartbeat", {"last_run": _now().isoformat(timespec="seconds")})
            self._safe(lambda: f"dashboard → {dashboard.build(self)}", "dashboard")
            self.v.journal("🛬 run finished")
            return "\n".join(self.log)
        finally:
            lock.unlink(missing_ok=True)

    def check_profile(self) -> str:
        """The class or party may have been edited in Obsidian since the last run."""
        from .main_settings import sync_profile
        sync_profile(self)
        return f"searching for {cabins.travellers(self.party()['adults'], self.party()['children'])}, {cabins.name(self.party()['cabin'])}"

    def whose_turn(self) -> str:
        """All trips share one search allowance. With family trips waiting, every other run is theirs."""
        from . import trips
        self.family_turn = trips.is_family_turn(self)
        _set_state("scan_turn", {"last": "family" if self.family_turn else "main"})
        return "date searches this run: " + ("family trip" if self.family_turn else "main trip")

    def _safe(self, fn, label: str) -> None:
        try:
            res = fn()
            self.log.append(res)
            self.v.journal(f"✅ {res}")
        except Exception as e:  # noqa: BLE001 — one broken source must not stop the run
            self.log.append(f"ERROR {label}: {e}")
            self.v.journal(f"⚠️ {label} failed: {e!r}")
            (STATE / "last_error.txt").write_text(traceback.format_exc())
