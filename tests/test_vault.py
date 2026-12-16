from fly.config import load_settings
from fly.vault import Vault


def test_vault_roundtrip(tmp_path, monkeypatch):
    s = load_settings()
    s.raw["vault"]["path"] = str(tmp_path)
    v = Vault(s)
    v.write("offer", "Velocity 30% bonus", {"program": "Velocity", "bonus_pct": 30}, "body")
    post = v.read("offer", "Velocity 30% bonus")
    assert post["program"] == "Velocity" and post["type"] == "offer"
    j = v.journal("test entry")
    assert "test entry" in j.read_text()


def test_goal_note_present():
    v = Vault(load_settings())
    goals = v.list("goal")
    assert goals and goals[0][1]["pax"] == 2
