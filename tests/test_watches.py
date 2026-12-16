import datetime as dt

from fly import watches as W

META = {"owner": "Mum", "from": "MEL", "to": "LHR, LGW", "trip": "return", "depart_from": "2027-06-01",
        "depart_to": "2027-06-30", "stay_min": 14, "stay_max": 21, "cabin": "Economy", "pax": 2,
        "max_price_aud_pp": 1800}


def test_parse_and_problems():
    w = W.parse("Mum London", META)
    assert w.origins == ["MEL"] and w.dests == ["LHR", "LGW"] and w.cabin == "economy" and w.pax == 2
    assert W.problems(w) == []
    bad = W.parse("x", {**META, "owner": "", "depart_to": "2027-05-01", "stay_max": 3})
    assert set(W.problems(bad)) == {"no owner", "depart_to is before depart_from", "stay_max is below stay_min"}


def test_window_clipped_to_horizon_and_today():
    w = W.parse("w", {**META, "depart_from": "2026-12-01", "depart_to": "2028-06-01"})
    lo, hi = W.window(w, dt.date(2026, 12, 16))
    assert lo == "2026-12-17" and hi == (dt.date(2026, 12, 16) + dt.timedelta(days=W.HORIZON_DAYS)).isoformat()
    assert W.window(W.parse("w", {**META, "depart_from": "2026-01-01", "depart_to": "2026-02-01"}),
                    dt.date(2026, 12, 16)) is None


def test_cash_params_and_best_cash_per_person():
    w = W.parse("w", META)
    p = W.cash_params(w, ("2027-06-01", "2027-06-30"))
    assert p["travel_class"] == "1" and p["adults"] == "2" and p["type"] == "1" and p["round_trip_days"] == "17"
    assert p["arrival_id"] == "LHR,LGW"
    rows = [{"outbound_date": "2027-06-03", "return_date": "2027-06-20", "price": 4000},
            {"outbound_date": "2027-06-05", "return_date": "2027-06-22", "price": 3200},
            {"outbound_date": "2027-06-07", "price": 100}]  # no return date: not a return fare
    assert W.best_cash(rows, w) == {"pp": 1600.0, "date": "2027-06-05", "back": "2027-06-22", "total": 3200}
    one = W.parse("w", {**META, "trip": "oneway"})
    assert W.cash_params(one, ("a", "b"))["type"] == "2"


def _item(src, date, o, d, letter, cost, seats):
    return {"Source": src, "Date": date, "Route": {"OriginAirport": o, "DestinationAirport": d},
            f"{letter}Available": True, f"{letter}MileageCost": cost, f"{letter}RemainingSeats": seats,
            f"{letter}Airlines": "QF"}


def test_award_cabin_seats_pricing_and_pairing():
    items = [_item("qantas", "2027-06-02", "MEL", "LHR", "Y", 50000, 2),
             _item("qantas", "2027-06-03", "MEL", "LHR", "Y", 40000, 1),  # one seat: too few for 2
             _item("unknownprog", "2027-06-04", "MEL", "LHR", "Y", 10000, 4),  # no price: dropped
             _item("qantas", "2027-06-05", "MEL", "LHR", "J", 90000, 2)]  # business, wrong cabin
    rows = W.award_rows(items, "economy", 2)
    assert [r["date"] for r in rows] == ["2027-06-02", "2027-06-04"]
    priced = W.price_award(rows, {"qantas": ("Qantas Frequent Flyer", 20.0)}, "economy")
    assert len(priced) == 1 and priced[0]["pp"] == 50000 / 1000 * 20 + W.TAX_ESTIMATE["economy"]
    back = W.price_award(W.award_rows([_item("qantas", "2027-06-18", "LHR", "MEL", "Y", 45000, 3),
                                       _item("qantas", "2027-06-10", "LHR", "MEL", "Y", 1000, 3)],  # 8 d: too short
                                      "economy", 2), {"qantas": ("Qantas Frequent Flyer", 20.0)}, "economy")
    best = W.best_award(priced, back, W.parse("w", META))
    assert best["stay"] == 16 and best["pp"] == 1250 + 1150
    assert "MEL→LHR 2027-06-02" in W.describe_award(best)


def test_due_cadence_and_alert_rule():
    now = dt.datetime(2027, 1, 10, 12)
    w = W.parse("w", {**META, "checked_award": "2027-01-09T12:00:00", "checked_cash": "2027-01-01T12:00:00"})
    assert W.due(w, now, cash_every=10) == []  # award 1 day ago (<2), cash 9 days ago (<10)
    assert W.due(w, now, cash_every=5) == ["cash"]
    assert W.cash_every_days(6, 2) == 10 and W.cash_every_days(30, 1) == W.MIN_CASH_EVERY_DAYS
    assert W.due(W.parse("w", {**META, "status": "paused"}), now, 1) == []
    assert W.should_alert(w, 1700) and not W.should_alert(w, 1900)
    seen = W.parse("w", {**META, "alerted_pp": 1700})
    assert not W.should_alert(seen, 1680) and W.should_alert(seen, 1600)


def test_watch_cash_cap():
    assert W.watch_cash_cap(250, 225) == 20 and W.watch_cash_cap(250, 250) == 0


def test_people_send_routes_to_admin_when_unlinked(monkeypatch):
    from fly import people
    calls = []
    monkeypatch.setattr(people.secrets, "has", lambda scope, key: key == "chat_id")
    monkeypatch.setattr(people.secrets, "get", lambda scope, key, required=True: "1")
    monkeypatch.setattr(people.notify, "send", lambda s, t, m, priority="normal": calls.append(("admin", t)))
    monkeypatch.setattr(people.notify, "telegram_send", lambda *a, **k: calls.append(("tg", a[0])))
    folks = {"Alex": people.Person("Alex", role="admin"), "Mum": people.Person("Mum")}
    people._PRIMARY[:] = ["Alex"]
    note = people.send(None, folks, "Mum", "deal", "msg")
    assert note == "Mum not reachable yet → admins" and calls == [("admin", "(for Mum, not linked yet) deal")]


def test_telegram_conversation_builds_a_watch():
    from fly import telegram_bot as T
    today = dt.date(2026, 12, 16)
    st, msg, _, _ = T.step(None, "/new", today)
    for text, expect in [("mel", "Where to"), ("LHR, lgw", "Return or one way"), ("Return", "When could you leave"),
                         ("june", "How long"), ("14-21", "Which cabin"), ("Premium economy", "How many"),
                         ("2", "per person"), ("$1,800", "Save this search")]:
        st, msg, _, meta = T.step(st, text, today)
        assert expect in msg and meta is None
    assert "MEL → LHR/LGW, return, leave 2027-06-01 to 2027-06-30, stay 14–21 days, premium economy, 2 travellers" in msg
    st, msg, _, meta = T.step(st, "yes", today)
    assert st is None and meta["cabin"] == "premium" and meta["max_price_aud_pp"] == 1800 and meta["to"] == ["LHR", "LGW"]
    assert W.problems(W.parse("x", {**meta, "owner": "Mum"})) == []


def test_telegram_conversation_reprompts_and_skips_stay_for_one_way():
    from fly import telegram_bot as T
    today = dt.date(2026, 12, 16)
    st = {"step": "from", "m": {}}
    st, msg, _, _ = T.step(st, "Melbourne", today)
    assert st["step"] == "from" and "3-letter" in msg
    st = {"step": "trip", "m": {"from": ["MEL"], "to": ["SIN"]}}
    st, _, _, _ = T.step(st, "One way", today)
    st, msg, _, _ = T.step(st, "2025-01-01", today)  # past
    assert st["step"] == "dates" and "future" in msg
    st, msg, _, _ = T.step(st, "2027-03-01 to 2027-03-10", today)
    assert st["step"] == "cabin"  # no stay question for one way
    assert T.step(st, "/cancel", today)[0] is None
    assert T.parse_dates("march", today) == ("2027-03-01", "2027-03-31")
