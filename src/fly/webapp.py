"""fly's small web app: dashboard, searches ("watches"), people and trip settings. Standard library server.

Two listeners:
- home network (0.0.0.0:PORT): sign in with your name and the household passcode (Keychain fly.web / passcode).
- Cloudflare Tunnel (127.0.0.1:PORT+1): the person is taken from Cloudflare Access's signed token, checked
  against the team's public keys and the application's AUD tag ([web] team_domain and access_aud in settings).
Members see and change only their own searches; admins see everything and can change settings and people.
Read and notify only: nothing here buys, transfers or books.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import secrets as pysecrets
import threading
import time
from html import escape
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import frontmatter

from . import dashboard, fareview, people, secrets, settings_edit, watches
from .appstyle import CSS, ICON
from .config import ROOT, load_settings
from .vault import Vault, slug

SESSION_HOURS = 24 * 30
CSP = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
MAX_TRIES, LOCK_SECONDS = 8, 300  # wrong passcodes per device before a pause
CABIN_LABEL = {"economy": "Economy", "premium": "Premium economy", "business": "Business", "first": "First"}


# ---------------------------------------------------------------- auth helpers (pure, tested)
def hash_passcode(code: str, salt: bytes | None = None) -> str:
    salt = salt or pysecrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", code.encode(), salt, 200_000).hex()


def check_passcode(code: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    return hmac.compare_digest(hash_passcode(code, bytes.fromhex(salt)), stored)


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


# ---------------------------------------------------------------- watch form ↔ note (pure, tested)
def watch_from_form(f: dict, owner: str) -> tuple[str, dict, list[str]]:
    """Form fields → (title, frontmatter, problems)."""
    g = lambda k, d="": (f.get(k) or [d])[0].strip()
    meta = {
        "owner": owner, "from": settings_edit.parse_value("codes", g("from")) if g("from") else [],
        "to": settings_edit.parse_value("codes", g("to")) if g("to") else [],
        "trip": "oneway" if g("trip") == "oneway" else "return",
        "depart_from": g("depart_from"), "depart_to": g("depart_to") or g("depart_from"),
        "stay_min": int(g("stay_min", "7") or 7), "stay_max": int(g("stay_max", "21") or 21),
        "cabin": g("cabin", "economy") if g("cabin") in watches.CABINS else "economy",
        "pax": max(1, min(9, int(g("pax", "1") or 1))),
        "max_price_aud_pp": int(float(g("max_price_aud_pp"))) if g("max_price_aud_pp") else None,
        "sources": [s for s in ("cash", "award") if f.get(f"src_{s}")] or ["cash", "award"],
        "status": "active",
    }
    w = watches.parse("x", meta)
    title = slug(g("title")) or slug(
        f"{owner} · {'-'.join(w.origins)} to {'-'.join(w.dests)} · {w.depart[0][:7]} · {w.cabin}")
    return title, meta, watches.problems(w)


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

    def folks(self) -> dict[str, people.Person]:
        return people.load(self.v)


def navigation(who: people.Person | None, title: str) -> str:
    if not who:
        return ""
    links = [("/", "Trips"), ("/watches", "Searches"), ("/people", "People"), ("/settings", "Trip settings")]
    links = links if who.admin else [("/watches", "Searches")]
    here = lambda t: ' aria-current="page"' if t == title else ""
    return ('<nav class="nav">' + "".join(f'<a href="{u}"{here(t)}>{t}</a>' for u, t in links)
            + f'<span class="muted">{escape(who.name)}</span><a href="/logout">Sign out</a></nav>')


def page(title: str, body: str, who: people.Person | None, token: str = "", flash: str = "") -> str:
    nav = navigation(who, title)
    fl = f'<p class="flash">{escape(flash)}</p>' if flash else ""
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>fly · {escape(title)}</title>{ICON}'
            f"<style>{CSS}</style></head><body><main>{nav}{fl}{body}</main></body></html>")


def _opt(value: str, label: str, current: str) -> str:
    return f'<option value="{escape(value)}"{" selected" if value == current else ""}>{escape(label)}</option>'


def watch_form(token: str, who: people.Person, folks: dict, m: dict | None = None, title: str = "") -> str:
    m = m or {}
    v = lambda k, d="": escape(str(m.get(k) if m.get(k) is not None else d))
    codes = lambda k: escape(", ".join(m.get(k) or []) if isinstance(m.get(k), list) else str(m.get(k) or ""))
    owner = (f'<label>For<select name="owner">{"".join(_opt(n, n, m.get("owner") or who.name) for n in folks)}'
             "</select></label>") if who.admin else ""
    src = m.get("sources") or ["cash", "award"]
    return f"""<form method="post" action="/watches/save" class="grid">
<input type="hidden" name="csrf" value="{token}"><input type="hidden" name="original" value="{escape(title)}">
{owner}
<label>From (airport codes)<input name="from" value="{codes('from')}" placeholder="MEL" required></label>
<label>To (up to 3)<input name="to" value="{codes('to')}" placeholder="LHR, LGW" required></label>
<label>Trip<select name="trip">{_opt("return", "Return", v("trip", "return"))}{_opt("oneway", "One way", v("trip"))}</select></label>
<label>Leave from<input type="date" name="depart_from" value="{v('depart_from')}" required></label>
<label>Leave by<input type="date" name="depart_to" value="{v('depart_to')}" required></label>
<label>Stay at least (days)<input type="number" name="stay_min" value="{v('stay_min', 7)}" min="1"></label>
<label>Stay at most (days)<input type="number" name="stay_max" value="{v('stay_max', 21)}" min="1"></label>
<label>Cabin<select name="cabin">{"".join(_opt(k, lab, v("cabin", "economy")) for k, lab in CABIN_LABEL.items())}</select></label>
<label>Travellers<input type="number" name="pax" value="{v('pax', 1)}" min="1" max="9"></label>
<label>Tell me at or below (A$ per person)<input type="number" name="max_price_aud_pp" value="{v('max_price_aud_pp')}" placeholder="e.g. 1800"></label>
<label class="chk"><input type="checkbox" name="src_cash" {"checked" if "cash" in src else ""}> Cash fares</label>
<label class="chk"><input type="checkbox" name="src_award" {"checked" if "award" in src else ""}> Points (bought at today's price)</label>
<label class="wide">Name (optional)<input name="title" value="{escape(title)}" placeholder="filled in for you"></label>
<div class="wide"><button>Save search</button></div></form>"""


def watches_page(app: App, who: people.Person, token: str, edit: str | None = None) -> str:
    folks = app.folks()
    rows, form_meta = [], None
    for _p, post, w in watches.load(app.v):
        if not who.admin and w.owner != who.name:
            continue
        if edit and w.title == edit:
            form_meta = post.metadata
        m = w.meta
        res = []
        if m.get("best_cash_pp"):
            res.append(f"cash ≈A${m['best_cash_pp']:,.0f} pp ({escape(str(m.get('best_cash_detail') or ''))})")
        if m.get("best_award_pp"):
            res.append(f"points ≈A${m['best_award_pp']:,.0f} pp<br><span class=small>{escape(str(m.get('best_award_detail') or ''))}</span>")
        if not res:
            res.append('<span class="muted">not checked yet</span>' if not (m.get("checked_cash") or m.get("checked_award"))
                       else '<span class="muted">nothing found yet</span>')
        if m.get("problem"):
            res.append(f'<span class="warning">⚠️ {escape(str(m["problem"]))}</span>')
        hit = w.max_pp and any(m.get(k) and m[k] <= w.max_pp for k in ("best_cash_pp", "best_award_pp"))
        act = "resume" if w.status == "paused" else "pause"
        t = escape(w.title)
        btn = lambda a, lab, cls="ghost", t=t: (f'<form class="inline" method="post" action="/watches/{a}">'
                                           f'<input type="hidden" name="csrf" value="{token}"><input type="hidden" name="title" value="{t}">'
                                           f'<button class="{cls}">{lab}</button></form>')
        rows.append(
            f"<tr><td><b>{t}</b><br><span class=small>{'/'.join(w.origins)} → {'/'.join(w.dests)} · "
            f"{'return' if w.trip == 'return' else 'one way'} · {CABIN_LABEL[w.cabin]} · {w.pax} pax · leave "
            f"{w.depart[0]} to {w.depart[1]}{f' · stay {w.stay[0]}–{w.stay[1]} d' if w.trip == 'return' else ''}</span></td>"
            f"<td class=num>{f'A${w.max_pp:,.0f}' if w.max_pp else '—'}</td>"
            f"<td class=\"{'good' if hit else ''}\">{'<br>'.join(res)}</td>"
            f"<td>{'⏸ paused' if w.status == 'paused' else '▶︎ on'}</td>"
            f'<td><a href="/watches?edit={quote(w.title)}">edit</a> {btn(act, act)} {btn("archive", "remove")}</td></tr>')
    table = ("<table><tr><th>Search</th><th>Max pp</th><th>Best found</th><th>Status</th><th></th></tr>"
             + "".join(rows) + "</table>") if rows else '<p class="muted">No searches yet. Add one below.</p>'
    usage = _usage_line(app, who)
    return (f"<section><h2>{'All searches' if who.admin else 'My searches'}</h2>{table}<p class='small muted'>{usage}</p></section>"
            f"<section><h2>{'Edit search' if form_meta else 'New search'}</h2>"
            f"{watch_form(token, who, folks, form_meta, edit if form_meta else '')}"
            "<p class='small muted'>fly checks points prices every 2 days and cash fares as often as your monthly "
            "allowance allows. You get one message each time a price at or below your limit is lower than before. "
            "fly never books or buys anything.</p></section>")


def _usage_line(app: App, who: people.Person) -> str:
    from .agent import _state
    u = _state("watch_usage", {})
    used = u.get("people", {}).get(who.name, 0) if u.get("month") == dt.date.today().strftime("%Y-%m") else 0
    return f"Cash searches this month: {used} of {who.searches_per_month}. Points checks don't count."


def people_page(app: App, token: str, flash_link: str = "") -> str:
    from .agent import _state
    u = _state("watch_usage", {})
    rows = []
    for p in app.folks().values():
        link = ""
        if p.channel == "telegram" and not p.telegram_linked:
            link = (f'<form class="inline" method="post" action="/people/invite"><input type="hidden" name="csrf" value="{token}">'
                    f'<input type="hidden" name="name" value="{escape(p.name)}"><button class="ghost">invite link</button></form>')
        state = ("✅ linked" if p.reachable else "⏳ not linked yet") if p.channel == "telegram" else (
            "✉️ " + escape(p.email or "no address"))
        used = u.get("people", {}).get(p.name, 0) if u.get("month") == dt.date.today().strftime("%Y-%m") else 0
        rows.append(f"<tr><td><b>{escape(p.name)}</b></td><td>{p.role}</td><td>{p.channel}</td><td>{state} {link}</td>"
                    f"<td class=num>{used} / {p.searches_per_month}</td></tr>")
    return (f"{flash_link}<section><h2>People</h2><table><tr><th>Name</th><th>Role</th><th>Messages</th><th>Status</th>"
            f"<th>Cash searches this month</th></tr>{''.join(rows)}</table></section>"
            f"""<section><h2>Add someone</h2><form method="post" action="/people/add" class="grid">
<input type="hidden" name="csrf" value="{token}">
<label>Name<input name="name" required></label>
<label>Messages by<select name="channel">{_opt("telegram", "Telegram (tap a link)", "telegram")}{_opt("email", "Email", "")}</select></label>
<label>Email (for email, and for signing in from outside home)<input name="email" type="email"></label>
<label>Cash searches per month<input type="number" name="searches" value="{people.DEFAULT_SEARCHES}" min="0" max="50"></label>
<label>Role<select name="role">{_opt("member", "Member (own searches only)", "member")}{_opt("admin", "Admin (everything)", "")}</select></label>
<div class="wide"><button>Add</button></div></form>
<p class="small muted">Telegram: fly gives you a personal link to send them. They install Telegram, tap the link and
press Start, and they're connected within a few hours (at the next run). Email needs fly's sending account:
<code>fly secrets set email smtp_user</code> and <code>fly secrets set email app_password</code>.</p></section>""")


def settings_page(app: App, token: str) -> str:
    rules = app.v.read("strategy", "Decision Rules").metadata
    goals = {("out" if g.get("outbound_window") else "back"): g for _, g in app.v.list("goal")}
    trip = app.s.raw.get("trip") or {}
    fields = []
    for fid, (where, key, kind) in settings_edit.FIELDS.items():
        cur = (goals.get(where, {}).get(key) if where in ("out", "back") else rules.get(key) if where == "rules"
               else trip.get(key))
        lab = escape(settings_edit.LABELS[fid])
        if kind == "dates":
            a, b = (str(x)[:10] for x in (cur or ["", ""]))
            fields.append(f'<label>{lab}<span style="display:flex;gap:6px;flex-wrap:wrap"><input type="date" name="{fid}_a" value="{a}">'
                          f'<input type="date" name="{fid}_b" value="{b}"></span></label>')
        else:
            val = ", ".join(cur) if isinstance(cur, list) else ("" if cur is None else str(cur))
            fields.append(f'<label>{lab}<input name="{fid}" value="{escape(val)}"></label>')
    return (f"""<section><h2>Trip settings · Australia ⇄ Europe, business for two</h2>
<form method="post" action="/settings" class="grid"><input type="hidden" name="csrf" value="{token}">{''.join(fields)}
<div class="wide"><button>Save settings</button></div></form>
<p class="small muted">Saved into the Goal notes, Decision Rules and config/settings.local.toml, and logged in the
Changelog. They take effect at the next run. Home stays Melbourne and two travellers for this trip; use Searches for
anything else.</p></section>""")


def save_settings(app: App, form: dict, who: str) -> list[str]:
    rules_p = app.v.path("strategy", "Decision Rules")
    goal_paths = {("out" if g.get("outbound_window") else "back"): p for p, g in app.v.list("goal")}
    trip = app.s.raw.get("trip") or {}
    changes, texts, toml_updates = [], {}, {}
    for fid, (where, key, kind) in settings_edit.FIELDS.items():
        raw = ([form.get(f"{fid}_a", [""])[0], form.get(f"{fid}_b", [""])[0]] if kind == "dates"
               else form.get(fid, [""])[0])
        if (kind == "dates" and not all(raw)) or (kind != "dates" and str(raw).strip() == ""):
            continue
        try:
            val = settings_edit.parse_value(kind, raw)
        except ValueError as e:
            raise ValueError(f"{settings_edit.LABELS[fid]}: {e}") from None
        if where == "trip":
            if val != trip.get(key):
                toml_updates[key] = val
                changes.append(f"{settings_edit.LABELS[fid]}: {trip.get(key)} → {val}")
            continue
        path = rules_p if where == "rules" else goal_paths[where]
        text = texts.get(path) or path.read_text()
        old = frontmatter.loads(text).metadata.get(key)
        old_cmp = [str(x)[:10] for x in old] if isinstance(old, list) else old
        if val != old_cmp:
            texts[path] = settings_edit.set_frontmatter(text, key, val)
            changes.append(f"{settings_edit.LABELS[fid]}: {old_cmp} → {val}")
    for path, text in texts.items():
        frontmatter.loads(text)  # must still parse before we write it
        path.write_text(text)
    if toml_updates:
        settings_edit.write_local_toml(ROOT / "config" / "settings.local.toml", "trip", toml_updates)
    if changes:
        log = app.v.root / "Changelog.md"
        log.write_text(settings_edit.changelog_entry(log.read_text(), who, changes, dt.date.today().isoformat()))
        app.v.journal(f"⚙️ settings changed by {who}: " + "; ".join(changes))
    return changes


def save_watch(app: App, form: dict, who: people.Person) -> str:
    owner = (form.get("owner") or [who.name])[0] if who.admin else who.name
    if owner not in app.folks():
        raise ValueError("unknown person")
    title, meta, bad = watch_from_form(form, owner)
    if bad:
        raise ValueError("; ".join(bad))
    original = (form.get("original") or [""])[0]
    if original:
        p = app.v.path("watch", original)
        old = frontmatter.load(p) if p.exists() else None
        if old is None or (not who.admin and old.get("owner") != who.name):
            raise ValueError("not your search")
        keep = {k: v for k, v in old.metadata.items() if k.startswith(("best_", "checked_", "alerted_"))}
        if title != original:
            p.unlink()
        meta = {**keep, **meta} if title == original else meta
    app.v.write("watch", title, meta, f"# {title}\n\nSearch for [[{owner}]], set up on the dashboard.\n")
    app.v.journal(f"🔎 search saved by {who.name}: [[{title}]]")
    return title


def change_watch(app: App, title: str, action: str, who: people.Person) -> None:
    p = app.v.path("watch", title)
    if not p.exists():
        raise ValueError("search not found")
    post = frontmatter.load(p)
    if not who.admin and post.get("owner") != who.name:
        raise ValueError("not your search")
    if action == "archive":  # least destructive: moved out of the active folder, still in the vault
        dest = p.parent / "Archive"
        dest.mkdir(exist_ok=True)
        p.rename(dest / p.name)
    else:
        post.metadata["status"] = "paused" if action == "pause" else "active"
        p.write_text(frontmatter.dumps(post) + "\n")
    app.v.journal(f"🔎 search {action}d by {who.name}: {title}")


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
            name = verify(c["fly"].value if "fly" in c else None, app.key)
            return folks.get(name) if name else None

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

        def form(self) -> dict:
            n = min(int(self.headers.get("Content-Length") or 0), 100_000)
            return parse_qs(self.rfile.read(n).decode(), keep_blank_values=True)

        # GET -----------------------------------------------------------
        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            who = self.who()
            if u.path == "/login" and not via_tunnel:
                names = "".join(_opt(n, n, "") for n in app.folks())
                return self.send(page("Sign in", f"""<section><h2>Sign in</h2><form method="post" action="/login" class="grid">
<label>Name<select name="name">{names}</select></label><label>Household passcode<input type="password" name="code" required></label>
<div class="wide"><button>Sign in</button></div></form></section>""", None))
            if u.path == "/logout":  # SameSite=Strict: another site can't trigger this with your session
                return self.redirect("/cdn-cgi/access/logout" if via_tunnel else "/login",
                                     "fly=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
            if not who:
                if via_tunnel:
                    return self.send(page("Not set up", "<section><h2>Not set up for you yet</h2><p>Ask the person who runs fly to add "
                                          "your email address to fly.</p></section>", None), 403)
                return self.redirect("/login")
            t = self.token()
            if u.path == "/" and who.admin:
                from .agent import Agent
                return self.send(dashboard.live(Agent(load_settings(), dry_run=True), navigation(who, "Trips"), t))
            if u.path == "/fares/job" and who.admin:
                job = fareview.JOBS.get((q.get("key") or [""])[0], {"busy": False, "text": "No check is running."})
                return self.send_json(job)
            if u.path in ("/", "/watches"):
                return self.send(page("Searches", watches_page(app, who, t, (q.get("edit") or [None])[0]), who, t,
                                      (q.get("msg") or [""])[0]))
            if u.path == "/people" and who.admin:
                link = (q.get("link") or [""])[0]
                box = (f'<section><h2>Invite link for {escape((q.get("for") or [""])[0])}</h2><p>Send them this link. '
                       f'They tap it in Telegram and press <b>Start</b>.</p><p><code>{escape(link)}</code></p></section>'
                       if link.startswith("https://t.me/") else "")
                return self.send(page("People", people_page(app, t, box), who, t, (q.get("msg") or [""])[0]))
            if u.path == "/settings" and who.admin:
                return self.send(page("Trip settings", settings_page(app, t), who, t, (q.get("msg") or [""])[0]))
            return self.send(page("Not found", "<p>Not found.</p>", who), 404)

        # POST ----------------------------------------------------------
        def do_POST(self):
            u = urlparse(self.path)
            f = self.form()
            if u.path == "/login" and not via_tunnel:
                name, code, ip = (f.get("name") or [""])[0], (f.get("code") or [""])[0], self.client_address[0]
                time.sleep(0.5)  # slow down guessing
                if app.attempts.blocked(ip):
                    return self.send(page("Sign in", "<section><p>Too many wrong passcodes. Wait 5 minutes, then "
                                          "<a href='/login'>try again</a>.</p></section>", None), 429)
                if name in app.folks() and check_passcode(code, secrets.get("web", "passcode", required=False)):
                    return self.redirect("/" if app.folks()[name].admin else "/watches",
                                         f"fly={sign(name, app.key)}; HttpOnly; SameSite=Strict; Path=/; "
                                         f"Max-Age={SESSION_HOURS * 3600}")
                app.attempts.wrong(ip)
                return self.send(page("Sign in", "<section><p>Wrong name or passcode.</p><p><a href='/login'>Try again</a>"
                                      "</p></section>", None), 401)
            who = self.who()
            if not who or not hmac.compare_digest((f.get("csrf") or [""])[0], self.token()):
                return self.send(page("Expired", "<p>Your session expired. <a href='/'>Reload</a>.</p>", who), 403)
            if u.path in ("/fares/mark", "/fares/check") and who.admin:
                from .agent import Agent
                agent, key = Agent(load_settings(), dry_run=True), (f.get("key") or [""])[0]
                try:
                    if u.path == "/fares/check":
                        fareview.start_check(agent, key)
                        return self.send_json({"text": "Checking."})
                    with app.lock:
                        return self.send_json({"text": fareview.set_mark(agent, key, (f.get("mark") or [""])[0])})
                except ValueError as e:
                    return self.send_json({"text": f"Not done: {e}."}, 400)
            try:
                with app.lock:
                    if u.path == "/watches/save":
                        title = save_watch(app, f, who)
                        return self.redirect("/watches?msg=" + quote(f"Saved: {title}. fly checks it at the next run."))
                    if u.path.startswith("/watches/") and u.path.split("/")[2] in ("pause", "resume", "archive"):
                        change_watch(app, (f.get("title") or [""])[0], u.path.split("/")[2], who)
                        return self.redirect("/watches?msg=" + quote("Done."))
                    if u.path == "/settings" and who.admin:
                        ch = save_settings(app, f, who.name)
                        return self.redirect("/settings?msg=" + quote(f"Saved {len(ch)} change(s)." if ch else "No changes."))
                    if u.path == "/people/add" and who.admin:
                        g = lambda k: (f.get(k) or [""])[0].strip()
                        if g("channel") == "email" and not g("email"):
                            raise ValueError("an email address is needed for email messages")
                        p = people.add(app.v, g("name"), g("channel") or "telegram", g("email") or None,
                                       g("role") or "member", int(g("searches") or people.DEFAULT_SEARCHES))
                        app.v.journal(f"👤 {who.name} added {p.name} ({p.channel})")
                        link = people.invite_link(p) if p.channel == "telegram" else None
                        return self.redirect("/people?msg=" + quote(f"Added {p.name}.")
                                             + (f"&for={quote(p.name)}&link={quote(link)}" if link else ""))
                    if u.path == "/people/invite" and who.admin:
                        p = app.folks()[(f.get("name") or [""])[0]]
                        p.invite_code = pysecrets.token_urlsafe(9)
                        people.save(app.v, p)
                        link = people.invite_link(p)
                        return self.redirect(f"/people?for={quote(p.name)}&link={quote(link or '')}")
            except (ValueError, KeyError) as e:
                back = {"/settings": "/settings", "/people/add": "/people", "/people/invite": "/people"}.get(u.path, "/watches")
                return self.redirect(f"{back}?msg=" + quote(f"Not saved: {e}"))
            return self.send(page("Not found", "<p>Not found.</p>", who), 404)

    return H


def serve(port: int = 8765, lan: bool = True) -> None:
    app = App()
    servers = [ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(app, via_tunnel=False))]
    if app.access.team and app.access.aud:
        servers.append(ThreadingHTTPServer(("127.0.0.1", port + 1), make_handler(app, via_tunnel=True)))
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    servers[0].serve_forever()
