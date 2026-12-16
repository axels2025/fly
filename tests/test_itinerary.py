from fly import itinerary as it
from fly import notify
from fly.evaluate import Candidate, Journey


def seg(no, a, b, dep, arr, mins, plane, order):
    return {"FlightNumber": no, "OriginAirport": a, "DestinationAirport": b, "DepartsAt": dep + ":00Z",
            "ArrivesAt": arr + ":00Z", "Duration": mins, "AircraftName": plane, "Order": order}


# the real best outbound of 8 Dec 2026: Aeroplan MEL-PER-SIN-BKK, then Alaska (Oman Air) BKK-MCT-FRA two days later
AEROPLAN = {"TotalDuration": 1170, "MileageCost": 52500, "RemainingSeats": 2, "AvailabilitySegments": [
    seg("VA705", "MEL", "PER", "2027-05-02T21:45", "2027-05-02T23:40", 265, "Boeing 737 MAX 8", 0),
    seg("SQ224", "PER", "SIN", "2027-05-03T01:00", "2027-05-03T06:25", 325, "787  All", 1),
    seg("SQ710", "SIN", "BKK", "2027-05-03T12:55", "2027-05-03T14:15", 140, "787  All", 2)]}
ALASKA = {"TotalDuration": 1685, "MileageCost": 60000, "RemainingSeats": 2, "AvailabilitySegments": [
    seg("WY816", "BKK", "MCT", "2027-05-04T19:10", "2027-05-04T22:40", 390, "Boeing 787-9", 0),
    seg("WY117", "MCT", "FRA", "2027-05-05T11:30", "2027-05-05T18:15", 465, "Boeing 787-9", 1)]}


def plan():
    return it.build([it.from_seatsaero_trip(AEROPLAN), it.from_seatsaero_trip(ALASKA)])


def test_door_to_door_adds_booking_durations_and_the_self_transfer():
    p = plan()
    # 1170 + (4 May 19:10 - 3 May 14:15 = 1735) + 1685
    assert p.minutes == 1170 + 1735 + 1685
    assert [w["self_transfer"] for w in p.waits] == [False, False, True, False]


def test_warnings_flag_the_things_that_make_a_trip_hard():
    w = " | ".join(plan().warnings)
    assert "76 h door to door" in w
    assert "self-transfer in Bangkok, 1 night" in w
    assert "overnight wait in Muscat" in w           # 22:40 → 11:30
    assert "VA705 MEL→PER is a 737 MAX 8 for 4h25" in w
    assert "Singapore" in w                          # 6.5 h wait in Singapore


def test_render_lines_headline_and_table():
    p = plan()
    lines = it.lines(p)
    assert lines[0] == "2 May 21:45 MEL→PER 23:40 · VA705 · 737 MAX 8 · 4h25"
    assert any("🏨" in x and "Bangkok" in x for x in lines)
    assert it.headline(p).startswith("2 May 21:45 → 5 May 18:15 · 76 h · via Perth, Singapore (6h30), Bangkok (self-")
    assert "| 4 May | WY816 | Bangkok → Muscat |" in it.table(p)


def test_pick_prefers_a_workable_self_transfer():
    a = it.from_seatsaero_trip(AEROPLAN)
    early = it.from_seatsaero_trip({**ALASKA, "TotalDuration": 600, "AvailabilitySegments": [
        seg("WY800", "BKK", "MCT", "2027-05-03T15:00", "2027-05-03T18:00", 300, "Boeing 787-9", 0)]})
    p = it.pick([[a], [early, it.from_seatsaero_trip(ALASKA)]])
    assert p.flights[3]["no"] == "WY816"  # 45 min after landing is too tight, even though shorter


def test_journey_without_checked_flights_has_no_plan():
    c = Candidate("Aeroplan", "MEL-FRA", "2027-05-02", 100000, 20, 300, 2, "SQ")
    assert Journey("outbound", [c]).plan() is None
    c.options = [it.from_seatsaero_trip(AEROPLAN)]
    assert Journey("outbound", [c]).minutes == 1170


def test_comfort_order_only_reorders_near_ties():
    from fly.agent import comfort_order

    def j(price, opt):
        c = Candidate("X", "MEL-BKK", "2027-05-02", 1000, price, 0, 2, "", options=[opt] if opt else [])
        return Journey("outbound", [c])
    slow = it.from_seatsaero_trip(AEROPLAN)
    fast = {**slow, "minutes": 600}
    a, b, c = j(2900, slow), j(2950, fast), j(3500, fast)
    assert comfort_order([a, b, c]) == [b, a, c]  # 2950 is a near-tie and much faster; 3500 never jumps ahead


def test_telegram_collapses_details_and_plain_keeps_them():
    msg = "**Melbourne → Frankfurt** <x>\n" + notify.more(["line 1", "line 2"]) + "\nVerify."
    tg = notify.telegram_text("✈️ title", msg)[0]
    assert "<b>Melbourne → Frankfurt</b> &lt;x&gt;" in tg
    assert "<blockquote expandable>line 1\nline 2</blockquote>" in tg
    assert notify.plain(msg) == "Melbourne → Frankfurt <x>\n  line 1\n  line 2\nVerify."


def test_bonus_price_and_expired():
    from fly.agent import bonus_price, expired
    assert bonus_price({"base_price_aud_per_1000": 49.87}, 140) == 20.78
    assert bonus_price({}, 140) is None
    assert expired("2023-08-20") and not expired("2099-01-01") and not expired(None)


def test_onward_flight_before_landing_is_not_workable():
    late = it.from_seatsaero_trip({**ALASKA, "AvailabilitySegments": [
        seg("WY800", "BKK", "MCT", "2027-05-03T10:00", "2027-05-03T13:00", 300, "Boeing 787-9", 0)]})
    p = it.build([it.from_seatsaero_trip(AEROPLAN), late])
    assert not p.workable and p.minutes is None and "not a workable pair" in p.warnings[-2]


def test_airport_change_and_train_are_flagged():
    t = {"TotalDuration": 400, "AvailabilitySegments": [
        seg("LH1222", "FRA", "GVA", "2027-11-07T21:20", "2027-11-07T22:30", 70, "Airbus A319", 0),
        seg("LX9409", "ZHT", "ZRH", "2027-11-08T08:35", "2027-11-08T11:49", 194, "Train", 1)]}
    p = it.build([it.from_seatsaero_trip(t)])
    w = " | ".join(p.warnings)
    assert "change from Geneva (GVA) to Geneva station (ZHT)" in w and "LX9409 Geneva station→Zurich is a train" in w
    assert "⏱ 10h05 in Geneva (to Geneva station ZHT)" in it.lines(p)[1]


def test_short_flags_rank_what_matters_and_are_not_counts():
    f = it.flags(plan())
    assert f == "self-transfer Bangkok, overnight wait Muscat …"  # most important first; trip hours not repeated
    assert not f[0].isdigit()


def test_pct_text():
    from fly.sameflight import pct_text
    assert pct_text(2963, {"price_pp": 5923}, {}) == "50% off same flights"
    assert pct_text(2375, None, {"cash_business_benchmark_aud_pp": 4750}) == "≈50% off typical fare"
