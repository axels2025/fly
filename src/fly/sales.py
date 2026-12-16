"""Public sale headlines are prompts for a search, never proof of a fare."""

import datetime as dt
import hashlib
from urllib.parse import urlparse

import feedparser
import httpx

from . import llm

PAGES = {
    "Beat That Flight Melbourne": "https://www.beatthatflight.com.au/deals?city=melbourne",
    "Premium Flights Australia": "https://premium-flights.com/category/cheap-business-class-flights/business-class-deals-from-australia/",
    "Premium Flights Asia": "https://premium-flights.com/category/cheap-business-class-flights/business-class-deals-from-asia/",
    "FirstClass China Southern": "https://firstclass.com.au/airfare/china-southern-to-europe",
    "FirstClass China Eastern": "https://www.firstclass.com.au/airfare/china-eastern-business-class-to-europe",
    "Flat Beds Oman Air": "https://www.flatbeds.com.au/deals/oman-air-business-class-europe/",
    "Flat Beds Europe": "https://www.flatbeds.com.au/deals/?destination=Europe",
    "RoundAbout Oman Air": "https://roundabouttravel.com.au/deals/oman-air-multi-stop-airfare/",
}


def applicable(d, prefs, today):
    if d.get("sale_ends") and d["sale_ends"] < today:
        return False
    a, b = prefs["back_window" if d.get("inbound") else "out_window"]
    if d.get("travel_from") and d["travel_from"] > b:
        return False
    if d.get("travel_to") and d["travel_to"] < a:
        return False
    if d.get("trip") == "return":
        if d.get("max_stay_days") and d["max_stay_days"] < prefs["min_stay"]:
            return False
        if d.get("complete_by") and d["complete_by"] < prefs["back_window"][0]:
            return False
        if d.get("return_date") and not prefs["back_window"][0] <= d["return_date"] <= prefs["back_window"][1]:
            return False
    return True


def poll(w, feeds, state, save, observe, read, gate, validate, system, ua):
    seen, queue, status = state("cash_feed_seen", {}), state("cash_queue", []), state("sale_sources", {})
    leads = state("sale_leads", {})
    now = dt.datetime.now()
    stamp, today = now.isoformat(timespec="seconds"), str(now.date())
    prefs = w.prefs()
    new = 0
    for name, url in {**feeds, **PAGES}.items():
        try:
            if status.get(name, {}).get("error") == "Manual check required":
                continue
            if name in PAGES:
                if status.get(name, {}).get("ok", "")[:10] == today:
                    continue
                body = read(url, 12000)
                if len(body) < 200 or "captcha" in body.lower() or "verify you are human" in body.lower():
                    raise ValueError("manual check needed")
                guid = url + "#" + hashlib.sha256(body.encode()).hexdigest()[:16]
                entries = [(guid, name, body, url)]
            else:
                response = httpx.get(url, headers={"User-Agent": ua}, timeout=12, follow_redirects=True)
                response.raise_for_status()
                feed = feedparser.parse(response.content)
                if not feed.entries:
                    raise ValueError("empty feed")
                entries = [
                    (e.get("id") or e.get("link"), e.get("title", ""), e.get("summary", ""), e.get("link"))
                    for e in feed.entries[:30]
                ]
            for guid, title, summary, link in entries:
                if not guid or guid in seen or (link and urlparse(link).scheme != "https"):
                    continue
                if name not in PAGES and not gate(title, summary, name):
                    seen[guid] = stamp
                    continue
                if name not in PAGES and link and urlparse(link).hostname == urlparse(url).hostname:
                    try:
                        summary = read(link)
                    except httpx.HTTPError:
                        pass
                if "captcha" in summary.lower() or "verify you are human" in summary.lower():
                    raise ValueError("manual check needed")
                data = llm.chat_json(
                    w.a.s,
                    system,
                    f"Today {today}. Windows {prefs['out_window']} and "
                    f"{prefs['back_window']}. TITLE {title}\nPOST {summary[:12000]}",
                )
                if not isinstance(data.get("deals"), list):
                    raise TypeError("invalid extraction")
                for raw in data["deals"][:10]:
                    d = validate(raw) if isinstance(raw, dict) else None
                    if not d or d["cabin"] not in ("business", "unknown"):
                        continue
                    d.update(
                        kind="feed",
                        source=link or url,
                        feed=name,
                        observed_at=stamp,
                        verified=False,
                        title=title[:120],
                        inbound=bool(set(d["origins"]) & set(w.a.europe_airports())),
                    )
                    if not applicable(d, prefs, today):
                        continue
                    observe(d)
                    for item in w._triggers(d):
                        if not w.prepare(item):
                            continue
                        ident = f"{name} {item['route']} {d['carrier']} {d.get('travel_from')}"
                        leads[ident] = {**d, "route": item["route"]}
                        if not any(
                            x.get("claim_id") == ident
                            or (
                                x.get("claim")
                                and x["route"] == item["route"]
                                and x.get("window") == item.get("window")
                            )
                            for x in queue
                        ):
                            queue.append(
                                {
                                    **item,
                                    "claim_id": ident,
                                    "expires": d.get("sale_ends") or str(now.date() + dt.timedelta(days=2)),
                                }
                            )
                        new += 1
                seen[guid] = stamp
            status[name] = {"ok": stamp}
        except Exception as exc:  # noqa: BLE001 - isolate sources
            status[name] = {"error": type(exc).__name__, "at": stamp}
            if "manual check needed" in str(exc):
                status[name]["error"] = "Manual check required"
                w.log.append(f"Manual verification required for {name}")
            w.log.append(f"{name} needs checking ({type(exc).__name__})")
    save("sale_sources", status)
    save("cash_feed_seen", dict(list(seen.items())[-2000:]))
    save(
        "sale_leads",
        {
            k: d
            for k, d in leads.items()
            if applicable(d, prefs, today) and d["observed_at"] >= (now - dt.timedelta(days=7)).isoformat()
        },
    )
    save("cash_queue", queue)
    return new
