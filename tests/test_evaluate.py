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


def test_journeys_need_complete_trip():
    from fly.evaluate import build_journeys
    legs = [Candidate("Aeroplan", "MEL-SIN", "2027-04-10", 52500, 20, 150, 2, "SQ"),
            Candidate("KrisFlyer", "SIN-AMS", "2027-04-13", 80000, 20, 200, 2, "SQ"),
            Candidate("KrisFlyer", "SIN-AMS", "2027-04-30", 80000, 20, 200, 2, "SQ"),  # gap too big
            Candidate("Qatar", "BNE-CDG", "2027-04-12", 120000, 20, 500, 2, "QR")]
    js = build_journeys(legs, {"MEL", "BNE"}, {"AMS", "CDG"}, {"SIN"}, "outbound")
    routes = sorted(" ".join(leg.route for leg in j.legs) for j in js)
    assert routes == ["BNE-CDG", "MEL-SIN SIN-AMS"]
    combo = next(j for j in js if len(j.legs) == 2)
    assert combo.total_pp == 52.5 * 20 + 150 + 80 * 20 + 200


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
    js = build_journeys(legs, {"MEL"}, {"IST", "DUS", "OPO"}, set(), "outbound", ground={"IST": 500, "DUS": 0, "MEL": 0})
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
