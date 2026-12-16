import pytest

from fly import settings_edit as S
from fly import webapp

NOTE = """---
type: strategy
green_return_max_aud_pp: 5000
telegram_max_aud_pp: 3000  # daily digest messages only show trips up to this
outbound_window:
- '2027-04-05'
- '2027-05-10'
europe_airports:
  FRA: 0
---
# Body stays
"""


def test_set_frontmatter_keeps_comments_and_other_lines():
    t = S.set_frontmatter(NOTE, "telegram_max_aud_pp", 3500)
    assert "telegram_max_aud_pp: 3500  # daily digest messages only show trips up to this" in t
    t = S.set_frontmatter(t, "outbound_window", ["2027-04-08", "2027-05-01"])
    assert "outbound_window:\n- '2027-04-08'\n- '2027-05-01'\neurope_airports:\n  FRA: 0" in t
    t = S.set_frontmatter(t, "min_stay_days", 150)  # new key appended
    assert "min_stay_days: 150\n---\n# Body stays" in t
    import frontmatter
    m = frontmatter.loads(t).metadata
    assert m["green_return_max_aud_pp"] == 5000 and m["europe_airports"] == {"FRA": 0}


def test_parse_value_validates():
    assert S.parse_value("dates", ["2027-04-05", "2027-05-10"]) == ["2027-04-05", "2027-05-10"]
    assert S.parse_value("codes", "fra, ams cdg") == ["FRA", "AMS", "CDG"]
    assert S.parse_value("routes", "mel-muc, SYD-CDG") == ["MEL-MUC", "SYD-CDG"]
    assert S.parse_value("int", "5000") == 5000 and S.parse_value("float", "0.6") == 0.6
    for kind, raw in [("dates", ["2027-05-10", "2027-04-05"]), ("codes", "FRANKFURT"), ("routes", "MEL"),
                      ("int", "-1"), ("float", "60")]:
        with pytest.raises(ValueError):
            S.parse_value(kind, raw)


def test_local_toml_merge(tmp_path):
    p = tmp_path / "settings.local.toml"
    S.write_local_toml(p, "trip", {"gateways": ["FRA", "AMS"]})
    S.write_local_toml(p, "trip", {"watch_return_pp": 6000})
    import tomllib
    assert tomllib.loads(p.read_text()) == {"trip": {"gateways": ["FRA", "AMS"], "watch_return_pp": 6000}}


def test_changelog_entry_groups_by_day():
    log = "---\ntype: docs\n---\n# Changelog\n\n## 2026-12-15 · Old\n"
    a = S.changelog_entry(log, "Alex", ["Shortest stay (days): 150 → 140"], "2026-12-16")
    b = S.changelog_entry(a, "Sam", ["Target: 5000 → 5500"], "2026-12-16")
    assert b.index("Sam") < b.index("Alex") < b.index("2026-12-15")
    assert b.count("## 2026-12-16 · Settings changed on the dashboard") == 1


def test_passcode_and_session_signing():
    stored = webapp.hash_passcode("blue-kangaroo")
    assert webapp.check_passcode("blue-kangaroo", stored) and not webapp.check_passcode("nope", stored)
    assert not webapp.check_passcode("x", None)
    key = b"k" * 32
    tok = webapp.sign("Mum B", key, now=1000)
    assert webapp.verify(tok, key, now=2000) == "Mum B"
    assert webapp.verify(tok, b"other" * 8, now=2000) is None  # wrong key
    assert webapp.verify(tok.replace("Mum", "Axe"), key, now=2000) is None  # tampered
    assert webapp.verify(tok, key, now=1000 + webapp.SESSION_HOURS * 3600 + 1) is None  # expired
    assert webapp.verify(None, key) is None


def test_access_verifier_rejects_without_config_or_bad_token():
    assert webapp.AccessVerifier(None, None).email("x") is None
    assert webapp.AccessVerifier("team.cloudflareaccess.com", "aud").email(None) is None


def test_watch_from_form():
    f = {"from": ["mel"], "to": ["lhr, lgw"], "trip": ["return"], "depart_from": ["2027-06-01"],
         "depart_to": ["2027-06-30"], "stay_min": ["14"], "stay_max": ["21"], "cabin": ["premium"], "pax": ["2"],
         "max_price_aud_pp": ["2500"], "src_cash": ["on"], "title": [""]}
    title, meta, bad = webapp.watch_from_form(f, "Mum")
    assert bad == [] and meta["to"] == ["LHR", "LGW"] and meta["cabin"] == "premium" and meta["sources"] == ["cash"]
    assert title == "Mum · MEL to LHR-LGW · 2027-06 · premium"
    _, _, bad = webapp.watch_from_form({**f, "depart_to": ["2027-05-01"]}, "Mum")
    assert bad == ["depart_to is before depart_from"]
