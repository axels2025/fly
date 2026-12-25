import datetime as dt
import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from test_scan import AU, EU, NOW, PREFS, flights

from fly import board, fares, fareview, ignav, people, scan, webapp
from fly.cash import CashWatcher
from fly.notify import PRIORITY

SEGS = [s for leg in flights("2027-04-21", "2027-10-04") for s in leg]
KEY = "MEL-FRA:2027-04-21:2027-10-04:"


def stored(total=10958, now=NOW, book=None, **kw):
    book = {} if book is None else book
    f = fares.upsert(book, PREFS, "MEL-FRA", "2027-04-21", "2027-10-04", total, SEGS, "https://g", "Ignav", now)
    f.update(kw)
    return book


def test_price_history_keeps_changes_only():
    book = stored()
    stored(10958, NOW + dt.timedelta(days=1), book)
    stored(10400, NOW + dt.timedelta(days=2), book)
    stored(10000, NOW + dt.timedelta(days=2, hours=3), book)
    assert book[KEY]["history"] == [["2026-12-23", 5479.0], ["2026-12-25", 5000.0]]


def test_hidden_trips_leave_every_list():
    book = stored()
    assert fares.ranked(book, PREFS) and not fares.ranked(book, PREFS, hidden={KEY})
    assert KEY not in [n[0] for n in scan.neighbours(book, {}, {}, PREFS, {}, NOW)]


def test_neighbours_stay_inside_the_trip_rules():
    near = scan.neighbours(stored(), {}, {}, PREFS, {}, NOW + dt.timedelta(days=8))
    assert near[0][1] in ("MEL-AMS", "MEL-CDG") and near[0][2:4] == ("2027-04-21", "2027-10-04")
    for _, _, out, back, _ in near:
        assert "2027-04-05" <= out <= "2027-05-10" and "2027-09-15" <= back <= "2027-11-16"
    done = {near[0][0]: {"at": (NOW + dt.timedelta(days=7)).isoformat()}}
    assert near[0][0] not in [n[0] for n in scan.neighbours(stored(), {}, done, PREFS, {}, NOW + dt.timedelta(days=8))]


def test_routes_that_open_dearer_are_ranked_lower():
    at = NOW.isoformat()
    grid = {"PER-AMS:2027-04-21:2027-10-04:": {"price": 13000, "at": at}, "PER-FRA:2027-04-21:2027-10-04:": {"price": 13800, "at": at}}
    checked = {f"PER-AMS:2027-04-1{i}:2027-10-01:": {"price": 13000, "fare": 22000, "fits": True, "at": at} for i in range(4)}
    checked |= {f"PER-FRA:2027-04-1{i}:2027-10-01:": {"price": 13800, "fare": 13000, "fits": True, "at": at} for i in range(4)}
    assert scan.unchecked(grid, checked, PREFS, NOW)[0][2] == "PER-FRA"


def test_manual_checks_have_their_own_allowance(monkeypatch, tmp_path):
    monkeypatch.setattr(ignav, "STATE", tmp_path)
    cfg = {"total_cap": 100, "daily_cap": 2, "run_cap": 9, "manual_daily_cap": 3}
    for _ in range(2):
        ignav._count("run")
    assert ignav.left(cfg, "run2") == 0 and ignav.left(cfg, "check-1") == 3
    ignav._count("check-1")
    assert ignav.left(cfg, "check-1") == 2 and ignav.usage()["total"] == 3


def test_check_one_updates_or_retires_a_trip(monkeypatch):
    w = SimpleNamespace(a=SimpleNamespace(au_airports=lambda: AU, europe_airports=lambda: EU, s=SimpleNamespace(raw={})),
                        run_id="check-1", prefs=lambda: PREFS, r={})
    monkeypatch.setattr(ignav, "left", lambda *a: 4)
    store = {"best_fares": stored()}
    get, put = (lambda n, d: store.get(n, d)), store.__setitem__
    monkeypatch.setattr(scan, "open_fare", lambda *a: (stored(10000, seller="Shop", buy_url="https://b")[KEY], None))
    assert scan.check_one(w, get, put, KEY, NOW)[1] == "A$5,000 per person, down from A$5,479, sold by Shop. Business is not confirmed on every flight."
    monkeypatch.setattr(scan, "open_fare", lambda *a: (None, "nobody selling the listed price"))
    fare, text = scan.check_one(w, get, put, KEY, NOW)
    assert fare is None and "nobody selling" in text and not fares.ranked(store["best_fares"], PREFS)
    assert "Only return trips" in scan.check_one(w, get, put, "DEL-FRA:2027-04-21:2027-10-04:", NOW)[1]


def test_saved_trip_alerts_once_per_drop():
    sent, pushed = {}, []
    agent = SimpleNamespace(_push=lambda title, text, priority: pushed.append((title, text, PRIORITY[priority])))
    marks = {KEY: {"mark": "star", "at": "2026-12-23T10:00:00", "pp": 5479}}
    tell = lambda book: board.saved_alerts(agent, book, marks, sent, NOW, PREFS)
    assert tell(stored(10900)) == 0  # under 3%
    assert tell(stored(10000)) == 1 and tell(stored(10000)) == 0
    gone = stored(10000, gone="2026-12-25T10:00:00")
    assert tell(gone) == 1 and tell(gone) == 0 and len(pushed) == 2


def test_card_escapes_and_shows_booking_letters():
    codes = "https://shop.example/f?BookingCodes=D,I,C&x=1"
    book = stored(seller="<b>Shop</b>", buy_url=codes)
    v = fareview.view(KEY, fares.ranked(book, PREFS)[0], {})
    html = fareview.card(v, 5000)
    assert "&lt;b&gt;Shop" in html and "<b>Shop" not in html and "class I" in html and "A$479 above target" in html
    book[KEY]["buy_url"] = "javascript:alert(1)"
    assert "javascript:" not in fareview.card(fareview.view(KEY, fares.ranked(book, PREFS)[0], {}), 5000)
    assert "<" not in fareview.script_json({"a": "</script>"})


@pytest.fixture
def server(monkeypatch):
    folks = {"Ann": people.Person("Ann", "admin", "telegram", None, 6), "Ben": people.Person("Ben", "member", "telegram", None, 6)}
    app = SimpleNamespace(key=b"k" * 32, lock=threading.Lock(), folks=lambda: folks)
    monkeypatch.setattr("fly.agent.Agent", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(fareview, "set_mark", lambda agent, key, mark: calls.append((key, mark)) or "Saved.")
    s = ThreadingHTTPServer(("127.0.0.1", 0), webapp.make_handler(app, via_tunnel=False))
    threading.Thread(target=s.serve_forever, daemon=True).start()

    def post(name, path, body, csrf=True):
        cookie = webapp.sign(name, app.key)
        c = http.client.HTTPConnection("127.0.0.1", s.server_port)
        token = webapp.csrf(cookie, app.key) if csrf else "wrong"
        c.request("POST", path, f"{body}&csrf={token}", {"Cookie": f"fly={cookie}"})
        r = c.getresponse()
        return r.status, r.read().decode()

    yield post, calls
    s.shutdown()


def test_only_admins_with_a_valid_token_can_mark_trips(server):
    post, calls = server
    assert post("Ann", "/fares/mark", "key=K&mark=star", csrf=False)[0] == 403
    assert post("Ben", "/fares/mark", "key=K&mark=star")[0] == 404
    assert not calls
    status, body = post("Ann", "/fares/mark", "key=K&mark=star")
    assert status == 200 and json.loads(body) == {"text": "Saved."} and calls == [("K", "star")]
    assert post("Ann", "/fares/check", "key=../../etc")[0] == 400


def test_cash_watcher_uses_the_same_hidden_list(monkeypatch):
    w = CashWatcher.__new__(CashWatcher)
    w._prefs, w.r = PREFS, {}
    data = {"best_fares": stored(), "trip_marks": {}}
    monkeypatch.setattr("fly.cash._state", lambda n, d: data.get(n, d))
    assert w.best_fares()
    data["trip_marks"] = {KEY: {"mark": "hide"}}
    assert not w.best_fares()


def test_neighbours_try_home_first_then_other_cities():
    book = {}
    segs = [{**s, "from": "PER" if s["from"] == "MEL" else s["from"], "to": "PER" if s["to"] == "MEL" else s["to"]} for s in SEGS]
    fares.upsert(book, PREFS, "PER-FRA", "2027-04-21", "2027-10-04", 9430, segs, "https://g", "Ignav", NOW)
    near = [n[1] for n in scan.neighbours(book, {}, {}, PREFS, {}, NOW + dt.timedelta(days=8))]
    assert near[0] == "MEL-FRA" and {"SYD-FRA", "BNE-FRA", "ADL-FRA", "PER-AMS"} <= set(near)


def test_alerted_fare_gets_one_follow_up():
    pushed = []
    agent = SimpleNamespace(_push=lambda title, text, priority: pushed.append((title, text, PRIORITY[priority])))
    sent = {"fare:" + KEY: {"at": "2026-12-23T10:00:00", "per_direction": 4715}}
    tell = lambda book: board.lost_alerts(agent, book, sent, 5000, PREFS, NOW)
    assert tell(stored(10400)) == 0  # 5,200 is within 5% of the target
    assert tell(stored(11000)) == 1 and tell(stored(11000)) == 0
    sent["fare:" + KEY].pop("over")
    assert tell(stored(9430, gone="2026-12-24T10:00:00")) == 1 and "no longer sold" in pushed[-1][1 - 1]


def test_alert_names_seller_price_for_two_and_cautions():
    book = stored(9430, seller="Shop", buy_url="https://shop.example/x")
    text = board.fare_alert(fares.ranked(book, PREFS)[0], {})
    assert "A$9,430 for two" in text and "[Open at Shop](https://shop.example/x)" in text and "economy between Australia and Asia" in text


def test_a_newer_look_from_the_app_survives_a_run(monkeypatch, tmp_path):
    monkeypatch.setattr(ignav, "STATE", tmp_path)
    w = SimpleNamespace(a=SimpleNamespace(au_airports=lambda: AU, europe_airports=lambda: EU, s=SimpleNamespace(raw={})),
                        run_id="r", prefs=lambda: PREFS, r={}, cfg={"gateways": ["FRA"], "alternates": []}, log=[])
    store = {"best_fares": stored()}
    get, put = (lambda n, d: store.get(n, d)), store.__setitem__

    def dates(*a):
        ignav._count("r")
        store["best_fares"] = stored(9000, NOW + dt.timedelta(minutes=5))  # "Check now" during the run
        return []

    monkeypatch.setattr(ignav, "dates", dates)
    monkeypatch.setattr(scan, "open_fare", lambda *a: ignav._count("r") or ignav._count("r") or (None, "x"))
    scan.run(w, get, put, NOW)
    assert store["best_fares"][KEY]["total"] == 9000


def test_wrong_passcodes_pause_one_device():
    a = webapp.Attempts()
    for _ in range(webapp.MAX_TRIES):
        assert not a.blocked("1", 1000)
        a.wrong("1", 1000)
    assert a.blocked("1", 1001) and not a.blocked("2", 1001) and not a.blocked("1", 1000 + webapp.LOCK_SECONDS)


def test_pages_that_refuse_are_rested(monkeypatch):
    from fly import agent
    data = {}
    monkeypatch.setattr(agent, "_state", lambda n, d: data.get(n, d))
    monkeypatch.setattr(agent, "_set_state", data.__setitem__)
    a = agent.Agent.__new__(agent.Agent)
    post = SimpleNamespace(get={"url": "https://x"}.get)
    monkeypatch.setattr(agent.Agent, "sources", lambda self: {"Page": (None, post)})

    def refuse(self, title):
        raise ValueError("Source returned HTTP 403")

    monkeypatch.setattr(agent.Agent, "check_source", refuse)
    for _ in range(3):
        assert a.overdue_sources() == ["Page"]
        with pytest.raises(ValueError):
            a._check_or_count("Page")
    assert a.overdue_sources() == [] and "refuses" in a.source_schedule()[1]["Page"]
    monkeypatch.setattr(agent.Agent, "check_source", lambda self, t: "ok")
    assert a._check_or_count("Page") == "ok" and a.overdue_sources() == ["Page"]


def test_state_files_are_swapped_in_whole(tmp_path):
    from fly import store
    p = tmp_path / "s" / "x.json"
    store.write(p, {"a": 1})
    with pytest.raises(ValueError):
        loop = []
        loop.append(loop)
        store.write(p, loop)
    assert store.read(p, None) == {"a": 1} and [f.name for f in p.parent.iterdir()] == ["x.json"]


def test_watchdog_speaks_once_when_runs_stop_and_once_when_back():
    from fly.telegram_bot import watchdog
    ago = lambda h: (NOW - dt.timedelta(hours=h)).isoformat()
    assert watchdog(ago(6), {}, NOW) == (None, {}) and watchdog(None, {}, NOW) == (None, {})
    text, warned = watchdog(ago(10), {}, NOW)
    assert "10 hours ago" in text and watchdog(ago(12), warned, NOW) == (None, warned)
    text, warned = watchdog(ago(1), warned, NOW)
    assert "again" in text and warned == {}


def link(letters="", basis=""):
    return f"https://shop.example/f?BookingCodes={letters}&FareBasisCodes={basis}"


def test_cabin_needs_evidence_for_every_long_flight():
    segs = [{"flight": "OD 194", "minutes": 350}, {"flight": "WY 823", "minutes": 425}, {"flight": "XX 1", "minutes": 60}]
    assert fares.cabin(segs) == fares.cabin(segs, "https://shop.example/x/Business") == "unknown"
    assert fares.cabin(segs, link("D,P,Y")) == "business"  # P is business at Oman Air; short feeders may be economy
    assert fares.cabin(segs, link("P,D,D")) == "unknown"  # elsewhere P can be premium economy
    assert fares.cabin(segs, link("Y,D,D")) == "mixed"
    assert fares.cabin(segs, link("D,D,D", "DMXOW,DCF6,DCF6")) == "mixed"
    assert fares.cabin(segs, link("D,D")) == "unknown"
    google = [{**s, "cabin": "Business Class"} for s in segs]
    assert fares.cabin(google) == "business"
    assert fares.cabin([{**google[0], "cabin": "Economy"}, *google[1:]]) == "mixed"
    assert fares.cabin([]) == "unknown"


def test_part_economy_fares_leave_the_list_and_unproven_ones_say_so():
    n = len(SEGS)
    assert not fares.ranked(stored(9430, seller="S", buy_url=link(",".join("Y" * n))), PREFS)
    f = fares.ranked(stored(9430, seller="S", buy_url="https://s"), PREFS)[0]
    assert "not confirmed" in fares.sold_by(f) and "Business not confirmed" in fareview.view(KEY, f, {})["chips"]
    f = fares.ranked(stored(9430, seller="S", buy_url=link(",".join("D" * n))), PREFS)[0]
    assert "not confirmed" not in fares.sold_by(f) and fareview.view(KEY, f, {})["confirmed"]


def test_an_old_google_look_does_not_vouch_for_a_new_seller():
    book = stored()
    book[KEY]["google_at"] = "2026-12-20T10:00:00"
    assert not fares.proven(stored(9430, book=book)[KEY])


def test_seller_skips_part_economy_and_prefers_proof_at_the_same_price(monkeypatch):
    def option(p, url):
        return {"provider_name": url, "url": url, "price": {"amount": p, "currency": "AUD"}}

    data = {"booking_options": [{"leg_indexes": [0, 1], "links": [option(8000, "mixed"), option(9430, "unknown"), option(9462, "business")]}]}
    monkeypatch.setattr(ignav, "_post", lambda *a: data)
    assert ignav.seller("i", 2, {}, "r", lambda url: url)["price"] == 9462
    data["booking_options"][0]["links"][2]["price"]["amount"] = 9900
    assert ignav.seller("i", 2, {}, "r", lambda url: url)["price"] == 9430
