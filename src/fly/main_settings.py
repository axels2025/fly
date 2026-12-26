"""Read and save the main trip's settings: Goal notes, Decision Rules and config/settings.local.toml.

Every change is written in place (comments in the notes survive), journalled and listed in the Changelog.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import frontmatter

from . import cabins, fareview, forms, itinerary, settings_edit, store
from .config import ROOT, load_settings

# Starting points per class: target, normal price from, normal price to (A$ per person, Australia–Europe return).
# They are rough. What you set yourself is remembered per class.
STARTING = {"economy": (1800, 2000, 3200), "premium": (3500, 4500, 7000), "business": (5000, 7000, 12000),
            "first": (9000, 14000, 24000)}
MONEY = ("green_return_max_aud_pp", "notify_max_aud_pp", "normal_low", "normal_high", "watch_return_pp",
         "telegram_max_aud_pp")
RESEARCH = ("cabin", "adults", "children", "au_airports", "europe_airports", "outbound_window", "return_window")


def money_for(cabin: str) -> dict:
    target, lo, hi = STARTING[cabin]
    return dict(zip(MONEY, (target, target // 2, lo, hi, round(1.2 * target), round(0.6 * target)), strict=True))


def _goal_paths(v) -> dict[str, Path]:
    return {("out" if g.get("outbound_window") else "back"): p for p, g in v.list("goal") if g.get("status") == "active"}


def current(agent) -> dict:
    rules, trip = agent.rules(), agent.s.raw.get("trip") or {}
    goals = {("out" if g.get("outbound_window") else "back"): g for g in agent.goals()}
    lo, hi = rules.get("cash_business_return_range_aud_pp") or [7000, 12000]
    out = {**agent.party(), "home_airports": list(agent.home()), "normal_low": lo, "normal_high": hi,
           "au_airports": agent.au_airports(), "europe_airports": agent.europe_airports()}
    stops = itinerary.stop_rules(rules)
    for f in forms.FIELDS.values():
        if f.id in out:
            continue
        if f.where in ("out", "back"):
            out[f.id] = [str(x)[:10] for x in goals.get(f.where, {}).get(f.id) or ["", ""]]
        else:
            out[f.id] = stops[f.id] if f.where == "stops" else (trip if f.where == "trip" else rules).get(f.id)
    return out


def _same(a, b) -> bool:
    empty = (None, [], "", {})
    return a == b or (a in empty and b in empty)


def _tidy(new: dict, now: dict) -> list[str]:
    """Keep lists that depend on the airports in step with them. Returns what was adjusted, in words."""
    said, to, start = [], new["europe_airports"], new["au_airports"]
    gate = [p for p in new["gateways"] if p in to]
    if gate != new["gateways"]:
        new["gateways"] = gate or list(to)[:3]
        said.append("destinations no longer on the list were taken out of “search first”")
    routes = [r for r in new["alternates"] if r.split("-")[0] in start and r.split("-")[1] in to]
    if routes != new["alternates"]:
        new["alternates"] = routes
        said.append("extra routes between airports no longer on the lists were removed")
    if new["cabin"] != now["cabin"]:
        said.append(f"prices were set for {cabins.name(new['cabin'])}: please check the targets")
    return said


def busy(root: Path) -> bool:
    lock = root / "state" / "run.lock"
    return fareview.busy() or (lock.exists() and dt.datetime.now().timestamp() - lock.stat().st_mtime < 3600)


def save(agent, form: dict, who: str, people: list[str], local: Path | None = None) -> tuple[list[str], list[str]]:
    """Returns (changes made, remarks). Nothing is written when anything in the form is wrong."""
    now = current(agent)
    new = {**now, **forms.read_all(forms.MAIN, form, people, only=True)}
    v, rules = agent.v, agent.rules()
    party_changes = any(new[k] != now[k] for k in ("cabin", "adults", "children"))
    if party_changes and busy(agent.s.root):
        raise ValueError("fly is searching right now. Class and travellers can be changed when it's done, in a few minutes")
    purse = dict(rules.get("money_by_class") or {})
    if new["cabin"] != now["cabin"]:
        purse[now["cabin"]] = {k: now[k] for k in MONEY}
        fresh = {**money_for(new["cabin"]), **(purse.pop(new["cabin"], None) or {})}
        new |= {k: fresh[k] for k in MONEY if new[k] == now[k]}  # a price typed in the same go wins
    forms.check(new)
    if not new["au_airports"] or not new["europe_airports"]:
        raise ValueError("At least one departure airport and one destination are needed")
    said = _tidy(new, now)
    diff = {k: new[k] for k in forms.FIELDS if not _same(new[k], now[k])}
    if not diff:
        return [], []
    text = lambda k, x: (cabins.LABEL[x] if k == "cabin" else forms.show(forms.FIELDS[k], x)) or "none"
    changes = [f"{forms.FIELDS[k].label}: {text(k, now[k])} → {text(k, x)}" for k, x in diff.items()]

    paths, rules_path = _goal_paths(v), v.path("strategy", "Decision Rules")
    files = {p: p.read_text() for p in (*paths.values(), rules_path)}

    def put(path, key, value):
        files[path] = settings_edit.set_frontmatter(files[path], key, value)

    if party_changes:
        for p in paths.values():
            put(p, "cabin", new["cabin"])
            put(p, "pax", new["adults"] + new["children"])
            put(p, "children", new["children"])
    toml = {}
    for k, x in diff.items():
        where = forms.FIELDS[k].where
        if where in ("out", "back"):
            put(paths[where], k, x)
        elif where == "trip":
            toml[k] = x
        elif k in ("au_airports", "europe_airports"):
            files[rules_path] = settings_edit.set_map(files[rules_path], k, x)
        elif where == "stops":
            files[rules_path] = settings_edit.set_map(files[rules_path], "stops", {k: x}, drop=False)
        elif where == "rules" and k not in ("normal_low", "normal_high"):
            put(rules_path, k, x)
    if {"normal_low", "normal_high"} & set(diff):
        put(rules_path, "cash_business_return_range_aud_pp", [new["normal_low"], new["normal_high"]])
        put(rules_path, "cash_business_benchmark_aud_pp", round((new["normal_low"] + new["normal_high"]) / 4))
    if "notify_max_aud_pp" in diff:  # both alert bands end at the one-way target
        put(rules_path, "high_max_aud_pp", new["notify_max_aud_pp"])
        put(rules_path, "urgent_max_aud_pp", new["notify_max_aud_pp"])
    if "green_return_max_aud_pp" in diff:
        put(rules_path, "digest_max_aud_pp", round(0.8 * new["green_return_max_aud_pp"]))
        toml["near_miss_return_pp"] = round(1.3 * new["green_return_max_aud_pp"])
    if purse != (rules.get("money_by_class") or {}):
        put(rules_path, "money_by_class", purse)
    for t in files.values():
        frontmatter.loads(t)  # must still parse before anything is written
    for p, t in files.items():
        if t != p.read_text():
            p.write_text(t)
    if toml:
        settings_edit.write_local_toml(local or ROOT / "config" / "settings.local.toml", "trip", toml)
    log = v.root / "Changelog.md"
    if log.exists():
        log.write_text(settings_edit.changelog_entry(log.read_text(), who, changes, dt.date.today().isoformat()))
    v.journal(f"⚙️ settings changed by {who}: " + "; ".join(changes))
    sync_profile(agent, again=any(k in diff for k in RESEARCH))
    return changes, said


def sync_profile(agent, again: bool = False) -> None:
    """Point the saved results at the files for this class and party (store.locate), and look for award seats again."""
    from .agent import _set_state, _state
    p = agent.party()
    sig = store.signature(p["cabin"], p["adults"], p["children"])
    if _state("search_profile", {}).get("sig", "") != sig:
        _set_state("search_profile", {"sig": sig})
        again = True
    if again and (src := agent.sources().get("Seats.aero award search")):
        path, _post = src
        path.write_text(settings_edit.set_frontmatter(path.read_text(), "last_checked", None))


def fresh_agent():
    from .agent import Agent
    return Agent(load_settings(), dry_run=True)
