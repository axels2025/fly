"""One family, several trips: settings, sign-in, who may see what, and searches in any class."""

import datetime as dt
import http.client
import json
import re
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import quote, urlencode

import frontmatter
import pytest

from fly import (
    accounts,
    agent,
    board,
    cash,
    config,
    dashboard,
    fares,
    fareview,
    forms,
    ignav,
    itinerary,
    main_settings,
    people,
    scan,
    settings_edit,
    trips,
    watches,
    webapp,
)

TODAY = dt.date.today()
DAY = lambda n: str(TODAY + dt.timedelta(days=n))
OUT, HOME = (DAY(100), DAY(130)), (DAY(260), DAY(320))

RULES = """---
type: strategy
green_return_max_aud_pp: 5000
notify_max_aud_pp: 2500
high_max_aud_pp: 2500
urgent_max_aud_pp: 2500
digest_max_aud_pp: 4000
telegram_max_aud_pp: 3000  # daily
promo_alert_max_share_of_base: 0.6
promo_alert_max_vs_best: 1.15
cash_business_benchmark_aud_pp: 4750
cash_business_return_range_aud_pp:
- 7000
- 12000
min_stay_days: 150
max_stay_days: 180
europe_airports:
  FRA: 0
  AMS: 0
  LHR: 150  # onward flight
au_airports:  # allowed
  MEL: 0
  PER: 0
stops:  # strict
  max_wait_hours: 6           # fine anywhere
  min_stopover_hours: 24
  max_stopover_hours: 48
  stopover_airports: [SIN, DOH]
---
# Rules
"""


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A complete little fly: vault, settings, state and a pretend Keychain."""
    vault, state, box = tmp_path / "vault", tmp_path / "state", {}
    state.mkdir()
    for d in ("00 Goal", "Strategy", "People", "Programs", "Sources", "Offers", "Leads", "Journal"):
        (vault / d).mkdir(parents=True)
    (vault / "Strategy" / "Decision Rules.md").write_text(RULES)
    for name, k, w in (("Out", "outbound_window", OUT), ("Back", "return_window", HOME)):
        (vault / "00 Goal" / f"{name}.md").write_text(
            f"---\ntype: goal\nstatus: active\npax: 2\ncabin: business\n{k}:\n- '{w[0]}'\n- '{w[1]}'\n---\n# {name}\n")
    for n, role in (("Ann", "admin"), ("Ben", "member"), ("Cat", "member")):
        (vault / "People" / f"{n}.md").write_text(f"---\ntype: person\nrole: {role}\nnotify: telegram\n---\n# {n}\n")
    (vault / "Changelog.md").write_text("# Changelog\n")
    raw = {**config.load_settings(config.ROOT / "config" / "settings.toml").raw, "vault": {"path": str(vault)}}
    raw["trip"] = {**raw["trip"], "gateways": ["FRA", "AMS"], "alternates": ["PER-AMS"]}
    settings = config.Settings(raw=raw, root=tmp_path)
    for m in (agent, cash, dashboard, ignav, trips):
        monkeypatch.setattr(m, "STATE", state)
    for m in (webapp, main_settings, agent):
        monkeypatch.setattr(m, "load_settings", lambda *a: settings)
    from fly import secrets
    monkeypatch.setattr(secrets, "get", lambda s, k, required=True: box.get((s, k)))
    monkeypatch.setattr(secrets, "set", lambda s, k, v: box.__setitem__((s, k), v))
    monkeypatch.setattr(secrets, "has", lambda s, k: (s, k) in box)
    monkeypatch.setattr(secrets, "delete", lambda s, k: box.pop((s, k)))
    monkeypatch.setattr(webapp.time, "sleep", lambda s: None)
    yield SimpleNamespace(vault=vault, state=state, box=box, settings=settings, agent=lambda: agent.Agent(settings, dry_run=True))
    itinerary.set_home(None)
    fareview.JOBS.clear()


class Client:
    def __init__(self, app, port):
        self.app, self.port, self.cookie = app, port, ""

    def sign_in(self, name):
        self.cookie = webapp.sign(name, self.app.session_key(name))
        return self

    def __call__(self, method, path, data=None, csrf=True):
        c = http.client.HTTPConnection("127.0.0.1", self.port)
        body = urlencode({**(data or {}), "csrf": webapp.csrf(self.cookie, self.app.key) if csrf else "x"}, doseq=True)
        c.request(method, path, body if method == "POST" else None, {"Cookie": f"fly={self.cookie}", "Host": "mac.local:8765"})
        r = c.getresponse()
        return SimpleNamespace(code=r.status, to=r.headers.get("Location") or "", cookie=r.headers.get("Set-Cookie") or "",
                               text=r.read().decode())


@pytest.fixture
def web(home):
    home.box[("web", "passcode")] = accounts.hash_passcode("old shared one")
    app = webapp.App()
    s = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(app, via_tunnel=False))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield SimpleNamespace(**vars(home), app=app, client=lambda name=None: (
        Client(app, s.server_port).sign_in(name) if name else Client(app, s.server_port)))
    s.shutdown()


TOKYO = {"title": "Japan", "from": "Melbourne", "to": "Tokyo", "trip": "return", "depart_a": DAY(60), "depart_b": DAY(80),
         "stay_min": "10", "stay_max": "14", "cabin": "economy", "adults": "2", "children": "1", "max_stops": "1",
         "max_wait_hours": "5", "stopover_airports": "", "min_stopover_hours": "24", "max_stopover_hours": "48",
         "max_journey_hours": "20", "avoid_airlines": "xx", "max_price_aud_pp": "1200"}


def add_trip(client, **kw):
    r = client("POST", "/trips/save", {**TOKYO, **kw})
    assert r.code == 303 and r.to.startswith("/trip?id="), r.to
    return re.match(r"/trip\?id=(\w+)", r.to)[1]


# ---------------------------------------------------------------- signing in
def test_old_shared_passcode_becomes_the_admins_own_and_nobody_elses(web):
    c = web.client()
    ok = c("POST", "/login", {"name": "ann", "code": "old shared one"})
    assert ok.code == 303 and "fly=Ann" in ok.cookie
    assert c("POST", "/login", {"name": "Ben", "code": "old shared one"}).code == 401
    assert c("GET", "/trips").to == "/login" and c("GET", "/").to == "/login"


def test_invite_works_once_and_a_reset_signs_the_person_out(web):
    ann, new = web.client("Ann"), web.client()
    page = ann("POST", "/people/add", {"name": "Dee"})
    code = re.search(r"http://mac\.local:8765/join\?code=([\w-]+)", page.text)[1]
    assert code not in (web.state / "joins.json").read_text()  # only a hash is kept
    assert "Hi Dee" in new("GET", f"/join?code={code}").text
    assert new("POST", "/join", {"code": code, "new": "short", "again": "short"}).code == 400
    done = new("POST", "/join", {"code": code, "new": "purple teapot", "again": "purple teapot"})
    assert done.code == 303 and new("POST", "/join", {"code": code, "new": "purple teapot", "again": "purple teapot"}).code == 410
    dee = web.client()
    dee.cookie = re.match(r"fly=([^;]+)", done.cookie)[1]
    assert dee("GET", "/trips").code == 200
    assert dee("POST", "/account/passcode", {"old": "wrong", "new": "green teapot", "again": "green teapot"}).to.count("wrong")
    changed = dee("POST", "/account/passcode", {"old": "purple teapot", "new": "green teapot", "again": "green teapot"})
    assert "fly=Dee" in changed.cookie and dee("GET", "/trips").to == "/login"  # the earlier cookie is dead


def test_an_expired_or_made_up_link_opens_nothing(web):
    now = dt.datetime.now()
    joins, code = accounts.new_link({}, "Ben", now)
    assert accounts.who_joins(joins, code, now) == "Ben"
    assert accounts.who_joins(joins, code, now + dt.timedelta(days=8)) is None and accounts.who_joins(joins, "", now) is None
    again, _ = accounts.new_link(joins, "Ben", now)
    assert accounts.who_joins(again, code, now) is None  # a newer link replaces the older one


def test_removed_person_is_out_and_their_trips_stop(web):
    ben = web.client("Ben")
    ident = add_trip(ben)
    ann = web.client("Ann")
    assert ann("POST", "/people/remove", {"name": "Ann"}).to.count("Not%20saved")
    ann("POST", "/people/remove", {"name": "Ben"})
    assert ben("GET", "/trips").to == "/login" and "Ben" not in web.app.folks()
    assert next(t for t in trips.load(web.app.v, web.settings) if t.id == ident).watch.status == "paused"


@pytest.mark.parametrize("name", ["../x", "Ann", "ann", "", "a|b", "<b>", "x" * 40])
def test_names_are_checked(web, name):
    assert "Not%20saved" in web.client("Ann")("POST", "/people/add", {"name": name}).to


# ---------------------------------------------------------------- who may see and change what
def test_members_reach_only_their_own_and_shared_trips(web):
    ann, ben, cat = (web.client(n) for n in ("Ann", "Ben", "Cat"))
    ident = add_trip(ben)
    assert "Japan" in ben("GET", "/trips").text and "Japan" in ann("GET", "/trips").text and "Japan" not in cat("GET", "/trips").text
    for path in (f"/trip?id={ident}", f"/trip/edit?id={ident}", f"/fares/job?trip={ident}&key=search", "/trip?id=main", "/settings", "/people"):
        assert cat("GET", path).code == 404, path
    for path, data in (("/trips/status", {"id": ident, "do": "archive"}), ("/fares/mark", {"trip": ident, "key": "K", "mark": "hide"}),
                       ("/fares/search", {"trip": ident}), ("/fares/check", {"trip": "main", "key": "K"}), ("/settings", {"cabin": "first"}),
                       ("/people/add", {"name": "Eve"}), ("/people/link", {"name": "Ann"})):
        assert cat("POST", path, data).code == 404, path
    assert "Not%20saved" in cat("POST", "/trips/save", {**TOKYO, "id": ident}).to
    # shared: may look, may not touch
    assert add_trip(ben, id=ident, **{"shared_with:sent": "1", "shared_with:Cat": "on"}) == ident
    seen = cat("GET", f"/trip?id={ident}")
    assert seen.code == 200 and "Shared by Ben" in seen.text and "Search now" not in seen.text and 'data-csrf=""' in seen.text
    assert cat("POST", "/trips/status", {"id": ident, "do": "archive"}).code == 404 and cat("GET", f"/trip/edit?id={ident}").code == 404
    # a member can't make a trip for someone else
    mine = add_trip(cat, owner="Ann")
    assert next(t for t in trips.load(web.app.v, web.settings) if t.id == mine).owner == "Cat"
    assert ben("POST", "/trips/status", {"id": ident, "do": "archive"}, csrf=False).code == 403


def test_main_trip_can_be_shared_without_the_settings(web):
    assert web.client("Ann")("POST", "/settings", {"shared_with:sent": "1", "shared_with:Cat": "on"}).to.count("Saved%201%20change")
    cat, ben = web.client("Cat"), web.client("Ben")
    page = cat("GET", "/trip?id=main")
    assert page.code == 200 and "Points" not in page.text and "Search health" not in page.text
    assert ben("GET", "/trip?id=main").code == 404 and cat("GET", "/settings").code == 404
    assert cat("POST", "/fares/mark", {"trip": "main", "key": "K", "mark": "hide"}).code == 404


def test_live_looks_are_rationed_for_members(web, monkeypatch):
    calls = []
    monkeypatch.setattr(fareview, "start_search", lambda t: calls.append(t.id))
    ben, ident = web.client("Ben"), None
    ident = add_trip(ben)
    codes = [ben("POST", "/fares/search", {"trip": ident}).code for _ in range(trips.MEMBER_CHECKS + 1)]
    assert codes == [200] * trips.MEMBER_CHECKS + [400] and calls == [ident] * trips.MEMBER_CHECKS
    assert web.client("Ann")("POST", "/fares/search", {"trip": ident}).code == 200


def test_everything_a_person_types_is_escaped(web):
    ben = web.client("Ben")
    ident = add_trip(ben, title="<script>alert(1)</script>")
    for path in ("/trips", f"/trip?id={ident}", f"/trip/edit?id={ident}", "/trips?msg=" + quote("<script>alert(1)</script>")):
        assert "<script>alert" not in ben("GET", path).text


# ---------------------------------------------------------------- the forms
def test_airports_by_name_or_code_with_extra_cost():
    assert forms.airports("Melbourne, fra ams, LHR 150") == {"MEL": 0, "FRA": 0, "AMS": 0, "LHR": 150}
    assert set(forms.airports("tokyo")) == {"NRT", "HND"} and forms.airports("New York") == {"JFK": 0}
    with pytest.raises(ValueError, match="Atlantis"):
        forms.airports("Atlantis")


@pytest.mark.parametrize(("change", "says"), [
    ({"stay_min": "20"}, "shortest stay"), ({"depart_a": DAY(90)}, "before the earliest"), ({"cabin": "royal"}, "choose a class"),
    ({"adults": "0"}, "between 1 and 9"), ({"adults": "9"}, "At most 9"), ({"max_stops": "5"}, "between 0 and 2"), ({"to": "Melbourne"}, "both a departure"),
    ({"max_wait_hours": "30"}, "longest wait"), ({"avoid_airlines": "Qantas"}, "two-letter"), ({"from": ""}, "can't be empty"),
    ({"max_price_aud_pp": "cheap"}, "not a number"), ({"depart_a": DAY(-9), "depart_b": DAY(-2)}, "in the past"),
    ({"max_price_aud_pp": "nan"}, ""), ({"max_price_aud_pp": "inf"}, ""),
])
def test_wrong_trips_are_refused_with_a_reason(change, says):
    form = {k: [v] for k, v in {**TOKYO, **change}.items()}
    with pytest.raises((ValueError, OverflowError), match=says):
        forms.to_watch(form, "Ben", ["Ben"])


def test_a_saved_trip_reads_back_the_same(web):
    ident = add_trip(web.client("Ben"))
    t = next(t for t in trips.load(web.app.v, web.settings) if t.id == ident)
    p = t.prefs()
    assert (p["cabin"], p["adults"], p["children"], p["pax"], p["max_stops"], p["min_stay"]) == ("economy", 2, 1, 3, 1, 10)
    assert t.watch.dests == ["NRT", "HND"] and t.r["stops"]["max_journey_hours"] == 20 and t.r["stops"]["avoid_airlines"] == ["XX"]
    assert t.target == 1200 and p["back_window"] == (DAY(70), DAY(95))


# ---------------------------------------------------------------- main trip settings
def full_form(a, **change):
    """What the browser sends for the whole settings page."""
    out = {}
    for k, v in main_settings.current(a).items():
        if (f := forms.FIELDS.get(k)) is None:
            continue
        if f.kind == "dates":
            out[f"{k}_a"], out[f"{k}_b"] = v
        elif f.kind != "people":
            out[k] = forms.show(f, v)
    return {k: [str(x)] for k, x in {**out, **change}.items()}


def test_saving_an_unchanged_page_changes_nothing(home):
    before = {p: p.read_text() for p in home.vault.rglob("*.md")}
    assert main_settings.save(home.agent(), full_form(home.agent()), "Ann", [], home.state / "l.toml") == ([], [])
    assert before == {p: p.read_text() for p in home.vault.rglob("*.md")}


def test_every_setting_of_the_main_trip_can_be_changed(home, monkeypatch):
    local = home.state / "local.toml"
    changes, _ = main_settings.save(home.agent(), full_form(
        home.agent(), adults="3", children="1", home_airports="PER", au_airports="PER, SYD", europe_airports="Rome, LHR 90, AMS",
        gateways="FCO", alternates="SYD-AMS", outbound_window_a=DAY(101), min_stay_days="20", max_stay_days="30", max_stops="1",
        max_wait_hours="4", min_stopover_hours="12", stopover_airports="ANY", max_journey_hours="28", avoid_airlines="CA"), "Ann", [], local)
    assert len(changes) == 16
    a = home.agent()
    s = itinerary.stop_rules(a.rules())
    assert a.party() == {"cabin": "business", "adults": 3, "children": 1, "pax": 4} and a.home() == ("PER",)
    assert a.europe_airports() == {"AMS": 0, "LHR": 90, "FCO": 0} and list(a.au_airports()) == ["PER", "SYD"]
    assert (s["max_stops"], s["max_wait_hours"], s["min_stopover_hours"], s["max_stopover_hours"], s["stopover_airports"]) == (1, 4, 12, 48, ["ANY"])
    text = (home.vault / "Strategy" / "Decision Rules.md").read_text()
    assert "# fine anywhere" in text and "LHR: 90  # onward flight" in text and "au_airports:  # allowed" in text and "# Rules" in text
    assert 'gateways = ["FCO"]' in local.read_text() and "Travel class" not in (home.vault / "Changelog.md").read_text()


def test_switching_class_keeps_results_and_prices_apart(home):
    a = home.agent()
    cash._set_state("best_fares", {"x": 1})
    main_settings.save(a, full_form(a, green_return_max_aud_pp="4800"), "Ann", [], home.state / "l.toml")
    changes, said = main_settings.save(home.agent(), full_form(home.agent(), cabin="economy", normal_low="1500"), "Ann", [], home.state / "l.toml")
    rules = home.agent().rules()
    assert "Travel class: Business → Economy" in changes and "check the targets" in said[-1]
    assert rules["green_return_max_aud_pp"] == 1800 and rules["urgent_max_aud_pp"] == 900
    assert rules["cash_business_return_range_aud_pp"] == [1500, 3200]  # typed in the same go
    assert cash._state("best_fares", {}) == {}
    cash._set_state("best_fares", {"eco": 1})
    main_settings.save(home.agent(), full_form(home.agent(), cabin="business"), "Ann", [], home.state / "l.toml")
    assert home.agent().rules()["green_return_max_aud_pp"] == 4800 and cash._state("best_fares", {}) == {"x": 1}


def test_class_is_not_switched_in_the_middle_of_a_search(home):
    (home.state / "run.lock").write_text("1")
    with pytest.raises(ValueError, match="searching right now"):
        main_settings.save(home.agent(), full_form(home.agent(), cabin="first"), "Ann", [])
    assert main_settings.save(home.agent(), full_form(home.agent(), max_stops="0"), "Ann", [])[0]


def test_airports_taken_off_the_trip_leave_the_other_lists_too(home):
    _, said = main_settings.save(home.agent(), full_form(home.agent(), europe_airports="Tokyo"), "Ann", [], home.state / "l.toml")
    assert len(said) == 2
    w = cash.CashWatcher(home.agent())
    assert w.cfg["gateways"] == ["NRT", "HND"] and w.cfg["alternates"] == [] and w.title == "Tokyo"
    assert set(scan.routes(w)) == {"MEL-NRT", "MEL-HND", "PER-NRT", "PER-HND"}


def test_one_line_maps_survive_editing():
    t = settings_edit.set_map("---\na: 1\nstops: {max_wait_hours: 6, x: 2}\nb: 2\n---\nBody", "stops", {"max_wait_hours": 5}, drop=False)
    m = frontmatter.loads(t).metadata
    assert m == {"a": 1, "b": 2, "stops": {"max_wait_hours": 5, "x": 2}}
    assert frontmatter.loads(settings_edit.set_map(t, "new", {"A": 1})).metadata["new"] == {"A": 1}


# ---------------------------------------------------------------- flight rules
def seg(o, d, dep, arr, minutes, flight="JL 1", **kw):
    return {"from": o, "to": d, "dep": dep, "arr": arr, "minutes": minutes, "flight": flight, "airline": flight[:2], "cabin": None, **kw}


def test_new_flight_rules():
    trip = [seg("MEL", "SIN", "2027-04-10T08:00", "2027-04-10T14:00", 480), seg("SIN", "NRT", "2027-04-10T17:00", "2027-04-11T01:00", 420)]
    ok = lambda **s: itinerary.stop_problem(trip, {"stops": s})
    assert ok() is None and ok(max_stops=0) == "1 stop on the way" and ok(max_stops=1) is None
    assert ok(max_journey_hours=17) == "18 h journey" and ok(max_journey_hours=18) is None
    assert ok(avoid_airlines=["JL"]) == "flies with JL"
    long = [trip[0], {**trip[1], "dep": "2027-04-11T17:00", "arr": "2027-04-12T01:00"}]
    assert itinerary.stop_problem(long, {"stops": {"max_journey_hours": 16}}) is None  # a day in Singapore isn't travel time
    osl = [{**long[0], "to": "OSL"}, {**long[1], "from": "OSL"}]
    assert "not a stopover city" in itinerary.stop_problem(osl) and itinerary.stop_problem(osl, {"stops": {"stopover_airports": ["ANY"]}}) is None


def test_short_trips_are_split_where_they_turn_around():
    there = seg("MEL", "SYD", "2027-04-10T08:00", "2027-04-10T09:30", 90, leg=0)
    back = seg("SYD", "MEL", "2027-04-12T08:00", "2027-04-12T09:30", 90, leg=1)
    assert [len(p) for p in itinerary.directions([there, back])] == [1, 1]


def test_what_counts_as_proof_depends_on_the_class():
    segs = [seg("MEL", "SIN", "", "", 480), seg("SIN", "NRT", "", "", 420)]
    url = lambda c: f"https://s/f?BookingCodes={c}"
    assert fares.cabin(segs, None, "economy") == "economy"
    assert fares.cabin(segs, url("F,A"), "first") == "first" and fares.cabin(segs, url("F,J"), "first") == "mixed"
    assert fares.cabin(segs, url("W,W"), "premium") == "unknown" and fares.cabin(segs, url("J,J"), "premium") == "premium"
    stated = [{**s, "cabin": "Premium economy"} for s in segs]
    assert fares.cabin(stated, None, "premium") == "premium" and fares.cabin(stated) == "mixed"


# ---------------------------------------------------------------- searching a family trip
def fake_service(monkeypatch, price=3300):
    """The fare service with one sold itinerary per date pair. Records what was asked."""
    asked = []

    def post(path, body, cfg, run_id):
        ignav._count(run_id)
        asked.append((path, body))
        money = {"amount": price, "currency": "AUD"}
        if path == "cheapest-dates":
            return {"dates": [{"departure_date": body["departure_date_range"]["start"], "price": money}]}
        if path == "booking-links":
            legs = 1 if body["ignav_id"] == "one" else 2
            return {"booking_options": [{"leg_indexes": list(range(legs)), "links": [{"provider_name": "Shop", "url": "https://shop.example/x", "price": money}]}]}

        def leg(x):
            return {"segments": [{"departure_airport": x["origin"], "arrival_airport": x["destination"], "duration_minutes": 600,
                                  "departure_time_local": f"{x['departure_date']}T08:00", "arrival_time_local": f"{x['departure_date']}T18:00",
                                  "marketing_carrier_code": "JL", "marketing_carrier_name": "Japan Airlines", "flight_number": "1"}]}
        return {"itineraries": [{"ignav_id": "one" if len(body["legs"]) == 1 else "two", "price": money, "cabin_class": body["cabin_class"],
                                 "legs": [leg(x) for x in body["legs"]]}]}

    monkeypatch.setattr(ignav, "_post", post)
    monkeypatch.setattr(ignav, "available", lambda s: True)
    return asked


@pytest.mark.parametrize("kind", ["return", "oneway"])
def test_family_trip_finds_real_fares_in_its_own_class(web, monkeypatch, kind):
    asked = fake_service(monkeypatch)
    ben = web.client("Ben")
    ident = add_trip(ben, trip=kind)
    told = []
    monkeypatch.setattr(people, "send", lambda s, folks, to, title, text, priority="normal": told.append((to, title, text)))
    a = agent.Agent(web.settings)
    assert trips.is_family_turn(a)
    a.family_turn = True
    text = watches.run(a)
    assert "Ben · Japan" in text, text
    for path, body in asked:
        if path != "booking-links":
            assert (body["adults"], body["children"], body["cabin_class"]) == (2, 1, "economy")
    t = next(t for t in trips.load(web.app.v, web.settings) if t.id == ident)
    f = t.best()[0]
    assert f["landed_pp"] == 1100 and f["pax"] == 3 and bool(f["back"]) == (kind == "return")
    assert not cash._state("best_fares", {})  # the main trip's results are untouched
    assert told == [("Ben", told[0][1], told[0][2])] and "economy for three" in told[0][1] and "A$3,300 for three" in told[0][2]
    page = ben("GET", f"/trip?id={ident}").text
    assert "A$1,100" in page and "for three" in page and "Melbourne" in page and "Tokyo" in page
    assert t.watch.meta["best_cash_pp"] == 1100
    # the same price on other dates is not news
    trips.search_next(a, dt.datetime.now() + dt.timedelta(hours=6))
    assert len(told) == 1


def test_runs_take_turns_and_people_do_too(web, monkeypatch):
    fake_service(monkeypatch)
    a = agent.Agent(web.settings, dry_run=True)
    a.whose_turn()
    assert not a.family_turn  # nobody waits
    b1, b2, c1 = add_trip(web.client("Ben")), add_trip(web.client("Ben"), title="Two"), add_trip(web.client("Cat"))
    turns = []
    for _ in range(4):
        a.whose_turn()
        turns.append(a.family_turn)
    assert turns == [True, False, True, False]
    order = []
    for i in range(3):
        trips.search_next(a, dt.datetime.now() + dt.timedelta(minutes=i))
        order.append(max(agent._state("family_served", {})["trips"].items(), key=lambda kv: kv[1])[0])
    assert set(order) == {b1, b2, c1} and order[1] == c1 or order[0] == c1  # Cat doesn't wait for both of Ben's


def test_paused_and_past_trips_use_nothing(web, monkeypatch):
    asked = fake_service(monkeypatch)
    ben = web.client("Ben")
    ident = add_trip(ben)
    ben("POST", "/trips/status", {"id": ident, "do": "paused"})
    a = agent.Agent(web.settings, dry_run=True)
    assert not trips.waiting(a, dt.datetime.now()) and not asked
    ben("POST", "/trips/status", {"id": ident, "do": "active"})
    assert trips.waiting(a, dt.datetime.now()) and not trips.waiting(a, dt.datetime.now() + dt.timedelta(days=90))


def test_check_now_on_a_family_trip(web, monkeypatch):
    fake_service(monkeypatch)
    ident = add_trip(web.client("Ben"))
    t = next(t for t in trips.load(web.app.v, web.settings) if t.id == ident)
    key = f"MEL-NRT:{DAY(61)}:{DAY(73)}:"
    assert fareview.check_now(t, key).startswith("A$1,100 per person, sold by Shop")
    assert fareview.set_mark(t, key, "star").startswith("Saved") and t.get("trip_marks", {})[key]["pp"] == 1100
    assert "Only return trips" in fareview.check_now(t, f"MEL-FRA:{DAY(61)}:{DAY(73)}:")


def test_editing_a_trip_moves_its_note_and_other_class_starts_fresh(web, monkeypatch):
    fake_service(monkeypatch)
    ben = web.client("Ben")
    ident = add_trip(ben)
    trips.search_next(agent.Agent(web.settings, dry_run=True))
    find = lambda: next(t for t in trips.load(web.app.v, web.settings) if t.id == ident)
    assert find().best()
    add_trip(ben, id=ident, title="Tokyo again")
    assert find().best() and find().title == "Ben · Tokyo again" and len(list((web.vault / "Watches").glob("*.md"))) == 1
    add_trip(ben, id=ident, title="Tokyo again", cabin="business")
    assert not find().best()


# ---------------------------------------------------------------- the main trip in another class
def test_main_trip_in_economy_for_one_searches_and_alerts(home, monkeypatch):
    asked = fake_service(monkeypatch, price=1500)
    main_settings.save(home.agent(), full_form(home.agent(), cabin="economy", adults="1", max_stops="0"), "Ann", [], home.state / "l.toml")
    a = home.agent()
    w = cash.CashWatcher(a)
    scan.run(w, w.get, w.put)
    dates = next(b for p, b in asked if p == "cheapest-dates")
    assert (dates["adults"], dates["cabin_class"], dates["max_stops"]) == (1, "economy", 0) and "children" not in dates
    f = w.best_fares()[0]
    assert f["landed_pp"] == 1500 and fares.proven(f)
    a.dry_run, pushed = False, []
    monkeypatch.setattr(agent.Agent, "_push", lambda self, t, m, p: pushed.append((t, m)))
    board.publish(a)
    assert pushed and "economy for one" in pushed[0][0] and "for one" in pushed[0][1]
    html = dashboard.render(dashboard.collect(home.agent()))
    assert "Economy for one" in html and "Business" not in html.split("<script")[0].replace("Business class", "")
    json.loads(re.search(r'id="data">(.*?)</script>', html)[1])
    assert "in economy class" in a.planner_system() and "direct flights only" in a.planner_system()
