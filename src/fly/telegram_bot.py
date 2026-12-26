"""Two-way Telegram: family add and manage their own searches by chatting with fly's bot.

Commands: /new (guided), /list, /pause N, /resume N, /remove N, /cancel, /help. `/start <code>` links an invite.
The conversation is a pure state machine (`step`), so it is tested without Telegram. `listen()` long-polls the
Bot API and runs under launchd (`fly telegram listen --install`). Read and notify only.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
import time

from . import watches

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m} | {
    m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
CABIN_WORDS = {"economy": "economy", "premium": "premium", "premium economy": "premium", "business": "business",
               "first": "first"}
HELP = ("I look for cheap flights for you and send a message when a price is at or below your limit.\n"
        "/new · add a trip\n/list · your trips and the best fares\n/pause 2 · /resume 2 · /remove 2\n/cancel · stop what "
        "we're doing\nI only read prices. I never book or buy anything.")
ADMIN_HELP = "\n\nMain trip:\n/trips · best fares now\n/check 1 · look one up now\n/save 1 · follow it"
STEPS = ["from", "to", "trip", "dates", "stay", "cabin", "pax", "max", "confirm"]
QUESTIONS = {
    "from": ("Where from? Airport codes, e.g. MEL (up to 3: MEL, AVV).", None),
    "to": ("Where to? e.g. LHR, or several: LHR, LGW.", None),
    "trip": ("Return or one way?", [["Return", "One way"]]),
    "dates": ("When could you leave? e.g. June 2027, or 2027-06-01 to 2027-06-20.", None),
    "stay": ("How long would you stay? e.g. 14-21 days.", None),
    "cabin": ("Which cabin?", [["Economy", "Premium economy"], ["Business", "First"]]),
    "pax": ("How many travellers?", [["1", "2", "3", "4"]]),
    "max": ("Tell you at or below what price per person (A$)? e.g. 1800", None),
}


def parse_dates(text: str, today: dt.date) -> tuple[str, str] | None:
    t = text.strip().lower()
    iso = re.findall(r"\d{4}-\d{2}-\d{2}", t)
    try:
        if len(iso) == 2:
            a, b = (dt.date.fromisoformat(x) for x in iso)
            return (a.isoformat(), b.isoformat()) if a <= b else None
        if len(iso) == 1:
            return iso[0], iso[0]
    except ValueError:
        return None
    m = re.fullmatch(r"([a-z]+)\s*(\d{4})?", t)
    if m and m.group(1) in MONTHS:
        mo = MONTHS[m.group(1)]
        yr = int(m.group(2)) if m.group(2) else today.year + (1 if mo < today.month else 0)
        last = calendar.monthrange(yr, mo)[1]
        return dt.date(yr, mo, 1).isoformat(), dt.date(yr, mo, last).isoformat()
    return None


def _codes(text: str) -> list[str] | None:
    items = [x.upper() for x in re.split(r"[\s,/]+", text.strip()) if x]
    return items[:3] if items and all(re.fullmatch(r"[A-Z]{3}", x) for x in items) else None


def summary(m: dict) -> str:
    cab = {"premium": "premium economy"}.get(m["cabin"], m["cabin"])
    stay = f", stay {m['stay_min']}–{m['stay_max']} days" if m["trip"] == "return" else ""
    return (f"{'/'.join(m['from'])} → {'/'.join(m['to'])}, {'return' if m['trip'] == 'return' else 'one way'}, "
            f"leave {m['depart_from']} to {m['depart_to']}{stay}, {cab}, {m['pax']} traveller"
            f"{'s' if m['pax'] > 1 else ''}, tell you at or below A${m['max_price_aud_pp']:,} per person.")


def step(state: dict | None, text: str, today: dt.date) -> tuple[dict | None, str, list | None, dict | None]:
    """One message in a /new conversation → (new state or None when finished, reply, keyboard, watch meta to save)."""
    t = (text or "").strip()
    if state is None or t.lower() in ("/new", "new"):
        st = {"step": "from", "m": {}}
        return st, "Let's set up a search. " + QUESTIONS["from"][0], None, None
    if t.lower() == "/cancel":
        return None, "OK, cancelled.", None, None
    s, m = state["step"], dict(state["m"])
    err = None
    if s in ("from", "to"):
        c = _codes(t)
        if c:
            m[s] = c
        else:
            err = "Please use 3-letter airport codes, e.g. MEL or LHR, LGW."
    elif s == "trip":
        m["trip"] = "oneway" if "one" in t.lower() else "return" if "return" in t.lower() else None
        err = None if m["trip"] else "Return or one way?"
    elif s == "dates":
        d = parse_dates(t, today)
        if d and d[1] > today.isoformat():
            m["depart_from"], m["depart_to"] = d
        else:
            err = "I didn't get that. Try 'June 2027' or '2027-06-01 to 2027-06-20' (future dates)."
    elif s == "stay":
        n = [int(x) for x in re.findall(r"\d+", t)][:2]
        if n and 0 < n[0] <= (n[-1] if len(n) > 1 else n[0]) <= 365:
            m["stay_min"], m["stay_max"] = n[0], n[-1]
        else:
            err = "How many days? e.g. 14-21."
    elif s == "cabin":
        m["cabin"] = CABIN_WORDS.get(t.lower())
        err = None if m["cabin"] else "Economy, premium economy, business or first?"
    elif s == "pax":
        if t.isdigit() and 1 <= int(t) <= 9:
            m["pax"] = int(t)
        else:
            err = "A number from 1 to 9, please."
    elif s == "max":
        n = re.sub(r"[^\d.]", "", t)
        if n and float(n) > 0:
            m["max_price_aud_pp"] = int(float(n))
        else:
            err = "A price in dollars per person, e.g. 1800."
    elif s == "confirm":
        if t.lower() in ("yes", "y", "save", "ok", "👍"):
            meta = {**m, "status": "active", "sources": ["cash", "award"]}
            return None, "Saved ✅ I'll check it at my next run and message you when a price is at or below your limit.", None, meta
        return None, "OK, not saved. /new to start again.", None, None
    if err:
        return state, err, QUESTIONS.get(s, (None, None))[1], None
    nxt = STEPS[STEPS.index(s) + 1]
    if nxt == "stay" and m.get("trip") == "oneway":
        nxt = "cabin"
    if nxt == "confirm":
        return {"step": "confirm", "m": m}, "Save this search?\n" + summary(m), [["Yes", "No"]], None
    q, kb = QUESTIONS[nxt]
    return {"step": nxt, "m": m}, q, kb, None


def list_text(items: list) -> str:
    if not items:
        return "You have no trips yet. /new to add one."
    out = []
    for i, w in enumerate(items, 1):
        res = [f"A${w.meta['best_cash_pp']:,.0f} each, {w.meta.get('best_cash_detail') or ''}" if w.meta.get("best_cash_pp") else None,
               f"points ≈A${w.meta['best_award_pp']:,.0f}" if w.meta.get("best_award_pp") else None]
        res = " · ".join(x for x in res if x) or "not found yet"
        out.append(f"{i}. {'⏸ ' if w.status == 'paused' else ''}{'/'.join(w.origins)}→{'/'.join(w.dests)} "
                   f"{w.depart[0][:7]} {w.cabin}, max A${(w.max_pp or 0):,.0f} · best {res}")
    return "\n".join(out)


# ---------------------------------------------------------------- Telegram side (network)
def _person_by_chat(folks: dict, chat_id: str):
    from . import secrets
    for p in folks.values():
        if p.channel == "telegram" and secrets.get("telegram", p.chat_key, required=False) == str(chat_id):
            return p
    return None


def trips_text(trip, n: int = 5) -> tuple[str, list[dict]]:
    """The best real trips for the main journey, one per route, numbered for /check."""
    from . import cabins, fareview, itinerary
    seen, out = set(), []
    for t in fareview.collect(trip)["returns"]:
        route = (t["from"], t["to"], t["home_from"])
        if route not in seen:
            seen.add(route)
            out.append(t)
    out = out[:n]
    lines = [f"{i}. A${t['pp']:,.0f} each · {itinerary.city(t['from'])} – {itinerary.city(t['to'])}, "
             f"{fareview.day(t['out'])} – {fareview.day(t['back'], True)} · {'/'.join(t['airlines'][:2])}"
             f"{' · ' + t['seller'] if t['seller'] else ''} · checked {fareview.ago(t['checked'])}{' ⭐' if t['mark'] == 'star' else ''}"
             for i, t in enumerate(out, 1)]
    if not lines:
        return "No real fare fits your dates and stops yet.", []
    return f"Best {cabins.name(trip.prefs()['cabin'])} trips right now, per person:\n" + "\n".join(lines) + "\n\n/check 1 · look the price up now\n/save 1 · follow it", out


def handle(v, settings, msg: dict, convo: dict) -> None:
    """One incoming private message."""
    from . import notify, people
    from .config import load_settings
    from .webapp import change_watch
    chat, text = msg.get("chat") or {}, (msg.get("text") or "").strip()
    if chat.get("type") != "private" or not text:
        return
    cid = str(chat["id"])
    folks = people.load(v)

    def reply(t, kb=None):
        payload = {"chat_id": cid, "text": t, "disable_web_page_preview": True,
                   "reply_markup": {"keyboard": kb, "one_time_keyboard": True, "resize_keyboard": True}
                   if kb else {"remove_keyboard": True}}
        notify.telegram_api("sendMessage", payload)

    if text.startswith("/start ") and len(text) > 7:
        p = people.link_start(v, folks, text[7:].strip(), cid, chat.get("first_name", ""))
        return reply(f"Hi {p.name}! You're connected ✈️\n\n{HELP}" if p else "That link has expired. Ask for a new one.")
    who = _person_by_chat(folks, cid)
    if not who:
        return reply("Hi! This is a private flight-deal bot. Ask the person who runs it for an invite link.")
    mine = [w for _, _, w in watches.load(v) if w.owner == who.name]
    cmd, *arg = text.split(maxsplit=1)
    if cmd in ("/help", "/start"):
        return reply(HELP + (ADMIN_HELP if who.admin else ""))
    if cmd in ("/trips", "/check", "/save") and who.admin:
        from . import fareview, trips
        from .agent import Agent
        trip = trips.main_trip(Agent(load_settings(), dry_run=True))  # read again: settings change while the bot runs
        if cmd == "/trips":
            answer, shown = trips_text(trip)
            convo["trips:" + cid] = [t["key"] for t in shown]  # so numbers mean the list they last saw
            return reply(answer)
        try:
            i = int(arg[0]) - 1
            if i < 0:
                raise IndexError
            key = convo["trips:" + cid][i]
        except (IndexError, ValueError, KeyError):
            return reply(f"Which one? Send /trips first, then e.g. {cmd} 1.")
        if cmd == "/save":
            try:
                return reply(fareview.set_mark(trip, key, "star"))
            except ValueError as e:
                return reply(f"Not saved: {e}.")
        reply("Checking with the sellers. This takes up to a minute.")
        return reply(fareview.check_now(trip, key))
    if cmd == "/list":
        return reply(list_text(mine))
    if cmd in ("/pause", "/resume", "/remove"):
        try:
            w = mine[int(arg[0]) - 1]
        except (IndexError, ValueError):
            return reply(f"Which one? e.g. {cmd} 1 (see /list).")
        change_watch(_AppShim(v), w.title, {"/remove": "archive"}.get(cmd, cmd[1:]), who)
        return reply({"/pause": "Paused ⏸", "/resume": "On again ▶︎", "/remove": "Removed."}[cmd])
    state = convo.get(cid)
    if state is None and cmd != "/new":
        return reply(HELP)
    new, answer, kb, meta = step(state, text, dt.date.today())
    if new is None:
        convo.pop(cid, None)
    else:
        convo[cid] = new
    if meta:
        w = watches.parse("x", {**meta, "owner": who.name})
        title = f"{who.name} · {'-'.join(w.origins)} to {'-'.join(w.dests)} · {w.depart[0][:7]} · {w.cabin}"
        meta = {**meta, "id": watches.new_id(f"{title}{time.time()}"), "name": title.split(" · ", 1)[1]}
        from .vault import slug
        v.write("watch", slug(title), {**meta, "owner": who.name}, f"# {slug(title)}\n\nSearch for [[{who.name}]], "
                "set up in Telegram.\n")
        v.journal(f"🔎 search saved by {who.name} in Telegram: [[{slug(title)}]]")
    reply(answer, kb)


class _AppShim:
    def __init__(self, v):
        self.v = v


SILENT_HOURS = 9  # three missed runs


def watchdog(last_run: str | None, warned: dict, now: dt.datetime) -> tuple[str | None, dict]:
    """The always-on bot watches the scheduled agent. One message when runs stop, one when they are back."""
    if not last_run:
        return None, warned
    quiet = (now - dt.datetime.fromisoformat(last_run[:19])).total_seconds() / 3600
    if quiet >= SILENT_HOURS and not warned.get("on"):
        return (f"⚠️ fly's searches have stopped: the last complete run was {round(quiet)} hours ago. "
                "No new fares are being checked. The Mac may have been asleep or offline. If this lasts, look at "
                "Status in the app or logs/agent.err."), {"on": True}
    if quiet < SILENT_HOURS and warned.get("on"):
        return "✅ fly is searching again.", {}
    return None, warned


def _tell_if_silent(settings) -> None:
    from . import notify
    from .agent import _set_state, _state
    old = _state("watchdog", {})
    text, new = watchdog(_state("heartbeat", {}).get("last_run"), old, dt.datetime.now())
    if text:
        notify.send(settings, "fly", text, priority="high")
        _set_state("watchdog", new)  # only once it was delivered


def listen(poll_seconds: int = 25) -> None:
    """Long-poll forever (launchd keeps it alive). Shares the update offset with the agent's invite check."""
    from . import notify
    from .agent import _set_state, _state
    from .config import load_settings
    from .vault import Vault
    s = load_settings()
    v = Vault(s)
    convo: dict = {}
    next_look = time.time() + 1200  # after a restart or wake-up, give the agent time for a run first
    while True:
        _set_state("telegram_listener", {"alive": dt.datetime.now().isoformat(timespec="seconds")})
        off = _state("telegram_offset", {}).get("offset")
        try:
            ups = notify.telegram_api("getUpdates", {"timeout": poll_seconds, **({"offset": off} if off else {})})
        except Exception:  # noqa: BLE001 - network hiccup: wait and retry
            time.sleep(10)
            continue
        if time.time() >= next_look:
            next_look = time.time() + 1200
            try:
                _tell_if_silent(s)
            except Exception as e:  # noqa: BLE001 - try again at the next look
                v.journal(f"⚠️ watchdog message failed: {type(e).__name__}")
        for u in ups:
            _set_state("telegram_offset", {"offset": u["update_id"] + 1})
            try:
                handle(v, s, u.get("message") or {}, convo)
            except Exception as e:  # noqa: BLE001 - one bad message must not stop the bot
                v.journal(f"⚠️ telegram message failed: {type(e).__name__}")
