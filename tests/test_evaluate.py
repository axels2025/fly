from fly.evaluate import Candidate, band, saving_pct

RULES = {"urgent_max_aud_pp": 2000, "high_max_aud_pp": 2500, "notify_max_aud_pp": 3000,
         "digest_max_aud_pp": 4000, "cash_business_benchmark_aud_pp": 6500}


def test_bands():
    assert band(1900, RULES) == "urgent"
    assert band(2400, RULES) == "high"
    assert band(3000, RULES) == "normal"
    assert band(3500, RULES) == "digest"
    assert band(4500, RULES) is None


def test_candidate_cost():
    c = Candidate("Velocity", "BNE-SIN", "2027-04-10", 100_000, 20.0, 250.0, 2, "SQ")
    assert c.total_pp == 2250.0
    assert round(saving_pct(c.total_pp, RULES)) == 65
    unknown_tax = Candidate("X", "A-B", "d", 100_000, 20.0, None, 2, "")
    assert unknown_tax.total_pp == 2600.0


def test_journeys_are_single_bookings():
    from fly.evaluate import build_journeys
    legs = [Candidate("Aeroplan", "MEL-SIN", "2027-04-10", 52500, 20, 150, 2, "SQ"),
            Candidate("KrisFlyer", "SIN-AMS", "2027-04-13", 80000, 20, 200, 2, "SQ"),
            Candidate("Qatar", "BNE-CDG", "2027-04-12", 120000, 20, 500, 2, "QR")]
    js = build_journeys(legs, {"MEL", "BNE"}, {"AMS", "CDG"}, "outbound")
    assert [[leg.route for leg in j.legs] for j in js] == [["BNE-CDG"]]


def test_unknown_tax_uses_program_typical_then_600():
    c = Candidate("A", "MEL-CDG", "2027-04-10", 100000, 20, None, 2, "")
    assert c.total_pp == 2600
    c.tax_guess = 900
    assert c.total_pp == 2900
    c.taxes_aud_pp = 0
    assert c.total_pp == 2000


def test_funding_plan_caps_and_accounts():
    from fly.evaluate import Journey, funding_plan
    j = Journey("outbound", [Candidate("LifeMiles", "MEL-SIN", "2027-04-10", 60000, 20, 100, 2, ""),
                             Candidate("LifeMiles", "SIN-AMS", "2027-04-12", 70000, 20, 100, 2, "")])
    f = funding_plan(j, {"LifeMiles": {"cap_year": 100_000, "balance": 20_000}})[0]
    assert f.need == 260_000 and f.have == 20_000
    assert f.buyable_now == 200_000 and f.shortfall == 40_000
    assert funding_plan(j, {})[0].buyable_now is None


def test_ground_costs_added_and_unlisted_airports_dropped():
    from fly.evaluate import build_journeys
    legs = [Candidate("A", "MEL-IST", "2027-04-10", 100000, 20, 200, 2, ""),
            Candidate("B", "MEL-DUS", "2027-04-10", 110000, 20, 200, 2, ""),
            Candidate("C", "MEL-OPO", "2027-04-10", 50000, 20, 200, 2, "")]
    js = build_journeys(legs, {"MEL"}, {"IST", "DUS", "OPO"}, "outbound", ground={"IST": 500, "DUS": 0, "MEL": 0})
    assert [j.europe_airport for j in js] == ["DUS", "IST"]  # IST 2000+200+500 > DUS 2200+200; OPO not listed
    assert js[1].total_pp == 2700 and "IST" in js[1].describe()


def test_pair_trips_stay_rule_and_bargain_stretch():
    from fly.evaluate import Journey, pair_trips
    out = Journey("outbound", [Candidate("A", "MEL-FRA", "2027-04-10", 100000, 20, 200, 2, "")])
    ok = Journey("return", [Candidate("A", "FRA-MEL", "2027-10-05", 100000, 20, 200, 2, "")])          # 178 d
    stretch_cheap = Journey("return", [Candidate("B", "AMS-MEL", "2027-10-14", 50000, 20, 200, 2, "")])  # 187 d
    stretch_dear = Journey("return", [Candidate("C", "CDG-MEL", "2027-10-14", 120000, 20, 200, 2, "")])
    too_long = Journey("return", [Candidate("D", "MUC-MEL", "2027-10-25", 10000, 20, 200, 2, "")])     # 198 d
    ps = pair_trips([out], [ok, stretch_cheap, stretch_dear, too_long], 150, 180, 190, 2500)
    assert [(p.back.start, p.stay_days, p.bargain_stretch) for p in ps] == [("AMS", 187, True), ("FRA", 178, False)]


def test_typical_sale_price_ignores_misreadings_and_old_sales():
    import datetime as dt

    from fly.agent import Agent
    day = str(dt.date.today() - dt.timedelta(days=60))
    sale = lambda *prices, when=day: [{"price_aud_per_1000": p, "valid_to": when} for p in prices]
    post = {"base_price_aud_per_1000": 35.41, "promo_history": sale(23, 21, 22, 3168.34, None) + sale(9, 9, when="2020-01-01") + sale(1, when=None)}
    assert Agent.sale_price(post) == 22
    assert Agent.sale_price({**post, "promo_history": sale(23, 21)}) is None


def test_trip_says_what_is_guessed_and_reprices_at_sale_prices():
    from fly.evaluate import Candidate, Journey
    j = Journey("outbound", [Candidate("P", "SYD-CDG", "2027-05-10", 90000, 35.0, None, 2, "QR")])
    assert j.total_pp == 3750 and j.at_prices({"P": 20.0}) == 2400 and j.at_prices({}) == 3750
    assert j.doubts == ["A$600 of taxes is a guess", "flights not checked yet"]
