import datetime as dt
import tomllib
from dataclasses import asdict, replace
from unittest.mock import Mock

import pytest

from fly import (
    board,
    cash,
    funding,
    market,
    sales,
    sameflight,
    schedule,
    serpapi,
    verify,
)
from fly.agent import Agent
from fly.cashfare import Fare, assess
from fly.config import ROOT, Settings
from fly.evaluate import Candidate, Journey
from fly.market import Ticket

TODAY = str(dt.date.today())
NOW = dt.datetime.now().isoformat()
AU = {"MEL": 0, "SYD": 100}
EU = {"FRA": 0, "CDG": 0, "AMS": 0, "MAD": 380}
PREFS = {
    "out_window": ("2027-04-05", "2027-04-30"),
    "back_window": ("2027-09-15", "2027-09-30"),
    "min_stay": 150,
    "max_stay": 180,
    "positioning": {**AU, **EU},
}
CFG = tomllib.loads((ROOT / "config" / "settings.toml").read_text())["trip"]  # not this Mac's own settings
RULES = {
    "green_return_max_aud_pp": 5000,
    "notify_max_aud_pp": 2500,
    "urgent_max_aud_pp": 2500,
    "high_max_aud_pp": 2500,
    "digest_max_aud_pp": 4000,
    "au_airports": AU,
    "europe_airports": EU,
    "cash_business_benchmark_aud_pp": 4750,
}
OUT = Ticket("MEL", "FRA", "2027-04-10T17:00", "2027-04-11T07:00", 2800, "https://example.org", NOW, "AA1")
BACK = Ticket(
    "FRA", "MEL", "2027-09-20T11:00", "2027-09-21T10:00", 100, "https://example.org", NOW, "AA2", "Air", 100000, 20
)
ACCOUNT = {"id": "a", "eligible": True, "can_book_two": True, "balance": 200000, "value_per_1000": 20}
PAIR = {"outbound_date": "2027-04-10", "return_date": "2027-09-20"}
RT = {"kind": "rt", "route": "MEL-FRA"}


def trips(tickets, accounts=None):
    return [x for x in market.compare(tickets, PREFS, accounts or {}, AU, EU, TODAY) if x.stay]


def response(back=False, price=9500, cabin="Business Class", origin=None):
    dep, arr = (BACK.dep, BACK.arr) if back else (OUT.dep, OUT.arr)
    return {
        "best_flights": [
            {
                "price": price,
                "departure_token": "choose",
                "flights": [
                    {
                        "departure_airport": {"time": dep, "id": origin or ("FRA" if back else "MEL")},
                        "arrival_airport": {"time": arr, "id": "MEL" if back else "FRA"},
                        "airline": "Air",
                        "flight_number": "AA 2" if back else "AA 1",
                        "travel_class": cabin,
                        "duration": 900,
                    }
                ],
            }
        ]
    }


@pytest.fixture
def agent(tmp_path, monkeypatch):
    from fly import agent as module

    for obj in (module, cash, serpapi):
        monkeypatch.setattr(obj, "STATE", tmp_path)
    monkeypatch.setattr(serpapi, "USAGE", tmp_path / "serpapi_usage.json")
    monkeypatch.setattr(serpapi, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(cash, "OBS", tmp_path / "fares.jsonl")
    a = Agent(
        Settings({"trip": CFG, "vault": {"path": str(tmp_path)}, "notify": {"providers": ["ntfy"]}}, tmp_path)
    )
    monkeypatch.setattr(a, "rules", lambda: RULES)
    monkeypatch.setattr(
        a, "goals", lambda: [{"outbound_window": PREFS["out_window"]}, {"return_window": PREFS["back_window"]}]
    )
    monkeypatch.setattr(a, "_push", Mock())
    return a


def test_rotation_is_complete_and_prioritised():
    tasks = list(schedule.rotation(PREFS, CFG, 42))
    grid = [x for pool, x in tasks if pool == "grid"]
    assert len(grid) == 87 and grid[0]["days"] == 163
    assert (
        sum((dt.date.fromisoformat(x["window"][1]) - dt.date.fromisoformat(x["window"][0])).days + 1 for x in grid)
        == 338 * 3
    )
    assert len({schedule.key(x) for x in grid}) == 87
    assert schedule.window(("2027-09-15", "2027-11-16"), "2027-09") == PREFS["back_window"]


def test_empty_does_not_advance_priced_and_backoff():
    h = {}
    t = dt.datetime(2026, 12, 15, 9)
    item = {"kind": "back", "route": "FRA-MEL"}
    schedule.record(h, item, [PAIR], t)
    schedule.record(h, item, [], t + dt.timedelta(hours=3))
    schedule.record(h, item, [], t + dt.timedelta(hours=10), "Timeout")
    assert h["back:FRA-MEL"]["priced"] == t.isoformat()
    assert list(schedule.warnings(h, t + dt.timedelta(hours=11)))
    schedule.record(h, item, [PAIR], t + dt.timedelta(hours=12))
    assert not list(schedule.warnings(h, t + dt.timedelta(hours=12)))


def test_inbound_not_compared_to_april(agent):
    f = Fare(
        "oneway",
        "FRA",
        "MEL",
        "2027-09-20",
        None,
        4850,
        2,
        direction="back",
        verified=True,
        segments=[{"cabin": "business", "minutes": 900}],
    )
    assert not assess(f, RULES, PREFS).flags
    w = cash.CashWatcher(agent)
    w._search = Mock(
        return_value={
            "prices": [{"outbound_date": "2027-09-20", "price": 4850}, {"outbound_date": "2027-10-01", "price": 1}]
        }
    )
    assert len(w.calendar({"route": "FRA-MEL", "kind": "back"})) == 1
    assert w._search.call_args.args[0]["date_range_end"] == "2027-09-30"


@pytest.mark.parametrize(
    "bad", [{}, response(True, cabin="Economy"), response(True, cabin=None), response(True, origin="AMS")]
)
def test_missing_or_wrong_inbound_never_qualifies(bad):
    assert verify.search(Mock(side_effect=[response(), bad]), RT, PAIR, PREFS) is None


def test_return_verified_total_is_selected_fare_and_actual_stay():
    search = Mock(side_effect=[response(), response(True, 9900)])
    f = verify.search(search, RT, PAIR, PREFS)
    assert search.call_args.args[0]["departure_token"] == "choose"
    assert all(x.args[0]["adults"] == "2" and x.kwargs["fresh"] for x in search.call_args_list)
    assert f.total_aud == 9900 and len(f.segments) == 2 and f.verified
    assert assess(f, RULES, PREFS).stay == 162
    assert trips(market.cash_tickets([asdict(f)], 24))[0].total == 9900
    assert not list(market.cash_tickets([{**asdict(f), "observed_at": "2015-01-01"}], 24))


def test_openjaw_is_not_split():
    search = Mock(side_effect=[response(), response(True, origin="AMS")])
    f = verify.search(search, {**RT, "kind": "jaw", "jaw": "AMS"}, PAIR, PREFS)
    assert search.call_args.args[0]["type"] == "3"
    rows = list(market.cash_tickets([asdict(f)], 24))
    assert len(trips([*rows, BACK])) == 1
    assert trips(rows)[0].total == 9500


def test_fallback_calendar_price_never_carried_into_verification(agent):
    w = cash.CashWatcher(agent)
    jobs = w.followup(
        RT, [{**PAIR, "price": 6000}, {"outbound_date": "2027-04-12", "return_date": "2027-09-22", "price": 7800}]
    )
    assert jobs[0]["fallback"]["verify"]["outbound_date"] == "2027-04-12"
    w._search = Mock(side_effect=[response(), response(True, 10400)])
    assert w.verify(RT, PAIR)
    assert next(iter(cash._state("cash_verified", {}).values()))["total_aud"] == 10400
    assert not cash._state("cash_best", {})["rt:MEL-FRA"]["verified"]


def test_deals_uses_both_ranges(agent):
    w = cash.CashWatcher(agent)
    w._search = Mock(
        return_value={
            "deals": [{**PAIR, "price": 8800, "departure_airport_code": "MEL", "arrival_airport_code": "FRA"}]
        }
    )
    assert w.deals({"route": "MEL,SYD"})[0]["route"] == "MEL-FRA"
    params = w._search.call_args.args[0]
    assert params["type"] == "1" and params["return_date"] == "2027-09-15,2027-09-30"


def test_short_sale_expired_and_wrong_dates(agent):
    for title in [
        "MEL–CDG $4,599 return in Business",
        "Fly together to Europe Business Class companion sale",
        "Europe Business Class AUD 4,599",
    ]:
        assert cash.prefilter(title, "", "Airfares")
    for bad in [
        {"max_stay_days": 90},
        {"sale_ends": "2020-01-01"},
        {"complete_by": "2027-08-22"},
        {"travel_from": "2027-05-01"},
        {"return_date": "2027-10-01"},
    ]:
        assert not sales.applicable({"trip": "return", **bad}, PREFS, TODAY)
    w = cash.CashWatcher(agent)
    item = {**RT, "claim": {"travel_from": "2027-04-15", "travel_to": "2027-04-15", "return_date": "2027-09-20"}}
    assert w.prepare(item) and item["window"] == ("2027-04-15", "2027-04-15")


def test_household_price_once_and_break_even():
    r = trips([OUT, BACK], {"Air": [ACCOUNT]})[0]
    assert r.valid and r.cash == 5800 and r.value == 4000 and r.total == 9800 and r.stay == 162
    assert "21.00/1,000" in " ".join(r.notes)
    assert not trips([replace(OUT, program="Air", points=100000, rate=20), BACK], {"Air": [ACCOUNT]})[0].valid
    assert not trips([OUT, BACK])[0].valid
    assert trips([OUT, replace(BACK, program="", points=0, cash=2150)])[0].total == 9900


def test_real_arrival_and_no_split_via_asia():
    late = replace(OUT, arr="2027-04-25T08:00")
    assert not trips([late, BACK])
    hub = replace(OUT, dest="KUL", cash=700)
    onward = replace(OUT, origin="KUL", dep="2027-04-11T11:00", arr="2027-04-12T08:00", cash=1600)
    assert not trips([hub, onward, BACK], {"Air": [ACCOUNT]})  # two bookings one way are never a trip


def test_velocity_tiers_expiry_and_cap():
    assert funding.effective(23.4, discount=40) == pytest.approx(14.04)
    assert funding.effective(23.4, bonus=40) == pytest.approx(16.7142857)
    tier = {
        "min": 250000,
        "max": 250000,
        "step": 1000,
        "until": TODAY,
        "per_1000": 23.4,
        "discount": 40,
        "source": "https://example.org",
    }
    account = {**ACCOUNT, "balance": 0, "cap_tx": 250000, "cap_year": 250000, "tiers": [tier]}
    result = funding.fund("Velocity", 239000, [account], 14, TODAY)
    assert result.valid and result.cash == 3510 and "11,000" in result.detail
    for bad in [
        {"bought": 20000},
        {"eligible": False},
        {"balance": None},
        {"tiers": [{**tier, "until": "2000-01-01"}]},
    ]:
        assert not funding.fund("Velocity", 239000, [{**account, **bad}], 14, TODAY).valid


def test_transfer_blocks_pooling_and_fees():
    hotel = {**ACCOUNT, "name": "hotel", "ratio": 0.5, "block": 10000, "transfer_fee": 50}
    result = funding.fund("Air", 96000, [hotel], 14, TODAY)
    assert result.cash == 50 and result.value == 4000
    assert not funding.fund("Air", 190000, [hotel, {**hotel, "balance": 180000}], 14, TODAY).valid
    assert funding.fund(
        "Air", 190000, [{**hotel, "pool": True}, {**hotel, "balance": 180000, "pool": True}], 14, TODAY
    ).valid


def test_confirmed_upgrade_only():
    q = {
        "type": "upgrade",
        "confirmed": True,
        "business_all_long_legs": True,
        "pax": 2,
        "source": OUT.source,
        "until": TODAY,
        "observed": NOW,
        "total_aud": 9300,
        "origin": "MEL",
        "dest": "FRA",
        "dep": OUT.dep,
        "arr": OUT.arr,
        "back": BACK.dep[:10],
        "flights": "AA1 AA2",
        "max_stay_days": 180,
    }
    assert not list(market.manual_tickets([q], 24, TODAY))
    assert trips(market.manual_tickets([{**q, "upgrade_confirmed_for_two": True}], 24, TODAY))[0].total == 9300


def test_option_tax_binding_and_expiry(agent, monkeypatch):
    from fly import agent as module

    stamp = dt.datetime.now(dt.UTC).isoformat()
    leg = Candidate("Air", "FRA-DXB", "2027-10-22", 37500, 20, None, 2, "XX", "id", updated=stamp)

    def trip(n, tax, mins):
        return {
            "Cabin": "business",
            "RemainingSeats": 2,
            "MileageCost": 37500,
            "TotalTaxes": tax,
            "TaxesCurrency": "USD",
            "TotalDuration": mins,
            "AvailabilitySegments": [
                {
                    "FlightNumber": n,
                    "OriginAirport": "FRA",
                    "DestinationAirport": "DXB",
                    "DepartsAt": "2027-10-22T01:00",
                    "ArrivesAt": "2027-10-22T18:00",
                }
            ],
        }

    get = Mock(return_value={"data": [trip("FAST", 47418, 630), trip("SLOW", 23780, 940)]})
    monkeypatch.setattr(module.seatsaero, "trips", get)
    monkeypatch.setattr(module.fx, "to_aud", lambda n, c: n)
    j = Journey("return", [leg])
    agent._apply_real_taxes([j])
    agent._apply_real_taxes([j])
    assert get.call_count == 1 and leg.taxes_aud_pp == 237.8 and j.plan().start["no"] == "SLOW"
    details = cash._state("trip_detail_cache", {})
    rows = list(market.award_tickets([leg], details, 24, dt.datetime.now()))
    assert [(x.flights, x.cash) for x in rows] == [("FAST", 474.18), ("SLOW", 237.8)]
    leg.updated = "2025-01-01"
    assert not list(market.award_tickets([leg], details, 24, dt.datetime.now()))
    agent._apply_real_taxes([j])
    assert get.call_count == 1  # stale source stays in the estimates note
    bad = {k: {**v, "options": [{**o, "flights": [o["flights"][0], {**o["flights"][0], "dep": "2027-10-23T03:45"}]} for o in v["options"]]}
           for k, v in cash._state("trip_detail_cache", {}).items()}
    cash._set_state("trip_detail_cache", bad)
    agent._apply_real_taxes([j])
    assert get.call_count == 1 and "earlier look" in leg.blocked and not j.workable  # last seen breaking the stop rule
    leg.updated = dt.datetime.now(dt.UTC).isoformat()
    agent._apply_real_taxes([j])
    assert get.call_count == 2 and not leg.blocked and j.workable


def test_full_replay_and_dry_run_failed_delivery_retry(agent):
    w = cash.CashWatcher(agent)
    w._search = Mock(side_effect=[response(), response(True, 9900)])
    w.verify(RT, PAIR)
    assert "9,900" in board.publish(agent, offline=True)
    agent.dry_run = True
    board.publish(agent)
    assert not agent._push.called and not cash._state("trip_alerts", {})
    agent.dry_run = False
    agent._push.side_effect = RuntimeError("network")
    with pytest.raises(RuntimeError):
        board.publish(agent)
    assert not cash._state("trip_alerts", {})
    agent._push.side_effect = None
    board.publish(agent)
    board.publish(agent)
    assert agent._push.call_count == 2


def test_cash_only_watch_digest(agent):
    w = cash.CashWatcher(agent)
    w._search = Mock(side_effect=[response(), response(True, 11200)])
    w.verify(RT, PAIR)
    board.publish(agent)
    assert not agent._push.called
    agent.daily_digest(force=True)
    assert "11,200" in agent._push.call_args.args[1]
    agent.daily_digest(force=True)  # unchanged watch: no second message
    assert agent._push.call_count == 1


def test_exact_match_requires_two_and_numbers():
    f = verify.search(Mock(side_effect=[response(), response(True)]), RT, PAIR, PREFS)
    plans = [Mock(ground_pp=0), Mock(ground_pp=0)]
    for j, s in zip(plans, f.segments):
        j.plan.return_value.flights = [{**s, "no": s["flight"]}]
    assert sameflight.exact([asdict(f)], plans, 24)["price_pp"] == 4750
    assert not sameflight.exact([{**asdict(f), "pax": 1}], plans, 24)
    plans[1].plan.return_value.flights[0]["no"] = "AA3"
    assert not sameflight.exact([asdict(f)], plans, 24)


def test_monthly_schedule_simulation():
    h = {}
    counts = {}
    for day in range(1, 32):
        now = dt.datetime(2026, 12, day)
        for _ in range(9):
            tasks = schedule.due(PREFS, CFG, h, counts, 225, now)
            if not tasks:
                break
            t = tasks[0]
            k = t["pool"]
            counts[k] = counts.get(k, 0) + (2 if t["kind"] == "jaw" else 1)
            schedule.record(h, t, [PAIR], now)
    assert counts["grid"] == 87 and counts["one"] == 48 and counts["deals"] == 31
    assert sum(counts.values()) <= 178
    assert len([k for k in h if k.startswith("rt:") and len(k.split(":")) == 3]) == 87


def test_budget_holds_incomplete_return(agent, monkeypatch):
    agent.dry_run = True
    w = cash.CashWatcher(agent)
    monkeypatch.setattr(w, "budget_ok", lambda: True)
    monkeypatch.setattr(w, "caps", lambda: {"run_cap": 1, "monthly_cap": 225, "daily_cap": 8})
    w._search = Mock()
    cash._set_state("cash_queue", [{**RT, "verify": PAIR}])
    w.run()
    assert not w._search.called and cash._state("cash_queue", [])


def test_run_recovery_and_repricing(agent, monkeypatch):
    agent.dry_run = True
    w = cash.CashWatcher(agent)
    monkeypatch.setattr(w, "budget_ok", lambda: True)
    monkeypatch.setattr(w, "caps", lambda: {"run_cap": 5, "monthly_cap": 225, "daily_cap": 8})
    monkeypatch.setattr(serpapi.secrets, "get", lambda *args: "dummy")
    monkeypatch.setattr(schedule, "due", lambda *args: [])
    cash._set_state("cash_queue", [{**RT, "days": 163}])
    second = {"outbound_date": "2027-04-12", "return_date": "2027-09-22"}
    out = response()
    out["best_flights"][0]["flights"][0]["departure_airport"]["time"] = "2027-04-12T21:30"
    out["best_flights"][0]["flights"][0]["arrival_airport"]["time"] = "2027-04-13T10:30"
    back = response(True, 9950)
    back["best_flights"][0]["flights"][0]["departure_airport"]["time"] = "2027-09-22T19:30"
    back["best_flights"][0]["flights"][0]["arrival_airport"]["time"] = "2027-09-23T18:30"
    live = Mock(
        side_effect=[
            {"prices": [{**PAIR, "price": 9000}, {**second, "price": 9500}]},
            response(),
            response(True, cabin="Economy"),
            out,
            back,
        ]
    )
    monkeypatch.setattr(serpapi, "_get", live)
    w.run()
    assert serpapi.usage()["used"] == 5
    assert live.call_args.args[1]["no_cache"] == "true"
    assert not cash._state("cash_queue", [])
    assert "9,950" in board.publish(agent, offline=True)


def test_source_failure_retains_job(agent, monkeypatch):
    w = cash.CashWatcher(agent)
    agent.dry_run = True
    monkeypatch.setattr(w, "budget_ok", lambda: True)
    monkeypatch.setattr(schedule, "due", lambda *args: [])
    w._search = Mock(side_effect=TimeoutError())
    cash._set_state("cash_queue", [{"kind": "back", "route": "FRA-MEL"}])
    w.run()
    assert cash._state("cash_queue", [])[0]["tries"] == 1
    assert "priced" not in cash._state("cash_health", {})["back:FRA-MEL"]


def test_manual_source_lead_and_retry(agent, monkeypatch):
    w = cash.CashWatcher(agent)
    monkeypatch.setattr(sales, "PAGES", {"Example": "https://example.org"})
    monkeypatch.setattr(cash, "FEEDS", {})
    monkeypatch.setattr(cash, "page_text", lambda *args: "Europe business fare " * 20)
    deal = {
        "origins": ["MEL"],
        "destinations": ["FRA"],
        "cabin": "business",
        "trip": "return",
        "price_aud": 5800,
        "price_basis": "per_person",
    }
    mock = Mock(side_effect=[RuntimeError(), {"deals": [deal]}])
    monkeypatch.setattr(sales.llm, "chat_json", mock)
    assert w.poll_feeds() == 0 and w.poll_feeds() == 1 and w.poll_feeds() == 0
    assert len(cash._state("cash_queue", [])) == 1
    # An advert only triggers a real search: its price is never shown or sent.
    text = board.publish(agent)
    w.write_note()
    note = (agent.v.root / "Cash Fares" / "Cash Fares Latest.md").read_text()
    assert "Advertised" not in text + note and "5,800" not in text + note and "5800" not in note
    assert not cash._state("trip_watch", {})["lines"]
    agent.daily_digest(force=True)
    assert not agent._push.called


def test_partial_channel_retry(agent, monkeypatch):
    from fly import notify

    agent.s.raw["notify"]["providers"] = ["ntfy", "telegram"]
    send = Mock(side_effect=[["telegram: unavailable"], []])
    monkeypatch.setattr(notify, "send", send)
    Agent._push(agent, "trip", "message", "low")
    assert send.call_count == 2
    assert send.call_args.args[0].notify["providers"] == ["telegram"]


def test_manual_linked_account_cannot_be_reused(agent):
    agent.s.raw["funding"] = {"Air": [ACCOUNT], "Another": [ACCOUNT]}
    with pytest.raises(ValueError, match="more than once"):
        board.publish(agent)


def test_nested_returns_via_asia_are_not_trips():
    outer = replace(OUT, dest="KUL", cash=1800, back="2027-09-25", back_dep="2027-09-25T12:00")
    inner = replace(OUT, origin="KUL", dep="2027-04-12T10:00", arr="2027-04-13T09:00", cash=2000, back="2027-09-22",
                    back_arr="2027-09-23T10:00")
    assert not trips([outer, inner])


def test_asia_routes_are_never_searched(agent):
    w = cash.CashWatcher(agent)
    assert w.one_ticket("MEL-FRA") and w.one_ticket("FRA-MEL")
    assert not w.one_ticket("KUL-FRA") and not w.one_ticket("MEL-KUL")
    for _, task in schedule.rotation(PREFS, CFG, 42):
        assert not {"KUL", "SIN", "BKK", "HAN"} & set(task["route"].replace(",", "-").split("-"))


def test_scheduled_cycle_isolated_without_planner(agent, monkeypatch, tmp_path):
    from fly import dashboard, notify, secrets

    build = dashboard.build
    monkeypatch.setattr(dashboard, "STATE", tmp_path)
    monkeypatch.setattr(dashboard, "build", lambda a: build(a, tmp_path / "index.html"))

    # Exercise the dry-run guard even when the daily or weekly digest is due.
    monkeypatch.setattr(agent, "_push", Agent._push.__get__(agent))
    monkeypatch.setattr(notify, "send", Mock())
    agent.dry_run = True
    monkeypatch.setattr(secrets, "has", lambda scope, key: scope == "serpapi")
    monkeypatch.setattr(cash.CashWatcher, "budget_ok", lambda self: True)
    monkeypatch.setattr(agent, "plan", Mock(side_effect=TimeoutError()))
    monkeypatch.setattr(schedule, "due", lambda *args: [])
    monkeypatch.setattr(serpapi.secrets, "get", lambda *args: "dummy")
    monkeypatch.setattr(serpapi, "_get", Mock(side_effect=[response(), response(True, 9400)]))
    cash._set_state("cash_queue", [{**RT, "verify": PAIR}])
    result = agent.run()
    assert "ERROR" not in result
    assert "Planner unavailable" in result
    assert "9,400" in (agent.v.root / "Trip comparison.md").read_text()
    assert cash._state("heartbeat", {}).get("last_run")
    notify.send.assert_not_called()
    assert not cash._state("trip_alerts", {})
    assert not (agent.v.root / "run.lock").exists()


def test_user_config_examples_are_inactive():
    import tomllib

    from fly.config import ROOT

    examples = tomllib.loads((ROOT / "config" / "trip-examples.toml").read_text())
    assert not any(a["eligible"] for accounts in examples["funding"].values() for a in accounts)
    assert not list(market.manual_tickets(examples["quotes"], 24, TODAY))


def test_award_sweep_separates_september_and_unknown_seats(agent, monkeypatch):
    from fly import seatsaero, secrets

    agent.dry_run = True
    monkeypatch.setattr(secrets, "has", lambda *args: True)
    monkeypatch.setattr(seatsaero, "CACHE_DIR", agent.v.root / "snapshots")
    search = Mock(return_value=[])
    monkeypatch.setattr(seatsaero, "cached_search", search)
    monkeypatch.setattr(
        agent,
        "goals",
        lambda: [
            {"outbound_window": ["2027-04-05", "2027-05-10"]},
            {"return_window": ["2027-09-15", "2027-11-16"]},
        ],
    )
    assert "0 legs" in agent.award_sweep()
    assert [x.args[2:] for x in search.call_args_list] == [
        ("2027-04-05", "2027-04-30"),
        ("2027-05-01", "2027-05-10"),
        ("2027-09-15", "2027-09-30"),
        ("2027-10-01", "2027-10-31"),
        ("2027-11-01", "2027-11-16"),
    ]
    unknown = []
    result = seatsaero.business_with_seats(
        [
            {
                "JAvailable": True,
                "JRemainingSeats": 0,
                "Source": "air",
                "Date": "2027-04-05",
                "Route": {"OriginAirport": "MEL", "DestinationAirport": "FRA"},
            }
        ],
        unknown=unknown,
    )
    assert not result and unknown[0]["route"] == "MEL-FRA"


def test_material_drop_and_card_offer_filter(agent):
    assert not cash.prefilter("Europe business class $4,500 credit-card offer", "", "Airfares")
    w = cash.CashWatcher(agent)
    w.followup(RT, [{**PAIR, "price": 18000}])
    jobs = w.followup(RT, [{**PAIR, "price": 13200}])
    assert jobs and cash._state("cash_best", {})["rt:MEL-FRA"]["drop"]
    board.publish(agent)
    assert any("Price drop" in line for line in cash._state("trip_watch", {})["lines"])


def test_undated_promo_and_confirmed_through_award(agent):
    assert agent.price_aud_per_1000({"base_price_aud_per_1000": 25, "buy_price_aud_per_1000": 14}) == 25
    q = {
        "type": "stopover",
        "confirmed": True,
        "business_all_long_legs": True,
        "pax": 2,
        "source": OUT.source,
        "until": TODAY,
        "observed": NOW,
        "total_aud": 300,
        "origin": "MEL",
        "dest": "FRA",
        "dep": OUT.dep,
        "arr": OUT.arr,
        "flights": "AA1 AA2",
        "program": "Air",
        "points_pp": 100000,
        "rate": 20,
    }
    rows = list(market.manual_tickets([q], 24, TODAY))
    result = trips([*rows, replace(BACK, program="", points=0, cash=2700)], {"Air": [ACCOUNT]})[0]
    assert result.valid and result.total == 9700


def test_source_rotation_keeps_failed_pages_due_without_starving_others(agent, monkeypatch):
    sources = {str(i): (None, {"url": "https://example.org"}) for i in range(7)}
    sources.update({
        "login": (None, {"login_required": True}),
        "missing": (None, {}),
        "manual": (None, {"kind": "award_availability"}),
        "Seats.aero award search": (None, {"kind": "award_availability", "login_required": True}),
        "fees guide": (None, {"url": "https://example.org", "last_checked": dt.date.today() - dt.timedelta(days=2)}),
    })
    monkeypatch.setattr(agent, "sources", lambda: sources)
    check = Mock(side_effect=TimeoutError())
    monkeypatch.setattr(agent, "check_source", check)
    agent.check_due_pages()
    due, manual = agent.source_schedule()
    assert set(manual) == {"missing", "manual", "login"}
    assert check.call_count == 6
    assert due[:2] == ["6", "Seats.aero award search"]
    assert "0" in due and "fees guide" not in due


def test_cached_empty_and_sale_alternate(agent, monkeypatch):
    agent.dry_run = True
    w = cash.CashWatcher(agent)
    monkeypatch.setattr(w, "budget_ok", lambda: True)
    monkeypatch.setattr(schedule, "due", lambda *args: [])
    monkeypatch.setattr(serpapi.secrets, "get", lambda *args: "dummy")
    live = Mock(return_value={"error": "Google hasn't returned any results"})
    monkeypatch.setattr(serpapi, "_get", live)
    for _ in range(2):
        cash._set_state("cash_queue", [{**RT, "claim": {"max_stay_days": 163}}])
        w.run()
    assert [x.args[1]["round_trip_days"] for x in live.call_args_list] == ["163", "162"]
    health = cash._state("cash_health", {})
    assert len(health) == 2 and all(v["failures"] == 1 for v in health.values())
    assert not cash._state("cash_queue", [])


def test_empty_is_not_a_provider_error():
    from fly.dashboard import cash_status

    rows = {"<route>": {"status": "empty", "failures": 2}}
    assert not list(schedule.warnings(rows, dt.datetime.now()))
    html = cash_status(rows)
    assert "without a matching fare" in html and "&lt;route&gt;" in html and "warning" not in html
    assert "warning" in cash_status({"other": {"status": "TimeoutError"}})


def test_http2_fallback(monkeypatch):
    from playwright.sync_api import Error

    from fly import web

    read = Mock(side_effect=[Error("net::ERR_HTTP2_PROTOCOL_ERROR"), "offers"])
    monkeypatch.setattr(web, "_read_page", read)
    assert web.page_text("https://example.org") == "offers"
    assert read.call_args.args[-1] == ["--disable-http2"]
