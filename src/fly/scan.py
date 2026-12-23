"""Scan every departure date and stay length for one-ticket Australia–Europe business returns (Ignav).

Each run splits its requests between routes named in new sale posts, routes not checked lately, and more stay
lengths on the cheapest routes so far. The cheapest dates are then opened to see the actual flights.
"""

import datetime as dt

from . import fares, ignav

EUROPE = ["FRA", "AMS", "CDG", "MUC", "BER", "DUS", "MAD", "BUD", "IST", "LHR", "VIE", "MXP",
          "FCO", "BCN", "ZRH", "PRG", "WAW", "BRU", "CPH", "ATH", "ARN", "HEL", "LIS", "DUB"]
AUSTRALIA = ["SYD", "PER", "BNE", "ADL"]
RESCAN_DAYS, RECHECK_DAYS, KEEP_DAYS = 7, 3, 14


def routes(w):
    au, eu = w.a.au_airports(), w.a.europe_airports()
    main = [p for p in dict.fromkeys([*w.cfg["gateways"], *EUROPE]) if p in eu]
    out = [f"MEL-{p}" for p in main]
    out += [r for r in w.cfg.get("alternates", []) if r.split("-")[0] in au and r.split("-")[1] in eu]
    out += [f"{a}-{p}" for p in main[:3] + [x for x in ("MAD", "LHR") if x in eu] for a in AUSTRALIA if a in au]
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
    """Departure windows of at most 31 days in which both dates fit the trip."""
    delta = dt.timedelta(days=stay)
    a, b = map(dt.date.fromisoformat, prefs["out_window"])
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
    stays = spread(prefs["min_stay"] + 1, prefs["max_stay"] + 1)  # counted from departure, arriving a day later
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


def unchecked(grid, checked, prefs, now):
    """Cheapest dated prices whose flights have not been looked at since the price last moved."""
    old = (now - dt.timedelta(days=RESCAN_DAYS)).isoformat()
    rows, opened = [], {}
    for k, c in checked.items():
        opened[k.split(":")[0]] = opened.get(k.split(":")[0], 0) + (c["at"] > old)
    for k, g in grid.items():
        c = checked.get(k)
        if c and c["at"] > old and abs(g["price"] - c["price"]) <= 0.01 * c["price"]:
            continue
        route, out, back, _ = k.split(":")
        # 2% handicap per recent look, so one route with many similar dates can't take every lookup.
        rank = fares.landed(route, g["price"], prefs) * (1 + 0.02 * opened.get(route, 0))
        rows.append((rank, k, route, out, back, g["price"]))
    return sorted(rows)


def open_fare(w, cfg, book, route, out, back, now):
    """Look up the real flights for one date pair. Returns (cheapest fare that fits, reason when none does)."""
    o, d = route.split("-")
    found = ignav.itineraries([(o, d, out), (d, o, back)], cfg, w.run_id)
    why, best, unsold, looks = "no flights offered", None, [], 0
    for it in found:
        if best and it["price"] >= best[0]["price"]:
            break
        segs = [s for leg in it["legs"] for s in leg]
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
        sale = ignav.seller(it["id"], 2, cfg, w.run_id)
        if not sale:
            unsold.append(codes)
            why = "nobody selling the listed price"
        elif not best or sale["price"] < best[0]["price"]:
            best = (sale, segs)
    if not best:
        return None, why
    sale, segs = best
    source = f"https://www.google.com/travel/flights?q=business+class+{o}+to+{d}+{out}+return+{back}&curr=AUD"
    f = fares.upsert(book, w.prefs(), route, out, back, sale["price"], segs, source, "Ignav", now)
    f.update(seller=sale["name"], buy_url=sale["url"])
    return f, None


def run(w, state, save, now=None):
    now = now or dt.datetime.now()
    cfg, prefs = ignav.config(w.a.s), w.prefs()
    n = ignav.left(cfg, w.run_id)
    if n <= 0:
        return "date scan: request cap reached"
    log, grid = state("scan_log", {}), state("scan_grid", {})
    checked, book = state("scan_checked", {}), state("best_fares", {})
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
        best[route] = min(best.get(route, 1e9), fares.landed(route, c.get("fare") or g["price"], prefs))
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
                grid[fares.key(job["route"], x["outbound_date"], x["return_date"])] = {"price": x["price"], "at": stamp}
        # Known good fares first when their last look is getting old, then the cheapest unopened dates.
        old = (now - dt.timedelta(days=RECHECK_DAYS)).isoformat()
        again = [f for f in fares.ranked(book, prefs, w.r)[:3] if f["last_checked"] < old and not f["jaw"]]
        jobs = [(None, fares.key(f["route"], f["out"], f["back"]), f["route"], f["out"], f["back"], f["total"]) for f in again[:1]]
        while ignav.left(cfg, w.run_id) >= 2:  # the flights, then who sells them
            job = jobs.pop() if jobs else next(iter(unchecked(grid, checked, prefs, now)), None)
            if not job:
                break
            _, k, route, out, back, price = job
            opens += 1
            try:
                fare, why = open_fare(w, cfg, book, route, out, back, now)
            except RuntimeError as exc:
                if isinstance(exc, ignav.IgnavLimit):
                    raise
                w.log.append(f"Flight lookup {route} {out} failed ({exc})")
                checked[k] = {"price": price, "at": stamp, "fits": False, "fare": None, "why": "lookup failed"}
                continue
            if not fare and k in book:
                book[k]["gone"] = stamp
            checked[k] = {"price": price, "at": stamp, "fits": bool(fare), "fare": fare and fare["total"], "why": why}
    except ignav.IgnavLimit as exc:
        w.log.append(str(exc))
    save("scan_log", log)
    save("scan_grid", grid)
    save("scan_checked", {k: c for k, c in checked.items() if c["at"] > keep})
    save("best_fares", fares.prune(book))
    return f"date scan: {scans} date grids, {opens} trips opened, {len(grid)} dated prices known"
