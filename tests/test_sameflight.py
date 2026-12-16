from fly import sameflight

RULES = {"cash_business_benchmark_aud_pp": 4750, "cash_business_return_range_aud_pp": [7000, 12000]}


def test_discount_is_against_the_same_flights():
    # Example: Qantas MEL-DOH-FRA normally A$12,000 return; points booking A$3,600 → 70% off
    ref = {"price_pp": 12000, "trip": "return", "airlines": ["Qantas"], "path": "MEL→DOH→FRA",
           "dates": "2027-04-12 / 2027-10-01"}
    t = sameflight.discount_text(3600, ref, RULES, directions=2)
    assert t.startswith("70% below the cash price of the same flights: Qantas MEL→DOH→FRA, A$12,000 pp return")
    assert sameflight.discount_text(3600, ref, RULES, short=True).startswith("70% below the same flights in cash")


def test_fallback_says_it_is_rough():
    t = sameflight.discount_text(4750, None, RULES, directions=2)
    assert t.startswith("≈50% below a typical business return (A$9,500") and "rough guide" in t


def test_codes_and_combine():
    assert sameflight.codes(["QR", "QF, EK"]) == ["EK", "QF", "QR"]
    a = {"price_pp": 5000, "airlines": ["Qatar"], "path": "MEL→DOH→FRA", "dates": "a"}
    b = {"price_pp": 6000, "airlines": ["Emirates"], "path": "BCN→DXB→MEL", "dates": "b"}
    assert sameflight.combine(a, b)["price_pp"] == 11000 and sameflight.combine(a, None) is None
