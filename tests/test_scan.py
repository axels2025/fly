import datetime as dt
from types import SimpleNamespace

import pytest

from fly import fares, ignav, itinerary, scan
from fly.agent import HOTELS, Agent, other_program, usable_price

NOW = dt.datetime(2026, 12, 23, 14)
AU = {"MEL": 0, "SYD": 100, "PER": 220, "BNE": 120, "ADL": 100}
EU = {"FRA": 0, "AMS": 0, "CDG": 0, "MAD": 380}
PREFS = {"out_window": ("2027-04-05", "2027-05-10"), "back_window": ("2027-09-15", "2027-11-16"),
         "min_stay": 150, "max_stay": 180, "positioning": {**AU, **EU}}


def seg(o, d, dep, arr):
    return {"from": o, "to": d, "dep": dep, "arr": arr, "airline": "Air", "flight": "AA1", "cabin": None, "minutes": 600}


def via(stop, arrive, leave):
    return [seg("MEL", stop, "2027-04-10T08:00", arrive), seg(stop, "FRA", leave, "2027-04-14T08:00")]


@pytest.mark.parametrize(("stop", "arrive", "leave", "ok"), [
    ("ICN", "2027-04-10T18:00", "2027-04-11T00:00", True),   # 6 h anywhere
    ("SIN", "2027-04-10T18:00", "2027-04-11T00:01", False),  # just over 6 h
    ("SIN", "2027-04-10T18:00", "2027-04-11T04:00", False),  # 10 h, the user's example
    ("SIN", "2027-04-10T18:00", "2027-04-11T17:59", False),
    ("SIN", "2027-04-10T18:00", "2027-04-11T18:00", True),   # 24 h
    ("HAN", "2027-04-10T18:00", "2027-04-12T18:00", True),   # 48 h
    ("BKK", "2027-04-10T18:00", "2027-04-12T18:01", False),
    ("DOH", "2027-04-10T18:00", "2027-04-12T06:00", True),
    ("ICN", "2027-04-10T18:00", "2027-04-12T06:00", False),  # not a stopover city
    ("SIN", "2027-04-10T18:00", "2027-04-10T17:00", False),
])
def test_stop_rule(stop, arrive, leave, ok):
    assert (itinerary.stop_problem(via(stop, arrive, leave)) is None) is ok


def test_unknown_connection_time_is_not_accepted():
    assert itinerary.stop_problem(via("SIN", "2027-04-10T18:00", ""))


def test_windows_cover_every_departure_once_and_fit_both_ends():
    for stay in range(151, 182):
        days = []
        for lo, hi in scan.windows(PREFS, stay, NOW.date()):
            a, b = dt.date.fromisoformat(lo), dt.date.fromisoformat(hi)
            assert (b - a).days <= 30
            days += [a + dt.timedelta(days=i) for i in range((b - a).days + 1)]
        assert len(days) == len(set(days))
        for d in days:
            assert "2027-04-05" <= str(d) <= "2027-05-10"
            assert "2027-09-15" <= str(d + dt.timedelta(days=stay)) <= "2027-11-16"
    assert sorted(scan.spread(151, 181)) == list(range(151, 182))


@pytest.fixture
def watcher(monkeypatch, tmp_path):
    monkeypatch.setattr(ignav, "STATE", tmp_path)
    a = SimpleNamespace(au_airports=lambda: AU, europe_airports=lambda: EU,
                        s=SimpleNamespace(raw={"ignav": {"run_cap": 4, "daily_cap": 100}}))
    return SimpleNamespace(a=a, r={}, cfg={"gateways": ["FRA", "AMS", "CDG"], "alternates": []}, run_id="r1", log=[],
                           prefs=lambda: PREFS)


def flights(out, back, wait_ok=True):
    d, b = dt.date.fromisoformat(out), dt.date.fromisoformat(back)
    n = 3 if wait_ok else 12
    first = dt.datetime.combine(d, dt.time(8))
    mid = first + dt.timedelta(hours=8)
    return [[seg("MEL", "SIN", first.isoformat(), mid.isoformat()),
             seg("SIN", "FRA", (mid + dt.timedelta(hours=n)).isoformat(), f"{d + dt.timedelta(days=1)}T09:00")],
            [seg("FRA", "MEL", f"{b}T10:00", f"{b + dt.timedelta(days=1)}T20:00")]]


def test_scan_skips_bad_waits_and_stays_inside_caps(watcher, monkeypatch):
    later = (NOW + dt.timedelta(days=1)).isoformat()
    store, calls = {"sale_leads": {"a": {"route": "DEL-FRA", "observed_at": later},
                                   "b": {"route": "KUL-CDG", "observed_at": later}},
                    "scan_grid": {"SIN-FRA:2027-04-10:2027-09-20:": {"price": 100, "at": NOW.isoformat()}}}, []

    def dates(o, d, lo, hi, stay, cfg, run_id):
        assert o in AU and d in EU  # never a flight to or from Asia
        ignav._count(run_id)
        calls.append((o, d, stay, lo))
        back = str(dt.date.fromisoformat(lo) + dt.timedelta(days=stay))
        return [{"outbound_date": lo, "return_date": back, "price": 9000}]

    def itineraries(legs, cfg, run_id):
        ignav._count(run_id)
        out, back = legs[0][2], legs[1][2]
        return [{"id": "wait", "price": 9000, "status": "verified", "legs": flights(out, back, False)},
                {"id": "phantom", "price": 9100, "status": "verified", "legs": flights(out, back)},
                {"id": "real", "price": 9700, "status": "verified", "legs": sold(flights(out, back))}]

    def sold(legs):
        return [[{**s, "flight": "BB2"} for s in leg] for leg in legs]

    def seller(ident, n, cfg, run_id, cabin):
        ignav._count(run_id)
        assert ident != "wait"  # never pay for a look at a trip that breaks the rules
        return {"price": 9800, "name": "Agency", "url": "https://buy"} if ident == "real" else None

    monkeypatch.setattr(ignav, "dates", dates)
    monkeypatch.setattr(ignav, "itineraries", itineraries)
    monkeypatch.setattr(ignav, "seller", seller)
    get, put = (lambda n, d: store.get(n, d)), store.__setitem__
    scan.run(watcher, get, put, NOW)
    assert ignav.usage()["total"] <= 4
    assert all(k[:3] in AU for k in store["scan_grid"])
    best = fares.ranked(store["best_fares"], PREFS)
    # The cheaper ones have a 12-hour wait or no seller, and the seller's price counts, not the listed one.
    assert best and all(f["total"] == 9800 and f["seller"] == "Agency" for f in best)
    for i in range(12):
        watcher.run_id = f"n{i}"
        scan.run(watcher, get, put, NOW + dt.timedelta(hours=3 * i))
    assert {c[1] for c in calls} == set(EU)  # keeps rotating
    assert len(calls) == len(set(calls))  # nothing scanned twice


def test_best_fare_is_kept_until_rules_or_dates_exclude_it():
    book = {}
    segs = [s for leg in flights("2027-04-09", "2027-09-19") for s in leg]
    f = fares.upsert(book, PREFS, "MEL-FRA", "2027-04-09", "2027-09-19", 9800, segs, "https://x", "Ignav", NOW)
    assert f["landed_pp"] == 4900 and not f["google_at"]
    fares.upsert(book, PREFS, "MEL-FRA", "2027-04-09", "2027-09-19", 9900, segs, "https://x", "Google Flights",
                 NOW + dt.timedelta(days=5))
    assert len(book) == 1 and fares.ranked(book, PREFS)[0]["low_pp"] == 4900
    assert not fares.ranked(book, {**PREFS, "max_stay": 155})
    assert not fares.ranked(book, PREFS, {"stops": {"max_wait_hours": 2}})


def test_seller_must_cover_both_directions(monkeypatch):
    def link(p):
        return {"provider_name": f"S{p}", "url": "https://x", "price": {"amount": p, "currency": "AUD"}}

    data = {"booking_options": [{"leg_indexes": [0], "links": [link(100)]},
                                {"leg_indexes": [0, 1], "links": [link(9500), link(9300)]}]}
    monkeypatch.setattr(ignav, "_post", lambda *a: data)
    assert ignav.seller("i", 2, {}, "r")["price"] == 9300
    data["booking_options"].pop()
    assert ignav.seller("i", 2, {}, "r") is None


def test_only_prices_an_australian_member_can_pay():
    vs = {"price_currency": "GBP"}
    assert usable_price(vs, {"price_per_1000": 8.3, "currency": "GBP", "audience": "everyone"})
    assert not usable_price(vs, {"price_per_1000": 13.9, "currency": "USD"})
    assert not usable_price({}, {"price_per_1000": 1, "currency": "EUR", "audience": "targeted"})
    assert not usable_price({}, {"price_per_1000": 1, "currency": "EUR", "audience": "residents_of:germany"})
    assert usable_price({}, {"price_per_1000": 1, "currency": "AUD", "audience": "residents_of:australia"})
    assert HOTELS and other_program("Aeroplan", "https://a.com/buy-marriott-bonvoy-points/")
    assert not other_program("Marriott Bonvoy", "https://a.com/buy-marriott-bonvoy-points/")


def test_research_is_not_repeated(monkeypatch):
    from fly import agent
    rows = []
    monkeypatch.setattr(agent, "_state", lambda n, d: rows if n == "research_log" else d)
    a = Agent.__new__(Agent)
    monkeypatch.setattr(Agent, "programs", lambda self: {"Virgin Atlantic Flying Club": None, "Aeroplan": None})
    at = agent._now().isoformat()
    rows.append({"at": at, "q": "What is the current Aeroplan points sale price", "programs": ["Aeroplan"], "answer": ""})
    assert "already asked" in a.research_refused("what is the current price of the Aeroplan points sale")
    assert not a.research_refused("Which airlines sell business returns to Budapest with a six month stay")
    rows += [{**rows[0], "q": f"zz{i}"} for i in range(2)]
    assert "this week" in a.research_refused("Aeroplan partner chart to Vienna")
    rows += [{**rows[0], "q": f"yy{i}", "programs": []} for i in range(5)]
    assert a.research_refused("Something entirely different") == "daily limit"


def test_flights_within_australia_are_named_not_priced(monkeypatch):
    a = Agent.__new__(Agent)
    monkeypatch.setattr(Agent, "rules", lambda self: {"au_airports": {"MEL": 0, "PER": 220}})
    assert a.au_airports() == {"MEL": 0, "PER": 0}
    prefs = {**PREFS, "positioning": {**EU, **a.au_airports()}}
    segs = [s for leg in flights("2027-04-21", "2027-10-04") for s in leg]
    book = {}
    fares.upsert(book, PREFS, "PER-FRA", "2027-04-21", "2027-10-04", 10958, segs, "https://x", "Ignav", NOW)
    best = fares.ranked(book, prefs)[0]  # stored with the old A$220 each way, recalculated without it
    assert best["landed_pp"] == 5479 and "plus your own flights Melbourne–Perth" in fares.describe(best)
    assert itinerary.own_flight("MEL") == ""
