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
    assert scan.check_one(w, get, put, KEY, NOW)[1] == "A$5,000 per person, down from A$5,479, sold by Shop."
    monkeypatch.setattr(scan, "open_fare", lambda *a: (None, "nobody selling the listed price"))
    fare, text = scan.check_one(w, get, put, KEY, NOW)
    assert fare is None and "nobody selling" in text and not fares.ranked(store["best_fares"], PREFS)
    assert "Only return trips" in scan.check_one(w, get, put, "DEL-FRA:2027-04-21:2027-10-04:", NOW)[1]


def test_saved_trip_alerts_once_per_drop():
    sent, pushed = {}, []
    agent = SimpleNamespace(_push=lambda *a: pushed.append(a))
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
