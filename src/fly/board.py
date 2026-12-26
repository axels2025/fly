"""Whole-trip comparisons, alerts and daily watch. No live searches."""

import datetime as dt
from itertools import chain

from . import cabins, fares, fareview, itinerary, market, schedule
from .cash import CashWatcher, _set_state, _state, recent
from .cashfare import should_realert


def report(result, cash, economy):
    group = cabins.party(result.pax)
    lines = [result.describe()]
    if result.stay:
        lines.append(f"{result.stay} days there")
        if cash and result.kind != "cash":
            diff = cash.total - result.total
            lines.append(
                f"A${diff:,.2f} saved vs lowest current cash return for {group}"
                if diff >= 0
                else f"Cash is A${-diff:,.2f} cheaper for {group}"
            )
        elif not cash:
            lines.append("No current comparable cash return")
    lines.append(
        f"Extra for {group} vs indicative economy (A${economy:,.0f} pp each way) "
        f"A${result.total - economy * result.pax * (2 if result.stay else 1):,.2f}"
    )
    lines.extend(result.notes)
    lines.extend(f"{t.source} · {t.observed}" for t in result.tickets)
    lines.append("Recheck seats, bags, connections, fare rules and maximum stay with the seller before paying.")
    return "\n".join(lines)


def saved_alerts(agent, book, marks, sent, now, prefs):
    """Messages about trips saved in the app: 3% cheaper than when saved (or last told), or no longer sold."""
    n = 0
    for k in fares.marked(marks, "star"):
        f, told = book.get(k), sent.get("saved:" + k, {})
        if not f:
            continue
        if told.get("at", "") < marks[k].get("at", ""):
            told = {}  # saved again since
        if f.get("gone"):
            if not told.get("gone") and f["gone"] > marks[k].get("at", ""):
                agent._push("Saved trip no longer sold", fares.describe(f), "normal")
                sent["saved:" + k] = {**told, "at": now.isoformat(), "gone": True}
                n += 1
            continue
        f = {**f, "landed_pp": fares.landed(f["route"], f["total"], prefs, bool(f["back"]), f.get("jaw"))}
        base = told.get("per_direction") or marks[k].get("pp")
        if base and f["landed_pp"] <= 0.97 * base:
            agent._push(f"⭐ Saved trip now A${f['landed_pp']:,.0f} pp (was A${base:,.0f})",
                        fares.describe(f) + fares.sold_by(f), "high")
            sent["saved:" + k] = {"at": now.isoformat(), "per_direction": f["landed_pp"]}
            n += 1
    return n


def fare_alert(f, rules):
    """Everything needed to decide on a phone: price, dates, seller, and what to check."""
    v = fareview.view("", f, rules)
    lines = [f"{itinerary.city(v['from'])} – {itinerary.city(v['to'])} · {fareview.day(v['out'])} " + (f"– {fareview.day(v['back'], True)}" if v['back'] else "one way"),
             f"A${v['total']:,.0f} for {cabins.party(v['pax'])} · {'/'.join(v['airlines'][:3])}" + (f" · {v['stay']} days there" if v['stay'] else "")]
    lines += [f"• {n}" for n in fareview.notes(v)]
    if v["link"]:
        lines.append(f"[Open at {v['seller'] or 'Google Flights'}]({v['link']})")
    return "\n".join(lines) + (f"\n[Compare on Google Flights]({v['google']})" if v["seller"] and v["google"] else "")


def lost_alerts(agent, book, sent, target, prefs, now):
    """One follow-up when a fare fly alerted about is no longer sold, or is back above target by more than 5%."""
    n = 0
    for k, told in [(k, t) for k, t in sent.items() if k.startswith("fare:") and not t.get("over")]:
        f = book.get(k.removeprefix("fare:"))
        if not f or f["last_checked"] < told["at"] and not (f.get("gone") or "") > told["at"]:
            continue
        pp = fares.landed(f["route"], f["total"], prefs, bool(f["back"]), f.get("jaw"))
        if f.get("gone") or pp > 1.05 * target:
            why = "is no longer sold" if f.get("gone") else f"now costs A${pp:,.0f} pp"
            agent._push(f"The A${told['per_direction']:,.0f} fare {why}", fares.describe(f), "normal")
            sent[k] = {**told, "over": True}
            n += 1
    return n


def fare_push(agent, book, sent, target, rules, now, hours, quiet=False):
    """One message for the best real fare under target. book: fares that fit, cheapest first. Returns 1 when sent.

    A fare with the class shown on every flight comes first; one without is still worth a look, but says so.
    quiet: other dates at about a price already reported are not news (in economy there can be dozens)."""
    under = [f for f in book if f["landed_pp"] <= target and recent(f["last_checked"], hours, now)]
    top = next((f for f in under if fares.proven(f)), under[0] if under else None)
    if not top:
        return 0
    k = "fare:" + fares.key(top["route"], top["out"], top["back"], top["jaw"])
    told, sure = sent.get(k) or {}, fares.proven(top)
    if quiet and not told and any(
        t["per_direction"] * 0.97 <= top["landed_pp"] for name, t in sent.items()
        if name.startswith("fare:") and not t.get("over") and (sure is False or not t.get("unsure"))
    ):
        return 0
    if not (told.get("over") or (sure and told.get("unsure")) or should_realert(sent.get(k), top["landed_pp"], now)):
        return 0
    label, klass = "return" if top["back"] else "one way", cabins.name(top.get("cabin", "business"))
    group = cabins.party(top.get("pax", 2))
    title = f"🟢 {label} · A${top['landed_pp']:,.0f} pp · {klass} for {group}" if sure else (
        f"🟡 {label} · A${top['landed_pp']:,.0f} pp for {group} · {klass} not confirmed")
    agent._push(title, fare_alert(top, rules), "urgent" if sure else "high")
    sent[k] = {"at": now.isoformat(), "per_direction": top["landed_pp"], "unsure": not sure}
    return 1


def shared_too(agent):
    """The main trip's fare alerts also go to the people it is shared with."""
    from types import SimpleNamespace

    from . import people

    def push(title, text, priority):
        agent._push(title, text, priority)
        folks = people.load(agent.v)
        for name in agent.rules().get("shared_with") or []:
            if name in folks and folks[name].reachable and not folks[name].admin:
                people.send(agent.s, folks, name, title, text, priority)

    return SimpleNamespace(_push=push)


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
    pax, want = prefs["pax"], prefs["cabin"]
    group, klass = cabins.party(pax), cabins.name(want)
    accounts = agent.s.raw.get("funding", {})
    names = [a["id"] for group in accounts.values() for a in group]
    if len(set(names)) != len(names):
        raise ValueError("A funding account is assigned more than once")
    cands, _ = agent._candidates(_state("awards_latest", []))
    details = _state("trip_detail_cache", {})
    au, eu = agent.au_airports(), agent.europe_airports()
    tickets = chain(
        market.cash_tickets(_state("cash_verified", {}).values(), hours, rules, want, pax),
        market.manual_tickets(agent.s.raw.get("quotes", []), hours, today, pax),
        market.award_tickets(cands, details, cfg.get("award_fresh_hours", 72), now, rules, pax),
    )
    candidates = market.compare(tickets, prefs, accounts, au, eu, today, target)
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
        if f"back:{port}-{agent.home()[0]}" not in health:
            warnings.append(f"{port}–{agent.home()[0]} inbound awaiting first priced check")
    warnings.extend(
        f"{name} · manual verification required"
        for name, st in _state("sale_sources", {}).items()
        if st.get("error") == "Manual check required"
    )
    watch = []
    lines = [
        "# Trip comparison",
        f"{now:%Y-%m-%d %H:%M} · {cabins.travellers(prefs['adults'], prefs['children'])} · A${target:,} pp return",
        f"{prefs['out_window'][0]} to {prefs['out_window'][1]} and {prefs['back_window'][0]} to {prefs['back_window'][1]}",
        f"{cabins.LABEL[want]} on long flights, one booking per direction. Stops: {agent.stops_text()}.",
        "Positioning estimates may include economy feeders.",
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
            if r.stay and r.total <= pax * cfg["watch_return_pp"] and (not valid or r.total > pax * target):
                watch.append(("" if valid else "Check funding · ") + r.describe())
    book = w.best_fares()
    lines += ["## Best real fares found", *w.fare_lines()]
    lines.append("## Other cash leads · unverified")
    for name, price in _state("cash_best", {}).items():
        if (
            name.startswith("rt:")
            and recent(price.get("at"), 24)
            and price.get("back")
            and price["date"].startswith(cfg["out_month"])
            and price["back"].startswith(cfg["back_month"])
            and (price["per_direction"] * 2 <= cfg["watch_return_pp"] or price.get("drop"))
            and w.one_ticket(name.split(":")[1])
            and name.split(":")[1].split("-")[-1] in eu
        ):
            line = f"Calendar only · {name[3:]} {price['date']} / {price['back']} ≈A${2 * price['per_direction']:,.0f} pp"
            lines.append(line)
            if not cash or price["per_direction"] * 2 * pax < cash.total:
                watch.append(("Price drop · " if price.get("drop") else "") + line)
    lines += ["## Cash and points watch", *watch, "## Coverage", *warnings]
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
    near = next((f for f in book if fares.proven(f)), book[0] if book else None)
    near = near if near and near["landed_pp"] <= w.near_miss() else None
    fare = near and {"pp": near["landed_pp"], "line": "Best real fare · " + fares.describe(near)
                    + fares.sold_by(near)}
    _set_state("trip_watch", {"at": now.isoformat(), "lines": watch, "fare": fare})
    if agent.dry_run:
        return "Compared trips (dry run)"
    sent = _state("trip_alerts", {})
    hits = sorted(
        (r for r in best.values() if (r.valid or r.estimate) and r.total <= pax * (target if r.stay else rules["notify_max_aud_pp"])),
        key=lambda r: (not bool(r.stay), r.total),
    )
    issued = set()
    stored = _state("best_fares", {})
    if saved_alerts(agent, stored, _state("trip_marks", {}), sent, now, prefs) + lost_alerts(agent, stored, sent, target, prefs, now):
        _set_state("trip_alerts", sent)
    # A date-scan fare under target that Google hasn't confirmed yet (its quota may be used up) is still worth a look.
    if not (cash and cash.total <= pax * target) and fare_push(
            shared_too(agent), book, sent, target, rules, now, hours, quiet=want != "business"):
        _set_state("trip_alerts", sent)
        issued.add("return")
    for r in hits:
        group = "return" if r.stay else r.tickets[0].dep[:7]
        if group in issued or not should_realert(sent.get(r.key), r.total / pax, now):
            continue
        if cash and r.stay and r.total > cash.total:
            continue
        label = "return" if r.stay else "one way"
        title = f"🟢 {label} · A${r.total / pax:,.2f} pp · {klass} for {group}"
        text = report(r, cash, w.economy_ref())
        if r.estimate:
            title = f"🟢 {label} · about A${r.total / pax:,.0f} pp with points · check first"
            text = "Before buying points, confirm both seats and the price your own account pays.\n" + text
        shared_too(agent)._push(title, text, "high" if r.estimate else "urgent")
        sent[r.key] = {"at": now.isoformat(), "per_direction": r.total / pax}
        _set_state("trip_alerts", sent)
        issued.add(group)
    return f"Compared {len(best)} categories, {len(issued)} alerts"
