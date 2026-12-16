"""Who uses fly and how each person gets messages. Profiles live in vault/People/<Name>.md.

Frontmatter: role (admin | member), notify (telegram | email), email, searches_per_month,
copy_admin (admins also get copies of this person's alerts), invite_code (until Telegram is linked).
Telegram chat ids are kept in the Keychain (fly.telegram / chat_id for the first admin, chat_id:<Name> for others).
"""

from __future__ import annotations

import datetime as dt
import secrets as pysecrets
from dataclasses import dataclass

from . import notify, secrets
from .vault import Vault, slug

DEFAULT_SEARCHES = 6  # cash searches per person per month (award checks don't count)


@dataclass
class Person:
    name: str
    role: str = "member"
    channel: str = "telegram"
    email: str | None = None
    searches_per_month: int = DEFAULT_SEARCHES
    copy_admin: bool = False
    invite_code: str | None = None

    @property
    def admin(self) -> bool:
        return self.role == "admin"

    @property
    def chat_key(self) -> str:
        return "chat_id" if self.role == "admin" and self.name == primary_admin_name() else f"chat_id:{self.name}"

    @property
    def telegram_linked(self) -> bool:
        return secrets.has("telegram", self.chat_key)

    @property
    def reachable(self) -> bool:
        return self.telegram_linked if self.channel == "telegram" else bool(self.email)


_PRIMARY: list[str] = []


def primary_admin_name() -> str | None:
    return _PRIMARY[0] if _PRIMARY else None


def load(v: Vault) -> dict[str, Person]:
    out = {}
    for p, post in v.list("person") if (v.root / "People").exists() else []:
        out[p.stem] = Person(p.stem, post.get("role") or "member", post.get("notify") or "telegram",
                             post.get("email"), int(post.get("searches_per_month") or DEFAULT_SEARCHES),
                             bool(post.get("copy_admin")), post.get("invite_code"))
    admins = sorted(n for n, x in out.items() if x.admin)
    _PRIMARY[:] = admins[:1]
    return out


def save(v: Vault, p: Person, body: str | None = None) -> None:
    old = v.read("person", p.name)
    meta = {"role": p.role, "notify": p.channel, "email": p.email, "searches_per_month": p.searches_per_month,
            "copy_admin": p.copy_admin, "invite_code": p.invite_code}
    v.write("person", p.name, meta, body if body is not None else (old.content if old else
            f"# {p.name}\n\nUses fly for their own flight searches: see [[Watches]] owned by {p.name}.\n"))


def add(v: Vault, name: str, channel: str = "telegram", email: str | None = None, role: str = "member",
        searches: int = DEFAULT_SEARCHES) -> Person:
    name = slug(name)
    p = Person(name, role, channel, email, searches, invite_code=pysecrets.token_urlsafe(9))
    save(v, p)
    return p


def invite_link(p: Person) -> str | None:
    """t.me deep link: tapping it opens the bot with /start <code>, which links that chat to this person."""
    if not p.invite_code or not secrets.has("telegram", "bot_token"):
        return None
    me = notify.telegram_api("getMe")
    return f"https://t.me/{me['username']}?start={p.invite_code}"


def link_start(v: Vault, people: dict[str, Person], code: str, chat_id: str, first_name: str = "") -> Person | None:
    """Handle `/start <code>`: store the chat id for the person whose invite matches, clear the code."""
    for p in people.values():
        if p.invite_code and pysecrets.compare_digest(p.invite_code, code):
            secrets.set("telegram", p.chat_key, str(chat_id))
            p.invite_code = None
            save(v, p)
            v.journal(f"👋 {p.name} linked Telegram{f' ({first_name})' if first_name else ''}")
            return p
    return None


def send(settings, people: dict[str, Person], to: str, title: str, message: str, priority: str = "normal") -> str:
    """Deliver to one person on their channel. Unreachable members: the admins get it, marked as such.
    Returns a short delivery note for the journal."""
    p = people.get(to)
    admins = [x for x in people.values() if x.admin and x.name != to]
    if p and p.reachable:
        if p.channel == "email":
            notify.email_send(p.email, title, message)
        elif p.admin and p.chat_key == "chat_id":
            notify.send(settings, title, message, priority=priority)  # primary admin: all configured channels
        else:
            notify.telegram_send(title, message, priority, chat=secrets.get("telegram", p.chat_key))
        note = f"sent to {to} ({p.channel})"
        if not p.copy_admin:
            return note
        title = f"(copy for {to}) {title}"
    else:
        note = f"{to} not reachable yet → admins"
        title = f"(for {to}, not linked yet) {title}"
    for a in admins:
        if a.reachable:
            send(settings, {a.name: a}, a.name, title, message, priority)
    if not admins and not (p and p.reachable):
        notify.send(settings, title, message, priority=priority)
    return note


def handle_updates(v: Vault, state_get, state_set) -> list[str]:
    """Read new Telegram messages once: link `/start <code>` invites. Other messages are left for the listener.
    Returns journal-ready notes."""
    if not secrets.has("telegram", "bot_token"):
        return []
    alive = state_get("telegram_listener", {}).get("alive")
    if alive and (dt.datetime.now() - dt.datetime.fromisoformat(alive)).total_seconds() < 300:
        return []  # the Telegram listener is running and handles invites itself
    people = load(v)
    if not any(p.invite_code for p in people.values()):
        return []
    off = state_get("telegram_offset", {}).get("offset")
    ups = notify.telegram_api("getUpdates", {"timeout": 0, **({"offset": off} if off else {})})
    notes = []
    for u in ups:
        off = u["update_id"] + 1
        m = u.get("message") or {}
        chat, text = m.get("chat") or {}, (m.get("text") or "").strip()
        if chat.get("type") == "private" and text.startswith("/start ") and len(text) > 7:
            p = link_start(v, people, text[7:].strip(), chat["id"], chat.get("first_name", ""))
            if p:
                notify.telegram_send("fly is connected ✈️", f"Hi {p.name}! fly will send your flight alerts here. "
                                     "It only reads and tells you about prices; it never books or buys.",
                                     chat=str(chat["id"]))
                notes.append(f"{p.name} linked")
    if off:
        state_set("telegram_offset", {"offset": off})
    return notes
