"""Scan every departure date and stay length for real one-booking trips (Ignav), for any trip fly looks after.

Each run splits its requests between routes named in new sale posts, routes not checked lately, and more stay
lengths on the cheapest routes so far. The cheapest dates are then opened to see the actual flights.

Date-scan prices are poor guides: the real price can be 20% lower or 70% higher, and it differs by route. So dates
are ranked by the price a route usually turns out to have, and every other look goes to the neighbours of the best
real fares (same flight out with other return dates, other gateways on the same dates).
"""

import datetime as dt
import itertools

from . import cabins, fares, ignav, itinerary

EUROPE = ["FRA", "AMS", "CDG", "MUC", "BER", "DUS", "MAD", "BUD", "IST", "LHR", "VIE", "MXP",
          "FCO", "BCN", "ZRH", "PRG", "WAW", "BRU", "CPH", "ATH", "ARN", "HEL", "LIS", "DUB"]
AUSTRALIA = ["SYD", "PER", "BNE", "ADL"]
# Fine to use, but long-haul fares there are found from the big airports nearby. Searched only when asked for by name.
SMALL = {"HAM", "CGN", "STR", "NUE", "HAJ", "LEJ", "BRE", "DTM", "FMO", "NRN", "DRS", "FKB", "EIN", "RTM", "GRQ", "MST",
         "ORY", "LUX", "CRL", "LGW", "STN", "MAN", "BSL", "GVA", "OSL", "AVV", "CBR", "OOL", "AKL", "WLG", "CHC"}
RESCAN_DAYS, RECHECK_DAYS, KEEP_DAYS = 7, 3, 14
SAVED_DAYS = 1  # trips saved in the app are looked at daily, and so are fares under the target
MISS = 1.6  # a date with no trip that fits counts as this much dearer than listed


def who(prefs):
    """Travellers and class for the fare service."""
    return {"adults": prefs.get("adults", 2), "children": prefs.get("children", 0), "cabin": prefs.get("cabin", "business"),
            "max_stops": prefs.get("max_stops", 2)}


def config(w):
    return {**ignav.config(w.a.s), "who": who(w.prefs())}


def starts(airports, prefs):
    """(home airport, the other departure cities worth searching). Home is where no feeder flight is needed."""
    order = [c for c in dict.fromkeys([*prefs.get("home", ["MEL"]), "MEL", *AUSTRALIA, *airports]) if c in airports]
    big = [c for c in order if c not in SMALL] or order
    return big[0] if big else None, big[1:]


def routes(w):
    au, eu = w.a.au_airports(), w.a.europe_airports()
    if w.cfg.get("every_route"):  # a family trip: a short list of airports, all of them wanted
        return [f"{a}-{p}" for p in eu for a in au]
    main = [p for p in dict.fromkeys([*w.cfg["gateways"], *EUROPE, *(x for x in eu if x not in SMALL)]) if p in eu]
    home, cities = starts(au, w.prefs())
    out = [f"{home}-{p}" for p in main] if home else []
    out += [r for r in w.cfg.get("alternates", []) if r.split("-")[0] in au and r.split("-")[1] in eu]
    out += [f"{a}-{p}" for p in main[:3] + [x for x in ("MAD", "LHR") if x in eu] for a in cities]
    return list(dict.fromkeys(out))


def spread(lo, hi):
    """Stay lengths in an order that covers the whole range early: middle first, then ever finer steps."""
    todo, out = [(lo, hi)], []
    while todo:
        a, b = todo.pop(0)
        if a > b:
            continue
        m = (a + b) // 2
        out.append(m)
        todo += [(a, m - 1), (m + 1, b)]
    return out


def windows(prefs, stay, today):
    """Departure windows of at most 31 days in which both dates fit the trip. No stay = one way."""
    a, b = map(dt.date.fromisoformat, prefs["out_window"])
    if stay is None:
        lo, hi, out = max(a, today + dt.timedelta(days=1)), min(b, today + dt.timedelta(days=328)), []
        while lo <= hi:
            end = min(hi, lo + dt.timedelta(days=30))
            out.append((str(lo), str(end)))
            lo = end + dt.timedelta(days=1)
        return out
    delta = dt.timedelta(days=stay)
    c, d = map(dt.date.fromisoformat, prefs["back_window"])
    # Fares are on sale about 329 days ahead (departure) and 365 days ahead (return).
    lo = max(a, c - delta, today + dt.timedelta(days=1))
    hi = min(b, d - delta, today + dt.timedelta(days=328), today + dt.timedelta(days=364) - delta)
    out = []
    while lo <= hi:
        end = min(hi, lo + dt.timedelta(days=30))
        out.append((str(lo), str(end)))
        lo = end + dt.timedelta(days=1)
    return out


def tasks(w, log, best, leads, now):
    """Ordered scan jobs. log: 'route|stay|start' → last scan time."""
    prefs, today = w.prefs(), now.date()
    # Counted from departure. Long flights arrive a day later; for a short range same-day arrival is covered too.
    first = prefs["min_stay"] + (prefs["max_stay"] - prefs["min_stay"] >= 5)
    stays = [None] if prefs.get("oneway") else spread(first, prefs["max_stay"] + 1)
    last = {}
    for k, at in log.items():
        r = k.split("|")[0]
        last[r] = max(last.get(r, ""), at)

    def jobs(route, max_age):
        old = (now - dt.timedelta(days=max_age)).isoformat()
        for stay in stays:
            for lo, hi in windows(prefs, stay, today):
                k = f"{route}|{stay}|{lo}"
                if log.get(k, "") < old:
                    yield {"key": k, "route": route, "stay": stay, "lo": lo, "hi": hi}

    known = routes(w)
    hot = [r for r, seen in sorted(leads.items(), key=lambda x: x[1], reverse=True) if last.get(r, "") < seen]
    stale = (now - dt.timedelta(days=RESCAN_DAYS)).isoformat()
    explore = sorted((r for r in known if last.get(r, "") < stale), key=lambda r: last.get(r, ""))
    deepen = sorted(best, key=best.get)[:6]
    pools = [
        [next(jobs(r, 1), None) for r in hot],
        [next(jobs(r, RESCAN_DAYS), None) for r in explore],
        [j for group in zip(*[[*list(jobs(r, RESCAN_DAYS))[:6], *[None] * 6][:6] for r in deepen]) for j in group],
    ]
    seen = set()
    for i in range(max(map(len, pools))):
        for pool in pools:
            job = pool[i] if i < len(pool) else None
            if job and job["key"] not in seen:
                seen.add(job["key"])
                yield job


def realism(checked):
    """Real price ÷ date-scan price per route, pulled towards the overall average while a route has few looks."""
    seen = {}
    for k, c in checked.items():
        if c.get("price"):
            seen.setdefault(k.split(":")[0], []).append(c["fare"] / c["price"] if c.get("fare") else MISS)
    every = [x for xs in seen.values() for x in xs]
    usual = sum(every) / len(every) if every else 1.0
    return {r: (2 * usual + sum(xs)) / (2 + len(xs)) for r, xs in seen.items()}, usual


def neighbours(book, grid, checked, prefs, rules, now, hidden=(), top=3):
    """Date pairs next to the best real fares, nearest first, that nobody has looked at this week.

    A low fare depends on cheap seats on the long flights. If they were there once, they are often there with
    another return date, to another gateway, or with a feeder flight from another Australian city."""
    old = (now - dt.timedelta(days=RESCAN_DAYS)).isoformat()
    if prefs.get("oneway"):
        return []
    pos = prefs["positioning"]
    free = [p for p in prefs.get("near", ("FRA", "AMS", "CDG")) if p in pos]
    home, cities = starts([c for c in prefs.get("starts", ("MEL", *AUSTRALIA)) if c in pos], prefs)
    lists = []
    for f in [f for f in fares.ranked(book, prefs, rules, hidden=hidden) if not f["jaw"]][:top]:
        o, d = f["route"].split("-")
        out, back = dt.date.fromisoformat(f["out"]), dt.date.fromisoformat(f["back"])
        arrive = dt.date.fromisoformat(itinerary.directions(f["segments"])[0][-1]["arr"][:10])
        near = [(home, d, 0, 0)] + [(o, p, 0, 0) for p in free if p != d]
        for n in (1, 2, 3, 4, 5, 7):
            near += [(o, d, 0, n), (o, d, 0, -n)] + ([(o, d, n, 0), (o, d, -n, 0)] if n <= 3 else [])
            near += [(c, d, 0, 0) for c in cities[n - 1:n]]
        mine = []
        for c, p, a, b in near:
            if not c or (c, p, a, b) == (o, d, 0, 0):
                continue
            go, ret = out + dt.timedelta(days=a), back + dt.timedelta(days=b)
            stay = (ret - arrive).days - a
            k = fares.key(f"{c}-{p}", str(go), str(ret))
            if (
                go > now.date()
                and prefs["out_window"][0] <= str(go) <= prefs["out_window"][1]
                and prefs["back_window"][0] <= str(ret) <= prefs["back_window"][1]
                and prefs["min_stay"] <= stay <= prefs["max_stay"]
                and k not in hidden
                and checked.get(k, {}).get("at", "") < old
                and book.get(k, {}).get("last_checked", "") < old
            ):
                mine.append((k, f"{c}-{p}", str(go), str(ret), grid.get(k, {}).get("price")))
        lists.append(mine)
    out = [x for group in itertools.zip_longest(*lists) for x in group if x]
    return list(dict.fromkeys(out))


def unchecked(grid, checked, prefs, now, hidden=()):
    """Cheapest dated prices whose flights have not been looked at since the price last moved."""
    old = (now - dt.timedelta(days=RESCAN_DAYS)).isoformat()
    (real, usual), rows, opened = realism(checked), [], {}
    for k, c in checked.items():
        opened[k.split(":")[0]] = opened.get(k.split(":")[0], 0) + (c["at"] > old)
    for k, g in grid.items():
        c = checked.get(k)
        if k in hidden or (c and c["at"] > old and abs(g["price"] - (c["price"] or g["price"])) <= 0.01 * g["price"]):
            continue
        route, out, back, _ = k.split(":")
        # 2% handicap per recent look, so one route with many similar dates can't take every lookup.
        likely = fares.landed(route, g["price"] * real.get(route, usual), prefs, bool(back))
        rank = likely * (1 + 0.02 * opened.get(route, 0))
        rows.append((rank, k, route, out, back, g["price"]))
    return sorted(rows)


def open_fare(w, cfg, book, route, out, back, now):
    """Look up the real flights for one date pair. Returns (cheapest fare that fits, reason when none does)."""
    o, d = route.split("-")
    legs = [(o, d, out), (d, o, back)] if back else [(o, d, out)]
    found, want = ignav.itineraries(legs, cfg, w.run_id), w.prefs().get("cabin", "business")
    why, best, unsold, looks = "no flights offered", None, [], 0
    for it in found:
        if best and it["price"] >= best[0]["price"]:
            break
        segs = [{**s, "leg": i} for i, leg in enumerate(it["legs"]) for s in leg]
        bad = fares.problem(segs, w.prefs(), back, w.r)
        if bad:
            why = bad if why == "no flights offered" else why
            continue
        # Some listed prices have no seller at all. Flight numbers of one airline tend to share that fate.
        codes = {s["flight"].split(" ")[0] for s in segs}
        if codes in unsold:
            continue
        if looks == 3 or ignav.left(cfg, w.run_id) <= 0:
            break
        looks += 1
        sale = ignav.seller(it["id"], len(legs), cfg, w.run_id, lambda url, segs=segs: fares.cabin(segs, url, want))
        if not sale:
            unsold.append(codes)
            why = f"nobody selling it in {cabins.name(want)} at the listed price"
        elif not best or sale["price"] < best[0]["price"]:
            best = (sale, segs)
    if not best:
        return None, why
    sale, segs = best
    klass = "" if want == "economy" else cabins.name(want).replace(" ", "+") + "+class+"
    source = (f"https://www.google.com/travel/flights?q={klass}{o}+to+{d}+{out}"
              + (f"+return+{back}" if back else "+one+way") + "&curr=AUD")
    f = fares.upsert(book, w.prefs(), route, out, back or None, sale["price"], segs, source, "Ignav", now)
    f.update(seller=sale["name"], buy_url=sale["url"])
    return f, None


def check_one(w, state, save, key, now=None):
    """Look up one trip now, because a traveller asked. Returns (fare or None, message)."""
    now = now or dt.datetime.now()
    route, out, back, jaw = key.split(":")
    prefs = w.prefs()
    if bool(back) == bool(prefs.get("oneway")) or jaw or not fares.allowed(route, w.a):
        return None, "Only return trips between this trip's airports can be checked here."
    cfg, found = config(w), {}
    if ignav.left(cfg, w.run_id) < 2:
        return None, "No checks left today. fly keeps some requests for its own searches."
    try:
        fare, why = open_fare(w, cfg, found, route, out, back, now)
    except RuntimeError as exc:
        return None, f"The fare service didn't answer ({exc}). Try again later."
    # Read again just before writing: the search above can take a minute.
    book, checked, stamp = state("best_fares", {}), state("scan_checked", {}), now.isoformat(timespec="seconds")
    before = book[key]["total"] if key in book else None
    before = before and fares.landed(route, before, prefs, bool(back))
    if fare:
        fares.upsert(book, prefs, route, out, back or None, fare["total"], fare["segments"], fare["source"], "Ignav", now)
        book[key].update(seller=fare["seller"], buy_url=fare["buy_url"])
        pp = book[key]["landed_pp"]
        change = "" if before is None or before == pp else f", {'down' if pp < before else 'up'} from A${before:,.0f}"
        note = f"A${pp:,.0f} per person{change}, sold by {fare['seller']}."
        note += "" if fares.proven(book[key]) else f" {cabins.LABEL[prefs.get('cabin', 'business')]} is not confirmed on every flight."
    else:
        if key in book:
            book[key]["gone"] = stamp
        note = f"No trip that fits: {why}."
    checked[key] = {"price": state("scan_grid", {}).get(key, {}).get("price"), "at": stamp, "fits": bool(fare),
                    "fare": fare and fare["total"], "why": why}
    save("best_fares", book)
    save("scan_checked", checked)
    return fare, note


def run(w, state, save, now=None):
    now = now or dt.datetime.now()
    cfg, prefs = config(w), w.prefs()
    returns = not prefs.get("oneway")
    n = ignav.left(cfg, w.run_id)
    if n <= 0:
        return "date scan: request cap reached"
    log, grid = state("scan_log", {}), state("scan_grid", {})
    checked, book = state("scan_checked", {}), state("best_fares", {})
    marks = state("trip_marks", {})
    saved, hidden = fares.marked(marks, "star"), fares.marked(marks, "hide")
    keep = (now - dt.timedelta(days=KEEP_DAYS)).isoformat()
    grid = {
        k: g
        for k, g in grid.items()
        if g["at"] > keep and k.split(":")[1] > str(now.date()) and fares.allowed(k.split(":")[0], w.a)
    }
    checked = {k: c for k, c in checked.items() if fares.allowed(k.split(":")[0], w.a)}
    book = {k: f for k, f in book.items() if fares.allowed(f["route"], w.a)}
    best = {}
    for k, g in grid.items():
        route = k.split(":")[0]
        c = checked.get(k, {})
        if c.get("fits") is False:
            continue
        best[route] = min(best.get(route, 1e9), fares.landed(route, c.get("fare") or g["price"], prefs, returns))
    leads = {}
    for d in state("sale_leads", {}).values():
        if not fares.allowed(d["route"], w.a):
            continue
        leads[d["route"]] = max(leads.get(d["route"], ""), d["observed_at"])
    stamp = now.isoformat(timespec="seconds")
    opened = 3 * max(1, round(n / 4)) if n > 3 else 2 * (n > 1)  # opening a trip takes 2–4 requests
    scans = opens = 0
    try:
        for job in tasks(w, log, best, leads, now):
            if scans >= n - opened:
                break
            scans += 1
            o, d = job["route"].split("-")
            try:
                rows = ignav.dates(o, d, job["lo"], job["hi"], job["stay"], cfg, w.run_id)
            except RuntimeError as exc:
                if isinstance(exc, ignav.IgnavLimit):
                    raise
                w.log.append(f"Date scan {job['route']} failed ({exc})")
                continue
            log[job["key"]] = stamp
            for x in rows:
                grid[fares.key(job["route"], x["outbound_date"], x.get("return_date"))] = {"price": x["price"], "at": stamp}
        # Known good fares first when their last look is getting old, then the cheapest unopened dates.
        old = (now - dt.timedelta(days=RECHECK_DAYS)).isoformat()
        daily = (now - dt.timedelta(days=SAVED_DAYS)).isoformat()
        good = [f for f in fares.ranked(book, prefs, w.r, returns, hidden) if not f["jaw"]]
        target = float(w.r.get("green_return_max_aud_pp" if returns else "notify_max_aud_pp") or 0)
        again = [f for f in good if f["last_checked"] < daily
                 and (f["landed_pp"] <= target or fares.key(f["route"], f["out"], f["back"]) in saved)]
        again = sorted(again, key=lambda f: f["last_checked"]) + [f for f in good[:3] if f["last_checked"] < old]
        jobs = [(fares.key(f["route"], f["out"], f["back"]), f["route"], f["out"], f["back"], f["total"]) for f in again[:1]]
        last = max(checked.values(), key=lambda c: c["at"], default={})
        turn = last.get("how") != "near"
        while ignav.left(cfg, w.run_id) >= 2:  # the flights, then who sells them
            near = neighbours(book, grid, checked, prefs, w.r, now, hidden) if turn and not jobs else []
            how = "again" if jobs else "near" if near else "date"
            job = (jobs or near or [x[1:] for x in unchecked(grid, checked, prefs, now, hidden)[:1]] or [None])[0]
            if not job:
                break
            turn = turn if jobs else not turn
            jobs = []
            k, route, out, back, price = job
            opens += 1
            try:
                fare, why = open_fare(w, cfg, book, route, out, back, now)
            except RuntimeError as exc:
                if isinstance(exc, ignav.IgnavLimit):
                    raise
                w.log.append(f"Flight lookup {route} {out} failed ({exc})")
                checked[k] = {"price": price, "at": stamp, "fits": False, "fare": None, "why": "lookup failed", "how": how}
                continue
            if not fare and k in book:
                book[k]["gone"] = stamp
            checked[k] = {"price": price, "at": stamp, "fits": bool(fare), "fare": fare and fare["total"], "why": why, "how": how}
    except ignav.IgnavLimit as exc:
        w.log.append(str(exc))
    # A traveller may have checked a trip in the app meanwhile. The newer look wins.
    book |= {k: f for k, f in state("best_fares", {}).items() if f["last_checked"] > book.get(k, {}).get("last_checked", stamp)}
    checked |= {k: c for k, c in state("scan_checked", {}).items() if c["at"] > checked.get(k, {}).get("at", stamp)}
    save("scan_log", log)
    save("scan_grid", grid)
    save("scan_checked", {k: c for k, c in checked.items() if c["at"] > keep})
    save("best_fares", fares.prune(book, keep=saved))
    return f"date scan: {scans} date grids, {opens} trips opened, {len(grid)} dated prices known"
