"""fly's web app for one family: trips, trip settings, people. Standard library server.

Two listeners:
- home network (0.0.0.0:PORT): sign in with your first name and your own passcode (accounts.py). There is no sign-up:
  the person who runs fly sends a one-time link.
- Cloudflare Tunnel (127.0.0.1:PORT+1): the person is taken from Cloudflare Access's signed token, checked
  against the team's public keys and the application's AUD tag ([web] team_domain and access_aud in settings).
Members see their own trips and those shared with them, and change only their own; admins see and change everything.
Read and notify only: nothing here buys, transfers or books.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets as pysecrets
import socket
import threading
import time
from html import escape
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import frontmatter

from . import (
    accounts,
    cabins,
    dashboard,
    fares,
    fareview,
    forms,
    itinerary,
    main_settings,
    people,
    secrets,
    trips,
    watches,
)
from .agent import _set_state, _state
from .appstyle import CSS, ICON, JS
from .config import load_settings
from .vault import Vault, slug

SESSION_HOURS = 24 * 30
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
MAX_TRIES, LOCK_SECONDS = 8, 300  # wrong passcodes per device before a pause
MAX_TRIPS = 6  # per family member


# ---------------------------------------------------------------- auth helpers (pure, tested)
def sign(name: str, key: bytes, now: float | None = None) -> str:
    exp = int((now or time.time()) + SESSION_HOURS * 3600)
    body = f"{quote(name)}|{exp}"
    return body + "|" + hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def verify(token: str | None, key: bytes, now: float | None = None) -> str | None:
    try:
        name, exp, mac = (token or "").split("|")
    except ValueError:
        return None
    good = hmac.new(key, f"{name}|{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, mac) or int(exp) < (now or time.time()):
        return None
    return unquote(name)


def csrf(session: str, key: bytes) -> str:
    return hmac.new(key, b"csrf|" + session.encode(), hashlib.sha256).hexdigest()[:32]


def _key() -> bytes:
    if not secrets.has("web", "session_key"):
        secrets.set("web", "session_key", pysecrets.token_hex(32))
    return bytes.fromhex(secrets.get("web", "session_key"))


class Attempts:
    """Counts wrong passcodes per device, so nobody on the network can try them all."""

    def __init__(self):
        self.bad: dict[str, list[float]] = {}

    def blocked(self, ip: str, now: float | None = None) -> bool:
        now = now or time.time()
        self.bad[ip] = [t for t in self.bad.get(ip, []) if now - t < LOCK_SECONDS]
        return len(self.bad[ip]) >= MAX_TRIES

    def wrong(self, ip: str, now: float | None = None) -> None:
        self.bad.setdefault(ip, []).append(now or time.time())


class AccessVerifier:
    """Checks Cloudflare Access's Cf-Access-Jwt-Assertion header (RS256, team keys, AUD)."""

    def __init__(self, team_domain: str | None, aud: str | None):
        self.team, self.aud, self._client = team_domain, aud, None

    def email(self, token: str | None) -> str | None:
        if not (self.team and self.aud and token):
            return None
        import jwt
        if self._client is None:
            self._client = jwt.PyJWKClient(f"https://{self.team}/cdn-cgi/access/certs", cache_keys=True)
        try:
            key = self._client.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=self.aud,
                                issuer=f"https://{self.team}")
        except Exception:  # noqa: BLE001 - any invalid token is simply not signed in
            return None
        return str(claims.get("email") or "").lower() or None


# ---------------------------------------------------------------- the app
class App:
    def __init__(self):
        self.s = load_settings()
        self.v = Vault(self.s)
        web = self.s.raw.get("web") or {}
        self.access = AccessVerifier(web.get("team_domain"), web.get("access_aud"))
        self.key = _key()
        self.lock = threading.Lock()
        self.attempts = Attempts()
        people.load(self.v)
        accounts.adopt_household(people.primary_admin_name())

    def folks(self) -> dict[str, people.Person]:
        return people.load(self.v)

    def session_key(self, name: str) -> bytes:
        return accounts.session_key(name, self.key)

    def trip(self, who: people.Person, ident: str):
        """The trip if this person may see it, else None. Sets where home is for everything this request shows."""
        if ident == "main":
            agent = main_settings.fresh_agent()
            if who.admin or who.name in trips.main_shared(agent):
                return trips.main_trip(agent)
            return None
        t = next((t for t in trips.load(self.v, load_settings()) if t.id == ident), None)
        if not t or not trips.may_see(who, t):
            return None
        itinerary.set_home(t.home())
        return t


def can_edit(who: people.Person, trip) -> bool:
    return who.admin if trip.main else trips.may_edit(who, trip)


def navigation(who: people.Person | None, title: str) -> str:
    if not who:
        return ""
    links = [("/", "Main trip"), ("/trips", "All trips"), ("/people", "Family"), ("/settings", "Trip settings")]
    links = links if who.admin else [("/trips", "Trips")]
    here = lambda t: ' aria-current="page"' if t == title else ""
    return ('<nav class="nav">' + "".join(f'<a href="{u}"{here(t)}>{t}</a>' for u, t in links)
            + f'<a class="me" href="/account"{here("Account")}>{escape(who.name)}</a></nav>')


def page(title: str, body: str, who: people.Person | None, token: str = "", flash: str = "", trip: str = "",
         script: str = "") -> str:
    fl = f'<p class="flash" role="status">{escape(flash)}</p>' if flash else ""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>fly · {escape(title)}</title>{ICON}'
            f'<style>{CSS}</style></head><body data-csrf="{escape(token, quote=True)}" data-trip="{escape(trip, quote=True)}">'
            f"<main>{navigation(who, title)}{fl}{body}</main>{script}</body></html>")


def hidden(token: str, **values) -> str:
    return "".join(f'<input type="hidden" name="{k}" value="{escape(str(v), quote=True)}">' for k, v in {"csrf": token, **values}.items())


def button(token: str, action: str, label: str, css: str = "ghost", **values) -> str:
    return f'<form class="inline" method="post" action="{action}">{hidden(token, **values)}<button class="{css}">{label}</button></form>'


# ---------------------------------------------------------------- trips
def trip_state(t) -> str:
    """Why nothing is being searched, in words, or an empty text."""
    if t.watch.status == "paused":
        return "Paused"
    a, b = (dt.date.fromisoformat(x) for x in t.watch.depart)
    today = dt.date.today()
    if b <= today:
        return "These dates have passed"
    if a > today + dt.timedelta(days=watches.HORIZON_DAYS):
        return f"Airlines sell these dates from about {a - dt.timedelta(days=watches.HORIZON_DAYS):%B %Y}. Searching starts then"
    return ""


def best_line(f: dict | None, target: float | None) -> str:
    if not f:
        return '<p class="muted">No real fare yet.</p>'
    good = ' class="good"' if target and f["landed_pp"] <= target else ""
    sure = "" if fares.proven(f) else f" · {cabins.name(f.get('cabin', 'business'))} not confirmed"
    return f'<p><b{good}>{fareview.money(f["landed_pp"])}</b> per person · {escape(trips._line(f) + sure)}</p>'


def pick_best(rows: list[dict]) -> dict | None:
    return next((f for f in rows if fares.proven(f)), rows[0] if rows else None)


def trips_page(app: App, who: people.Person, token: str) -> str:
    cards, others = [], []
    if main := app.trip(who, "main"):
        p = main.prefs()
        about = (f"{itinerary.region(main.a.au_airports())} to {main.title} and back · {cabins.LABEL[p['cabin']]} · "
                 f"{cabins.travellers(p['adults'], p['children'])}")
        cards.append(f'<section class="tripcard"><h2><a href="{"/" if who.admin else "/trip?id=main"}">{escape(main.title)}</a></h2>'
                     f'<p class="muted">{escape(about)}</p>{best_line(pick_best(main.best_fares()), main.target)}</section>')
    for t in trips.load(app.v, load_settings()):
        if not trips.may_see(who, t):
            continue
        mine = t.owner == who.name
        state = trip_state(t)
        tags = " · ".join(x for x in (f"for {t.owner}" if not mine else "", state) if x)
        html = (f'<section class="tripcard"><h2><a href="/trip?id={t.id}">{escape(t.watch.name)}</a></h2>'
                f'<p class="muted">{escape(trips.summary(t))}</p>{best_line(pick_best(t.best()), t.target)}'
                + (f'<p class="small muted">{escape(tags)}</p>' if tags else "") + "</section>")
        (cards if mine or who.name in t.shared else others).append(html)
    body = "".join(cards) or "<section><p>You have no trips yet. Add one, and fly looks for real, bookable fares that fit it.</p></section>"
    if others:
        body += '<h2 class="gap">Other people\'s trips</h2>' + "".join(others)
    deaf = "" if who.reachable else (
        '<p class="flash">fly can\'t send you messages yet. <a href="/account">Connect Telegram or add your email</a>.</p>')
    return f'<header class="top"><h1>Trips</h1></header>{deaf}{body}<p><a class="btn" href="/trip/new">Add a trip</a></p>'


def trip_page(app: App, who: people.Person, t, token: str, flash: str = "") -> str:
    fv, act = fareview.collect(t), can_edit(who, t)
    fares_tab, days_tab, data = fareview.tabs(fv, t.target, act)
    lead = fareview.best(fv)
    if t.main:
        name, p = t.title, t.prefs()
        about = f"{cabins.LABEL[p['cabin']]} for {cabins.travellers(p['adults'], p['children'])}, there and back on one booking"
        note = "Shared with you. You get its fare alerts too." if not who.admin else ""
        tools = points = ""
    else:
        w = t.watch
        name, about = w.name, trips.summary(t)
        note = trip_state(t) or ("" if act else f"Shared by {t.owner}. You get its messages too.")
        tools = (f'<p class="tools"><button id="go">Search now</button> <a class="btn ghost" href="/trip/edit?id={t.id}">Change this trip</a> '
                 + button(token, "/trips/status", "Resume" if w.status == "paused" else "Pause", id=t.id, do="active" if w.status == "paused" else "paused")
                 + button(token, "/trips/status", "Remove", "quiet", id=t.id, do="archive")
                 + '</p><p id="said" class="small" role="status"></p>') if act else ""
        points = (f'<section><h2>With points</h2><p>About {fareview.money(w.meta["best_award_pp"])} per person if you bought the points today: '
                  f'{escape(str(w.meta.get("best_award_detail") or ""))}. Taxes are an estimate, and the flights have not been checked against your stops.</p></section>'
                  if w.meta.get("best_award_pp") else "")
    head = f"{fareview.money(lead['pp'])} per person is the best so far" if lead else "No real fare fits yet"
    body = f"""<header class="top"><h1>{escape(name)}</h1><p>{escape(about)}.</p><p><b>{head}</b></p>
{f"<p>{escape(note)}</p>" if note else ""}{tools}</header>
<div class="tabs" role="tablist" aria-label="Views"><button role="tab" data-tab="fares" aria-controls="t-fares">Trips</button>
<button role="tab" data-tab="days" aria-controls="t-days">When to fly</button></div>
<div class="tab" id="t-fares" role="tabpanel" aria-label="Trips">{fares_tab}{points}</div>
<div class="tab" id="t-days" role="tabpanel" aria-label="When to fly">{days_tab}</div>"""
    script = f'<script type="application/json" id="data">{fareview.script_json(data)}</script><script>{JS}</script>'
    return page(name, body, who, token if act else "", flash, t.id, script)


def trip_form(app: App, who: people.Person, token: str, t=None) -> str:
    names = list(app.folks())
    v = forms.from_watch(t.watch) if t else dict(forms.NEW)
    owner = t.owner if t else who.name
    who_for = (f'<label>For<select name="owner">{"".join(forms.option(n, n, owner) for n in names)}</select></label>' if who.admin else "")
    kind = (f'<label>Trip<select name="trip" id="kind">{forms.option("return", "Return", v["trip"])}{forms.option("oneway", "One way", v["trip"])}</select></label>')
    title = escape(t.watch.name if t else "", quote=True)
    award = "checked" if "award" in (v.get("sources") or ["award"]) else ""
    fields = forms.groups_html(forms.FAMILY, v, [n for n in names if n != owner])
    return f"""<section><h1>{"Change trip" if t else "New trip"}</h1><form method="post" action="/trips/save" class="grid" id="trip">
{hidden(token, id=t.id if t else "")}<label>Name (optional)<input name="title" value="{title}" maxlength="60" placeholder="e.g. Japan with the kids"></label>{who_for}{kind}
{fields}<label class="chk wide"><input type="checkbox" name="src_award" value="1" {award}> Also look for seats with points</label>
<div class="wide"><button>{"Save" if t else "Add trip"}</button> <a href="{f"/trip?id={t.id}" if t else "/trips"}">Cancel</a></div></form>
<p class="small muted">fly shows only real fares on one booking per direction, from a seller you can open. It never books or buys.
All trips share one search allowance, so searches take turns.</p></section>
<script>const k=document.getElementById('kind'),f=document.getElementById('trip'),h=()=>{{for(const n of ['stay_min','stay_max','back_a']){{const b=f.elements[n].closest('label,fieldset');b.hidden=k.value==='oneway';b.querySelectorAll('input').forEach(i=>i.disabled=b.hidden)}}}};k.onchange=h;h()</script>"""


def save_trip(app: App, form: dict, who: people.Person) -> tuple[str, str]:
    """Create or change a family trip. Returns (id, message)."""
    folks, g = app.folks(), lambda k: (form.get(k) or [""])[0].strip()
    old = None
    if g("id"):
        old = next(((p, post, w) for p, post, w in watches.load(app.v) if w.id == g("id")), None)
        if old is None or not (who.admin or old[2].owner == who.name):
            raise ValueError("this trip can't be changed by you")
    owner = g("owner") or (old[2].owner if old else who.name)
    if not who.admin:
        owner = who.name
    if owner not in folks:
        raise ValueError("unknown person")
    if not old and not who.admin and sum(t.owner == who.name for t in trips.load(app.v, app.s)) >= MAX_TRIPS:
        raise ValueError(f"you can have up to {MAX_TRIPS} trips. Remove one first")
    name, meta = forms.to_watch(form, owner, list(folks))
    meta["name"] = name
    if old:
        keep = {k: old[1].get(k) for k in ("created", "checked_award") if old[1].get(k)}
        meta = {**keep, **meta, "id": old[2].id, "status": old[2].status}
        meta.pop("checked_award", None)  # look for seats again with the new wishes
    else:
        meta |= {"id": pysecrets.token_hex(5), "created": dt.datetime.now().isoformat(timespec="seconds")}
    if bad := watches.problems(watches.parse("x", meta)):
        raise ValueError("; ".join(bad))
    title = base = slug(f"{owner} · {name}")
    n = 2
    while (p := app.v.path("watch", title)).exists() and not (old and p == old[0]):
        title, n = f"{base} {n}", n + 1
    app.v.write("watch", title, meta, f"# {title}\n\nTrip of [[{owner}]], set up in the app.\n")
    if old and old[0] != app.v.path("watch", title):
        old[0].unlink()
    app.v.journal(f"🔎 trip saved by {who.name}: [[{title}]]")
    odd = forms.unknown([*meta["from"], *meta["to"]])
    return meta["id"], "Saved." + (f" I don't know {', '.join(odd)}: please check the airport code." if odd else "")


def change_watch(app, title: str, action: str, who: people.Person) -> None:
    p = app.v.path("watch", title)
    if not p.exists():
        raise ValueError("trip not found")
    post = frontmatter.load(p)
    if not who.admin and post.get("owner") != who.name:
        raise ValueError("this trip can't be changed by you")
    if action == "archive":  # least destructive: moved out of the active folder, still in the vault
        dest = p.parent / "Archive"
        dest.mkdir(exist_ok=True)
        to = dest / p.name
        p.rename(to if not to.exists() else dest / f"{p.stem} {dt.datetime.now():%Y%m%d%H%M%S}.md")
    else:
        post.metadata["status"] = "paused" if action in ("pause", "paused") else "active"
        p.write_text(frontmatter.dumps(post) + "\n")
    app.v.journal(f"🔎 trip {action} by {who.name}: {title}")


# ---------------------------------------------------------------- people and accounts
CHANNELS = {"telegram": "Telegram", "email": "Email"}


def join_url(host: str, code: str) -> str:
    """A link that works from another device: 'localhost' only means something on this Mac."""
    name, _, port = (host or "").partition(":")
    if name in ("", "localhost", "127.0.0.1"):
        name = socket.gethostname()
    return f"http://{name}:{port or 8765}/join?code={code}"


def people_page(app: App, who: people.Person, token: str) -> str:
    rows = []
    owned = [t.owner for t in trips.load(app.v, app.s)]
    for p in app.folks().values():
        msgs = ("Telegram connected" if p.reachable else "Telegram not connected yet") if p.channel == "telegram" else (
            f"Email to {p.email}" if p.email else "Email, no address yet")
        me = p.name == who.name
        acts = "" if me else button(token, "/people/link", "New sign-in link", name=p.name) + button(
            token, "/people/remove", "Remove", "quiet", name=p.name)
        rows.append(f"<tr><td><b>{escape(p.name)}</b><br><span class='small muted'>{'Runs fly' if p.admin else 'Family'}</span></td>"
                    f"<td>{'Can sign in' if accounts.ready(p.name) else 'No passcode set yet'}<br><span class='small muted'>{escape(msgs)}</span></td>"
                    f"<td class=num>{owned.count(p.name)}</td><td>{acts}</td></tr>")
    return f"""<section><h2>Family</h2><table><tr><th>Name</th><th>Access</th><th class=num>Trips</th><th></th></tr>{"".join(rows)}</table>
<p class="small muted">Family members see their own trips and those shared with them. People who run fly see and change everything.
Removing someone signs them out and stops their trips. Their notes stay in the vault.</p></section>
<section><h2>Add someone</h2><form method="post" action="/people/add" class="grid">{hidden(token)}
<label>First name<input name="name" required maxlength="30"></label>
<label>Role<select name="role">{forms.option("member", "Family", "member")}{forms.option("admin", "Runs fly (sees everything)", "")}</select></label>
<div class="wide"><button>Add and get a sign-in link</button></div></form>
<p class="small muted">Nobody can join without a link from you. It works once, for {accounts.LINK_DAYS} days, and only on your home network.</p></section>"""


def link_box(name: str, url: str) -> str:
    return (f'<section><h2>Sign-in link for {escape(name)}</h2><p>Send it to {escape(name)}. It opens on your home network, and they choose '
            f'their own passcode. It works once, for {accounts.LINK_DAYS} days.</p><p><code class="link">{escape(url)}</code></p></section>')


def make_link(app: App, name: str, host: str) -> str:
    joins, code = accounts.new_link(_state("joins", {}), name, dt.datetime.now())
    _set_state("joins", joins)
    return join_url(host, code)


def add_person(app: App, form: dict, who: people.Person) -> people.Person:
    name = re.sub(r"\s+", " ", (form.get("name") or [""])[0]).strip()
    if not re.fullmatch(r"[^\W\d_](?:[\w '’-]{0,28}\w)?", name):
        raise ValueError("use a first name of up to 30 letters")
    if name.lower() in {n.lower() for n in app.folks()}:
        raise ValueError(f"{name} is already here")
    role = "admin" if (form.get("role") or [""])[0] == "admin" else "member"
    p = people.add(app.v, name, role=role)
    accounts.forget(p.name)  # left over from someone with the same name
    app.v.journal(f"👤 {who.name} added {p.name}")
    return p


def remove_person(app: App, name: str, who: people.Person) -> None:
    folks = app.folks()
    if name not in folks or name == who.name:
        raise ValueError("this person can't be removed")
    p = folks[name]
    accounts.forget(name)
    _set_state("joins", {k: j for k, j in _state("joins", {}).items() if j["name"] != name})
    if p.chat_key != "chat_id" and p.telegram_linked:
        secrets.delete("telegram", p.chat_key)
    for _, _, w in watches.load(app.v):
        if w.owner == name and w.active:
            change_watch(app, w.title, "pause", who)
    note, dest = app.v.path("person", name), app.v.root / "People" / "Archive"
    dest.mkdir(exist_ok=True)
    note.rename(dest / f"{note.stem} {dt.datetime.now():%Y-%m-%d %H%M%S}.md")
    app.v.journal(f"👤 {who.name} removed {name}")


def account_page(app: App, who: people.Person, token: str, link: str = "") -> str:
    tele = ("<p>Telegram is connected.</p>" if who.telegram_linked else
            f'<p>Open this link on your phone and press Start: <a href="{escape(link, quote=True)}">{escape(link)}</a></p>' if link.startswith("https://t.me/")
            else f"<p>Telegram is not connected yet.</p>{button(token, '/account/telegram', 'Connect Telegram')}")
    return f"""<section><h2>Messages</h2><p>fly writes to you when a fare is at or below your limit.</p>
<form method="post" action="/account/messages" class="grid">{hidden(token)}
<label>Send them by<select name="channel">{"".join(forms.option(k, x, who.channel) for k, x in CHANNELS.items())}</select></label>
<label>Email address<input type="email" name="email" value="{escape(who.email or "", quote=True)}"></label>
<div class="wide"><button>Save</button></div></form>{tele}</section>
<section><h2>Passcode</h2><form method="post" action="/account/passcode" class="grid">{hidden(token)}
<label>Current passcode<input type="password" name="old" autocomplete="current-password" required></label>
<label>New passcode<input type="password" name="new" autocomplete="new-password" minlength="{accounts.MIN_LENGTH}" required></label>
<label>New passcode again<input type="password" name="again" autocomplete="new-password" required></label>
<div class="wide"><button>Change passcode</button></div></form><p class="small muted">Changing it signs you out on your other devices.</p></section>
<p><a class="btn ghost" href="/logout">Sign out</a></p>"""


def save_messages(app: App, who: people.Person, form: dict) -> None:
    channel, email = ((form.get(k) or [""])[0].strip() for k in ("channel", "email"))
    if channel not in CHANNELS:
        raise ValueError("choose how fly should write to you")
    if email and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", email):
        raise ValueError("that is not an email address")
    if channel == "email" and not email:
        raise ValueError("an email address is needed for email messages")
    if email and any(p.email and p.email.lower() == email.lower() and p.name != who.name for p in app.folks().values()):
        raise ValueError("someone else uses that address")
    who.channel, who.email = channel, email or None
    people.save(app.v, who)


def telegram_link(app: App, who: people.Person) -> str:
    who.invite_code = pysecrets.token_urlsafe(9)
    people.save(app.v, who)
    link = people.invite_link(who)
    if not link:
        raise ValueError("Telegram is not set up for fly yet")
    return link


def settings_page(app: App, token: str) -> str:
    agent = main_settings.fresh_agent()
    values = main_settings.current(agent)
    others = [n for n, p in app.folks().items() if not p.admin]
    about = re.sub(r"\d{4}-\d\d-\d\d", lambda m: f"{dt.date.fromisoformat(m[0]):%-d %B %Y}", agent.trip_text())
    return (f"""<section><h1>Trip settings</h1><p>{escape(about[0].upper() + about[1:])}.</p>
<form method="post" action="/settings" class="grid">{hidden(token)}{forms.groups_html(forms.MAIN, values, others)}
<div class="wide"><button>Save settings</button></div></form>
<p class="small muted">Changes count from the next search and are listed in the Changelog. Prices are remembered per class: switching to
another class brings back the targets you last used there, or rough starting values. Results are kept per class and party too, so
switching back loses nothing. Points sales and sale pages are only followed closely for business class.</p></section>""")


# ---------------------------------------------------------------- HTTP
def make_handler(app: App, via_tunnel: bool):
    class H(BaseHTTPRequestHandler):
        server_version = "fly"

        def log_message(self, *a):  # quiet: no request logs with paths/cookies
            pass

        # identity ------------------------------------------------------
        def who(self) -> people.Person | None:
            folks = app.folks()
            if via_tunnel:
                email = app.access.email(self.headers.get("Cf-Access-Jwt-Assertion"))
                return next((p for p in folks.values() if p.email and p.email.lower() == email), None) if email else None
            c = SimpleCookie(self.headers.get("Cookie") or "")
            token = c["fly"].value if "fly" in c else ""
            claimed = unquote(token.split("|")[0])
            return folks.get(claimed) if claimed in folks and verify(token, app.session_key(claimed)) == claimed else None

        def token(self) -> str:
            c = SimpleCookie(self.headers.get("Cookie") or "")
            base = c["fly"].value if "fly" in c else (self.headers.get("Cf-Access-Jwt-Assertion") or "")[-40:]
            return csrf(base, app.key)

        # responses -----------------------------------------------------
        def send(self, html: str, code: int = 200, kind: str = "text/html; charset=utf-8"):
            data = html.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, value: dict, code: int = 200):
            self.send(json.dumps(value), code, kind="application/json")

        def redirect(self, to: str, cookie: str | None = None):
            self.send_response(303)
            self.send_header("Location", to)
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        def missing(self, who):
            return self.send(page("Not found", "<section><p>Not found.</p></section>", who), 404)

        def form(self) -> dict:
            n = min(int(self.headers.get("Content-Length") or 0), 100_000)
            return parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)

        def cookie(self, name: str) -> str:
            return (f"fly={sign(name, app.session_key(name))}; HttpOnly; SameSite=Strict; Path=/; "
                    f"Max-Age={SESSION_HOURS * 3600}")

        # GET -----------------------------------------------------------
        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/login" and not via_tunnel:
                return self.send(page("Sign in", """<section><h2>Sign in</h2><form method="post" action="/login" class="grid">
<label>First name<input name="name" autocomplete="username" required></label>
<label>Your passcode<input type="password" name="code" autocomplete="current-password" required></label>
<div class="wide"><button>Sign in</button></div></form><p class="small muted">Forgotten it? Ask the person who runs fly for a new link.</p></section>""", None))
            if u.path == "/join" and not via_tunnel:
                name = accounts.who_joins(_state("joins", {}), q.get("code", ""), dt.datetime.now())
                return self.send(self.join_page(name, q.get("code", "")), 200 if name else 410)
            if u.path == "/logout":  # SameSite=Strict: another site can't trigger this with your session
                return self.redirect("/cdn-cgi/access/logout" if via_tunnel else "/login",
                                     "fly=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            who = self.who()
            if not who:
                if via_tunnel:
                    return self.send(page("Not set up", "<section><h2>Not set up for you yet</h2><p>Ask the person who runs fly to add "
                                          "your email address to fly.</p></section>", None), 403)
                return self.redirect("/login")
            t, msg = self.token(), q.get("msg", "")
            if u.path == "/" and who.admin:
                return self.send(dashboard.live(main_settings.fresh_agent(), navigation(who, "Main trip"), t))
            if u.path in ("/", "/watches"):
                return self.redirect("/trips")
            if u.path == "/trips":
                return self.send(page("All trips" if who.admin else "Trips", trips_page(app, who, t), who, t, msg))
            if u.path == "/trip/new":
                return self.send(page("New trip", trip_form(app, who, t), who, t, msg))
            if u.path in ("/trip", "/trip/edit", "/fares/job"):
                trip = app.trip(who, q.get("trip" if u.path == "/fares/job" else "id", "main"))
                if not trip:
                    return self.missing(who)
                if u.path == "/fares/job":
                    return self.send_json(fareview.JOBS.get((trip.id, q.get("key", "")), {"busy": False, "text": "No check is running."}))
                if u.path == "/trip":
                    return self.send(trip_page(app, who, trip, t, msg))
                if trip.main or not can_edit(who, trip):
                    return self.missing(who)
                return self.send(page("Change trip", trip_form(app, who, t, trip), who, t, msg))
            if u.path == "/account":
                return self.send(page("Account", account_page(app, who, t, q.get("link", "")), who, t, msg))
            if u.path == "/people" and who.admin:
                return self.send(page("Family", people_page(app, who, t), who, t, msg))
            if u.path == "/settings" and who.admin:
                return self.send(page("Trip settings", settings_page(app, t), who, t, msg))
            return self.missing(who)

        def join_page(self, name: str | None, code: str, problem: str = "") -> str:
            if not name:
                return page("Link expired", "<section><h2>This link no longer works</h2><p>It may have been used already, or it is too old. "
                            "Ask the person who runs fly for a new one.</p></section>", None)
            return page("Welcome", f"""<section><h2>Hi {escape(name)}</h2><p>Choose a passcode for fly. You sign in with your first name and this passcode.</p>
<form method="post" action="/join" class="grid"><input type="hidden" name="code" value="{escape(code, quote=True)}"><input type="hidden" name="username" autocomplete="username" value="{escape(name, quote=True)}">
<label>Passcode, at least {accounts.MIN_LENGTH} characters<input type="password" name="new" autocomplete="new-password" minlength="{accounts.MIN_LENGTH}" required></label>
<label>Again<input type="password" name="again" autocomplete="new-password" required></label>
<div class="wide"><button>Start</button></div></form></section>""", None, flash=problem)

        # POST ----------------------------------------------------------
        def do_POST(self):
            u, f = urlparse(self.path), self.form()
            g = lambda k: (f.get(k) or [""])[0]
            if u.path in ("/login", "/join") and not via_tunnel:
                return self.enter(u.path, g)
            who = self.who()
            if not who or not hmac.compare_digest(g("csrf").encode(), self.token().encode()):
                return self.send(page("Expired", "<section><p>Your session expired. <a href='/'>Reload</a>.</p></section>", who), 403)
            if u.path in ("/fares/mark", "/fares/check", "/fares/search"):
                return self.fare_action(u.path, who, g)
            back = "/trips"
            try:
                with app.lock:
                    if u.path == "/trips/save":
                        back = f"/trip/edit?id={quote(g('id'))}" if g("id") else "/trip/new"
                        ident, said = save_trip(app, f, who)
                        return self.redirect(f"/trip?id={ident}&msg=" + quote(said))
                    if u.path == "/trips/status":
                        trip = app.trip(who, g("id"))
                        if not trip or trip.main or not can_edit(who, trip) or g("do") not in ("active", "paused", "archive"):
                            return self.missing(who)
                        change_watch(app, trip.title, g("do"), who)
                        gone = g("do") == "archive"
                        return self.redirect(f"/trips?msg={quote('Trip removed.')}" if gone else f"/trip?id={trip.id}&msg="
                                             + quote("Paused." if g("do") == "paused" else "On again."))
                    if u.path == "/account/messages":
                        back = "/account"
                        save_messages(app, who, f)
                        return self.redirect("/account?msg=Saved.")
                    if u.path == "/account/telegram":
                        back = "/account"
                        return self.redirect("/account?link=" + quote(telegram_link(app, who)))
                    if u.path == "/account/passcode":
                        back, ip = "/account", self.client_address[0]
                        if app.attempts.blocked(ip):
                            raise ValueError("too many wrong passcodes. Wait 5 minutes")
                        if not accounts.check_passcode(g("old"), accounts.stored(who.name)):
                            app.attempts.wrong(ip)
                            raise ValueError("the current passcode is wrong")
                        if g("new") != g("again"):
                            raise ValueError("the two new passcodes differ")
                        accounts.set_passcode(who.name, g("new"))
                        return self.redirect("/account?msg=" + quote("Passcode changed."), self.cookie(who.name))
                    if u.path == "/settings" and who.admin:
                        back = "/settings"
                        others = [n for n, p in app.folks().items() if not p.admin]
                        ch, said = main_settings.save(main_settings.fresh_agent(), f, who.name, others)
                        text = f"Saved {len(ch)} change{'s' if len(ch) != 1 else ''}." if ch else "No changes."
                        return self.redirect("/settings?msg=" + quote(text + "".join(f" Note: {x}." for x in said)))
                    if u.path in ("/people/add", "/people/link", "/people/remove") and who.admin:
                        back = "/people"
                        if u.path == "/people/remove":
                            remove_person(app, g("name"), who)
                            return self.redirect("/people?msg=" + quote(f"{g('name')} was removed."))
                        p = add_person(app, f, who) if u.path == "/people/add" else app.folks()[g("name")]
                        # Shown once, in the answer itself: a link in the address bar would stay in the browser history.
                        url = make_link(app, p.name, self.headers.get("Host") or "")
                        return self.send(page("Family", link_box(p.name, url) + people_page(app, who, self.token()), who, self.token()))
            except (ValueError, KeyError) as e:
                sep = "&" if "?" in back else "?"
                return self.redirect(f"{back}{sep}msg=" + quote(f"Not saved: {e.args[0] if e.args else e}."))
            return self.missing(who)

        def enter(self, path: str, g):
            """Sign in, or set the first passcode with a one-time link."""
            ip = self.client_address[0]
            time.sleep(0.5)  # slow down guessing
            if app.attempts.blocked(ip):
                return self.send(page("Sign in", "<section><p>Too many tries. Wait 5 minutes, then "
                                      "<a href='/login'>try again</a>.</p></section>", None), 429)
            if path == "/join":
                with app.lock:
                    joins = _state("joins", {})
                    name = accounts.who_joins(joins, g("code"), dt.datetime.now())
                    if not name or name not in app.folks():
                        app.attempts.wrong(ip)
                        return self.send(self.join_page(None, ""), 410)
                    if g("new") != g("again") or len(g("new")) < accounts.MIN_LENGTH:
                        why = "The two passcodes differ." if g("new") != g("again") else f"Use at least {accounts.MIN_LENGTH} characters."
                        return self.send(self.join_page(name, g("code"), why), 400)
                    accounts.set_passcode(name, g("new"))
                    _set_state("joins", {k: j for k, j in joins.items() if j["name"] != name})
                    app.v.journal(f"👤 {name} set a passcode")
                return self.redirect("/", self.cookie(name))
            typed = g("name").strip().lower()
            name = next((n for n in app.folks() if n.lower() == typed), None)
            if accounts.check_passcode(g("code"), accounts.stored(name) if name else None):
                return self.redirect("/", self.cookie(name))
            app.attempts.wrong(ip)
            return self.send(page("Sign in", "<section><p>Wrong name or passcode.</p><p><a href='/login'>Try again</a>"
                                  "</p></section>", None), 401)

        def fare_action(self, path: str, who, g):
            trip = app.trip(who, g("trip") or "main")
            if not trip or not can_edit(who, trip):
                return self.missing(who)
            try:
                if path == "/fares/mark":
                    with app.lock:
                        return self.send_json({"text": fareview.set_mark(trip, g("key"), g("mark"))})
                if path == "/fares/check" and not fareview.KEY.fullmatch(g("key")):
                    raise ValueError("unknown trip")
                with app.lock:
                    if not trips.allow_check(who, _state, _set_state, str(dt.date.today())):
                        raise ValueError(f"you have used your {trips.MEMBER_CHECKS} live looks for today")
                fareview.start_check(trip, g("key")) if path == "/fares/check" else fareview.start_search(trip)
                return self.send_json({"text": "Checking."})
            except ValueError as e:
                return self.send_json({"text": f"Not done: {e}."}, 400)

    return H


def serve(port: int = 8765, lan: bool = True) -> None:
    app = App()
    servers = [ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(app, via_tunnel=False))]
    if app.access.team and app.access.aud:
        servers.append(ThreadingHTTPServer(("127.0.0.1", port + 1), make_handler(app, via_tunnel=True)))
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()
