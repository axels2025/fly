import datetime as dt

from fly import dashboard, promos

TODAY = dt.date(2026, 12, 16)
LM = {"buy_price_aud_per_1000": 20.77, "buy_price_valid_to": "2026-12-18", "base_price_aud_per_1000": 50.89,
      "promo_history": [{"price_aud_per_1000": 16.62}, {"price_aud_per_1000": 19.19}], "seatsaero_source": "lifemiles"}


def test_live_promos_skip_ended_and_flag_coverage():
    progs = {"Avianca LifeMiles": LM,
             "Old": {**LM, "buy_price_valid_to": "2024-09-30"},
             "No date": {**LM, "buy_price_valid_to": None}}
    live = promos.live(progs, {"lifemiles"}, TODAY)
    assert [p.program for p in live] == ["Avianca LifeMiles"]
    p = live[0]
    assert p.covered and p.best == 16.62 and round(p.off_base, 2) == 0.59


def test_strong_promo_rules():
    p = promos.live({"LM": LM}, set(), TODAY)[0]
    assert p.strong({})  # 41% of base ≤ 60%
    weak = promos.live({"X": {**LM, "buy_price_aud_per_1000": 45.0}}, set(), TODAY)[0]
    assert not weak.strong({})  # 88% of base, 2.7× best
    assert promos.live({"Y": {**LM, "buy_price_aud_per_1000": 19.0, "base_price_aud_per_1000": None}},
                       set(), TODAY)[0].strong({})  # within 15% of best seen


def test_alert_text_verdict():
    p = promos.live({"Avianca LifeMiles": LM}, {"lifemiles"}, TODAY)[0]
    txt = promos.alert_text(p, (3607.27, "ZRH-BKK + BKK-PER"), 2500)
    assert "❌ above" in txt and "A$20.77" in txt and "ZRH-BKK" in txt
    uncovered = promos.live({"Avianca LifeMiles": LM}, set(), TODAY)[0]
    assert "no prices in this program" in promos.alert_text(uncovered)


def test_points_needed_for_two():
    need = dashboard.points_needed("MEL-HAN 2027-04-21 (Virgin Atlantic Flying Club, 75,000 pts) + "
                                   "HAN-AMS (Air France KLM Flying Blue, 70,500 pts)",
                                   "CDG-HAN (Virgin Atlantic Flying Club, 85,000 pts)")
    assert need == {"Virgin Atlantic Flying Club": 320_000, "Air France KLM Flying Blue": 141_000}


def test_cash_trend_europe_only_cheapest_per_day():
    rows = [
        {"kind": "calendar_rt", "route": "MEL-FRA", "total_aud": 16000, "pax": 2, "observed_at": "2026-12-15T01:00"},
        {"kind": "calendar_rt", "route": "MEL-MAD", "total_aud": 14000, "pax": 2, "observed_at": "2026-12-15T02:00"},
        {"kind": "feed", "trip": "return", "price_basis": "per_person", "cabin": "business", "origins": ["SYD"],
         "destinations": ["SGN"], "price_aud": 1750, "observed_at": "2026-12-15T03:00"},
    ]
    assert dashboard.cash_trend(rows, {"FRA", "MAD"}) == [("2026-12-15", 7000.0, "MEL-MAD")]


def test_best_return_respects_stay():
    outs = [(2000, "2027-04-05", "cheap early"), (2500, "2027-04-20", "later")]
    backs = [(1800, "2027-09-10", "too soon for early"), (2600, "2027-10-01", "ok")]
    # early+cheap back = 158 d is fine; later+cheap back = 143 d is too short
    assert dashboard.best_return(outs, backs, 150, 180) == {
        "total": 3800, "stay": 158, "out": "cheap early", "back": "too soon for early"}
    assert dashboard.best_return(outs, backs, 170, 180)["total"] == 4600
    assert dashboard.best_return(outs, [], 150, 180) is None
