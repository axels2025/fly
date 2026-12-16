"""Whole-trip comparisons, alerts and daily watch. No live searches."""

import datetime as dt
from itertools import chain

from . import market, sales, schedule
from .cash import CashWatcher, _set_state, _state, recent
from .cashfare import should_realert


def report(result, cash, economy):
    lines = [result.describe()]
    if result.stay:
        lines.append(f"{result.stay} days in Europe")
        if cash and result.kind != "cash":
            diff = cash.total - result.total
            lines.append(
                f"A${diff:,.2f} saved vs lowest current cash return for two"
                if diff >= 0
                else f"Cash is A${-diff:,.2f} cheaper for two"
            )
        elif not cash:
            lines.append("No current comparable cash return")
    lines.append(
        f"Premium for two vs indicative economy (A${economy:,.0f} pp each way) "
        f"A${result.total - economy * (4 if result.stay else 2):,.2f}"
    )
    lines.extend(result.notes)
    lines.extend(f"{t.source} · {t.observed}" for t in result.tickets)
    lines.append("Recheck seats, bags, connections, fare rules and maximum stay with the seller before paying.")
    return "\n".join(lines)


def leads(w, now):
    prefs = w.prefs()
    for d in _state("sale_leads", {}).values():
        if not recent(d["observed_at"], 168) or not sales.applicable(d, prefs, str(now.date())):
            continue
        if d["trip"] != "return" or d.get("inbound") or d["price_basis"] == "unknown" or not d["price_aud"]:
            continue
        o, z = d["route"].split("-")
        if o in w.asia() or o not in prefs["positioning"] or z not in prefs["positioning"]:
            continue
        item = {"kind": "rt", "claim": d}
        if not w.prepare(item):
            continue
        price = d["price_aud"] / (2 if d["price_basis"] == "total" else 1) + 2 * (
            prefs["positioning"][o] + prefs["positioning"][z]
        )
        if price > w.cfg["watch_return_pp"]:
            continue
        deadline = dt.date.fromisoformat(item["window"][1]) - dt.timedelta(days=d.get("advance_days", 0))
        yield (
            f"Advertised only · {d['route']} ≈A${price:,.0f} pp · check by "
            f"{min(str(deadline), d.get('sale_ends') or str(deadline))} · {d['source']}"
        )


def publish(agent, offline=False):
    w = CashWatcher(agent)
    cfg = w.cfg
    prefs = w.prefs()
    if not all(prefs[k] for k in ("out_window", "back_window")):
        return "Trip dates outside active goals"
    now = dt.datetime.now()
    today = str(now.date())
    hours = cfg["fresh_hours"]
    rules = w.r
    target = rules["green_return_max_aud_pp"]
    accounts = agent.s.raw.get("funding", {})
    names = [a["id"] for group in accounts.values() for a in group]
    if len(set(names)) != len(names):
        raise ValueError("A funding account is assigned more than once")
    cands, _ = agent._candidates(_state("awards_latest", []))
    details = _state("trip_detail_cache", {})
    au, eu = agent.au_airports(), agent.europe_airports()
    stops = set(cfg["via"]).union(*(g.get("stopovers_ok", []) for g in agent.goals()))
    tickets = chain(
        market.cash_tickets(_state("cash_verified", {}).values(), hours),
        market.manual_tickets(agent.s.raw.get("quotes", []), hours, today),
        market.award_tickets(cands, details, hours, now),
    )
    cfg = {**cfg, "min_transfer_hours": rules.get("comfort", {}).get("min_self_transfer_hours", 3)}
    candidates = market.compare(tickets, prefs, cfg, accounts, au, eu, stops, today, target)
    best = {}
    for r in candidates:
        direction = "return trip" if r.stay else "outbound" if r.tickets[0].origin in au else "inbound"
        k = (direction, r.valid, r.kind)
        if k not in best or r.total < best[k].total:
            best[k] = r
    cash = best.get(("return trip", True, "cash"))
    health = _state("cash_health", {})
    warnings = list(schedule.warnings(health, now))
    for port in cfg["gateways"]:
        if f"back:{port}-MEL" not in health:
            warnings.append(f"{port}–MEL inbound awaiting first priced check")
    warnings.extend(
        f"{name} · manual verification required"
        for name, st in _state("sale_sources", {}).items()
        if st.get("error") == "Manual check required"
    )
    watch = []
    lines = [
        "# Trip comparison",
        f"{now:%Y-%m-%d %H:%M} · two adults · A${target:,} pp return",
        f"{prefs['out_window'][0]} to {prefs['out_window'][1]} and {prefs['back_window'][0]} to {prefs['back_window'][1]}",
        "Business on long sectors. Positioning estimates may include economy feeders.",
        "See [[Cash Fares Latest]] and [[Award Space Latest]] for search coverage and wider dates.",
    ]
    for valid, label in [
        (True, "Flight matches · confirm final checkout"),
        (False, "Provisional · confirm funding and eligibility"),
    ]:
        lines.append("## " + label)
        results = sorted((r for r in best.values() if r.valid == valid), key=lambda r: (not bool(r.stay), r.total))
        if not results:
            lines.append("No complete matches with current flight details.")
        for r in results:
            lines.extend(["", report(r, cash, w.economy_ref()).replace("\n", "  \n")])
            if r.stay and r.total <= 2 * cfg["watch_return_pp"] and (not valid or r.total > 2 * target):
                watch.append(("" if valid else "Check funding · ") + r.describe())
    watch += list(leads(w, now))
    lines.append("## Other cash leads · unverified")
    for name, price in _state("cash_best", {}).items():
        if (
            name.startswith("rt:")
            and recent(price.get("at"), 24)
            and price.get("back")
            and price["date"].startswith(cfg["out_month"])
            and price["back"].startswith(cfg["back_month"])
            and (price["per_direction"] * 2 <= cfg["watch_return_pp"] or price.get("drop"))
            and not price.get("separate")
            and name.split(":")[1].split("-")[-1] in eu
        ):
            line = f"Calendar only · {name[3:]} {price['date']} / {price['back']} ≈A${2 * price['per_direction']:,.0f} pp"
            lines.append(line)
            if not cash or price["per_direction"] * 4 < cash.total:
                watch.append(("Price drop · " if price.get("drop") else "") + line)
    lines += ["## Cash and points watch", *watch, "## Coverage", *warnings]
    if warnings:
        watch.append("Coverage · " + " / ".join(warnings[:3]))
    lines.append("## Economy to Asia plus business · separate tickets")
    for fare in _state("cash_verified", {}).values():
        origin = fare["origin"]
        if (
            origin in w.asia()
            and fare["dest"] in eu
            and not fare["back_date"]
            and recent(fare["observed_at"], hours)
        ):
            price = (
                fare["total_aud"] / 2
                + w.asia()[origin]
                + eu[fare["dest"]]
                + cfg["bags_pp"]
                + cfg["buffer_night_pp"]
            )
            line = f"Mixed cabin · MEL–{origin} economy, {origin}–{fare['dest']} business · ≈A${price:,.0f} pp incl. bags and buffer · {fare['source']}"
            lines.append(line)
            if price <= w.economy_ref() + rules.get("separate_ticket_premium_aud_pp", {}).get("urgent", 400):
                watch.append(line)
    lines.append("## Seats to check manually · counts unknown")
    lines += [
        f"- {x['route']} {x['date']} {x['source']} {x['points']} points"
        for x in sorted(
            (x for x in _state("unknown_seats", []) if x["date"].startswith((cfg["out_month"], cfg["back_month"]))),
            key=lambda x: int(x["points"] or 1e9),
        )[:10]
    ]
    text = "\n".join(lines) + "\n"
    if offline:
        return text
    (agent.v.root / "Trip comparison.md").write_text(text)
    _set_state("trip_watch", {"at": now.isoformat(), "lines": watch})
    if agent.dry_run:
        return "Compared trips (dry run)"
    sent = _state("trip_alerts", {})
    hits = sorted(
        (r for r in best.values() if r.valid and r.total <= 2 * (target if r.stay else rules["notify_max_aud_pp"])),
        key=lambda r: (not bool(r.stay), r.total),
    )
    issued = set()
    for r in hits:
        group = "return" if r.stay else r.tickets[0].dep[:7]
        if group in issued or not should_realert(sent.get(r.key), r.total / 2, now):
            continue
        if cash and r.stay and r.total > cash.total:
            continue
        label = "return" if r.stay else "one way"
        agent._push(
            f"🟢 {label} · A${r.total / 2:,.2f} pp · business for two", report(r, cash, w.economy_ref()), "urgent"
        )
        sent[r.key] = {"at": now.isoformat(), "per_direction": r.total / 2}
        _set_state("trip_alerts", sent)
        issued.add(group)
    return f"Compared {len(best)} categories, {len(issued)} alerts"
