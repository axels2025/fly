"""Cash search rotation. Count searches independently of whether they returned prices."""

import calendar
import datetime as dt


def window(bounds, month):
    if not bounds:
        return None
    lo, hi = (str(d)[:10] for d in bounds)
    if month:
        first = dt.date.fromisoformat(month + "-01")
        last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
        lo, hi = max(lo, str(first)), min(hi, str(last))
    return (lo, hi) if lo <= hi else None


def gaps(prefs):
    """For each possible return gap, only request outbound dates in the intersection."""
    if not prefs["out_window"] or not prefs["back_window"]:
        return
    a, b = map(dt.date.fromisoformat, prefs["out_window"])
    c, d = map(dt.date.fromisoformat, prefs["back_window"])
    for days in range(prefs["min_stay"], prefs["max_stay"] + 1):
        delta = dt.timedelta(days=days)
        lo, hi = max(a, c - delta), min(b, d - delta)
        if lo <= hi:
            yield days, (str(lo), str(hi))


def key(item):
    return ":".join(str(item[k]) for k in ("kind", "route", "days", "jaw") if item.get(k))


def rotation(prefs, cfg, day):
    """Order each pool by expected coverage. Rotate equally good gaps across destinations."""
    ports = cfg["gateways"]
    spans = sorted(
        gaps(prefs),
        key=lambda t: ((dt.date.fromisoformat(t[1][0]) - dt.date.fromisoformat(t[1][1])).days, abs(t[0] - 163)),
    )
    if not spans:
        return
    yield "deals", {"kind": "deals", "route": "MEL,SYD"}
    for i, (days, win) in enumerate(spans):
        for j in range(len(ports)):
            port = ports[(i + j) % len(ports)]
            yield "grid", {"kind": "rt", "route": f"MEL-{port}", "days": days, "window": win}
    for port in ports:
        yield "one", {"kind": "back", "route": f"{port}-MEL"}
        yield "one", {"kind": "out", "route": f"MEL-{port}"}
    days, win = spans[day % len(spans)]
    # Probe one gateway at a time and price the two nested tickets with a buffer.
    hub = cfg["via"][(day // 7) % len(cfg["via"])]
    for route, gap in [(f"{hub}-FRA", 160), (f"MEL-{hub}", 166)]:
        if gap in dict(spans):
            yield "other", {"kind": "rt", "route": route, "days": gap, "window": dict(spans)[gap]}
    for i, port in enumerate(ports):
        yield (
            "other",
            {
                "kind": "jaw",
                "route": f"MEL-{port}",
                "jaw": ports[(i + 1) % len(ports)],
                "days": days,
                "window": win,
            },
        )
    for kind in ("eco", "pe"):
        yield "other", {"kind": kind, "route": "MEL-FRA"}
    for hub in cfg["via"]:
        for route, kind in [
            (f"{hub}-FRA", "out"),
            (f"MEL-{hub}", "out"),
            (f"FRA-{hub}", "back"),
            (f"{hub}-MEL", "back"),
        ]:
            yield "other", {"kind": kind, "route": route}
    for route in cfg["alternates"]:
        yield "other", {"kind": "rt", "route": route, "days": days, "window": win}


def due(prefs, cfg, health, used, monthly, now):
    """Weighted fair allocation with slack reserved for follow-up calls."""
    pools = {"deals": 31, "grid": 87, "one": 48, "other": 12}
    days = calendar.monthrange(now.year, now.month)[1]
    tasks = []
    for i, (pool, item) in enumerate(rotation(prefs, cfg, now.toordinal())):
        quota = max(1, round(pools[pool] * monthly / 225))
        count = used.get(pool, 0)
        if count + (2 if item["kind"] == "jaw" else 1) > quota or count >= (quota * now.day + days - 1) // days:
            continue
        ident = key(item) if pool != "other" else key({**item, "days": None})
        prev = health.get(ident, {})
        if prev.get("retry", "") > now.isoformat():
            continue
        last = prev.get("attempt", "")
        if last[:10] == str(now.date()) or (pool == "grid" and last[:7] == now.strftime("%Y-%m")):
            continue
        tasks.append((count / quota, last, i, {**item, "pool": pool, "ident": ident}))
    return [t[-1] for t in sorted(tasks)]


def record(health, item, rows, now, error=None):
    entry = health.setdefault(item.get("ident") or key(item), {})
    stamp = now.isoformat(timespec="seconds")
    entry.update(attempt=stamp, dates=len(rows), status=error or ("priced" if rows else "empty"))
    if rows:
        entry.update(
            priced=stamp,
            failures=0,
            retry="",
            covered=[[x.get("outbound_date"), x.get("return_date")] for x in rows],
        )
    else:
        failures = entry.get("failures", 0) + 1
        entry.update(
            failures=failures, retry=(now + dt.timedelta(hours=min(48, 3 * 2 ** min(4, failures)))).isoformat()
        )


def warnings(health, now):
    for ident, row in health.items():
        if row["status"] not in ("priced", "empty") and row["failures"] >= 2:
            yield f"{ident} · {row['failures']} {row['status']} checks · last price {row.get('priced', 'never')}"
        elif (
            ident.startswith(("out:MEL-", "back:"))
            and row.get("priced", "") < (now - dt.timedelta(days=7)).isoformat()
        ):
            yield f"{ident} · no price in 7 days"
