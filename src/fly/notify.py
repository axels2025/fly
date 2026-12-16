"""Push notifications to the human: ntfy, Telegram or Pushover (one or several at once).

settings.toml [notify] provider = "telegram" or providers = ["ntfy", "telegram"].
Telegram: bot token and chat id live in Keychain (fly.telegram / bot_token, chat_id). The token is part of
every API URL, so Telegram errors are re-raised WITHOUT the URL and httpx request logging is silenced.
"""

from __future__ import annotations

import html
import logging
import re

import httpx

from . import secrets
from .config import Settings

PRIORITY = {"low": 2, "normal": 3, "high": 4, "urgent": 5}

# Tiny markup shared by all channels: **bold**, and more([...]) for details that Telegram shows collapsed
# ("tap to expand"); ntfy/Pushover/the journal get the same content as plain text.
MORE_OPEN, MORE_CLOSE = "<<more>>", "<</more>>"
BOLD = re.compile(r"\*\*(.+?)\*\*")


def more(lines: list[str]) -> str:
    return "\n".join([MORE_OPEN, *lines, MORE_CLOSE]) if lines else ""


def plain(message: str) -> str:
    out = []
    for kind, ls in _blocks(message):
        out += ls if kind == "text" else [f"  {x}" for x in ls]
    return BOLD.sub(r"\1", "\n".join(out))


def send(settings: Settings, title: str, message: str, priority: str = "normal",
         url: str | None = None, tags: list[str] | None = None) -> list[str]:
    """Send on every configured channel. Returns the failures (empty = all good); raises only if all failed."""
    errors = []
    for provider in providers(settings):
        try:
            if provider == "ntfy":
                _ntfy(settings, title, plain(message), priority, url, tags)
            elif provider == "telegram":
                telegram_send(title, message, priority, url)
            elif provider == "pushover":
                _pushover(title, plain(message), priority, url)
            else:
                raise ValueError(f"Unknown notify provider: {provider}")
        except Exception as e:  # noqa: BLE001 - one channel failing must not silence the others
            errors.append(f"{provider}: {e}")
    if errors and len(errors) == len(providers(settings)):
        raise RuntimeError("; ".join(errors))
    return errors


def providers(settings: Settings) -> list[str]:
    n = settings.notify
    p = n.get("providers") or n.get("provider") or "ntfy"
    return [p] if isinstance(p, str) else list(p)


# ---------- Telegram ----------
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx INFO logs would print the token-bearing URL
TG_LIMIT = 4000  # Telegram allows 4096 characters per message


class TelegramError(RuntimeError):
    pass


def telegram_api(method: str, payload: dict | None = None, token: str | None = None) -> dict:
    """Call the Bot API. Never lets the token escape in an exception or log."""
    token = token or secrets.get("telegram", "bot_token")
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {}, timeout=20)
        data = r.json()
    except Exception as e:  # noqa: BLE001 - any failure, re-raised without the URL
        raise TelegramError(f"Telegram {method}: {type(e).__name__}") from None
    if not data.get("ok"):
        raise TelegramError(f"Telegram {method}: {data.get('error_code')} {data.get('description', '')}")
    return data["result"]


def _tg_line(line: str) -> str:
    return BOLD.sub(r"<b>\1</b>", html.escape(line, quote=False))


def _blocks(message: str) -> list[tuple[str, list[str]]]:
    """Split a message into ("text", [line]) and ("more", [lines]) blocks."""
    blocks: list[tuple[str, list[str]]] = []
    more: list[str] | None = None
    for line in message.split("\n"):
        if line == MORE_OPEN:
            more = []
        elif line == MORE_CLOSE and more is not None:
            blocks.append(("more", more))
            more = None
        elif more is not None:
            more.append(line)
        else:
            blocks.append(("text", [line]))
    if more:
        blocks.append(("more", more))
    return blocks


def telegram_text(title: str, message: str, url: str | None = None) -> list[str]:
    """HTML message(s): bold title, **bold** spans, more() blocks as collapsed (tap to expand) quotes,
    split under Telegram's length limit without ever cutting a tag in half."""
    pieces = []
    for kind, ls in _blocks(message):
        if kind == "text":
            pieces.append(_tg_line(ls[0]) + "\n")
            continue
        cur: list[str] = []
        for line in ls:  # a very long details block becomes several collapsed quotes
            if sum(len(x) + 1 for x in cur) + len(line) > TG_LIMIT - 200:
                pieces.append("<blockquote expandable>" + "\n".join(cur) + "</blockquote>\n")
                cur = []
            cur.append(_tg_line(line)[: TG_LIMIT - 200])
        if cur:
            pieces.append("<blockquote expandable>" + "\n".join(cur) + "</blockquote>\n")
    if url:
        pieces.append(f'<a href="{html.escape(url, quote=True)}">Open</a>\n')
    chunks, cur_s = [], f"<b>{html.escape(title)}</b>\n"
    for piece in pieces:
        while len(piece) > TG_LIMIT:  # a single overlong plain line
            if cur_s.strip():
                chunks.append(cur_s)
            chunks.append(piece[:TG_LIMIT])
            piece, cur_s = piece[TG_LIMIT:], ""
        if len(cur_s) + len(piece) > TG_LIMIT:
            chunks.append(cur_s)
            cur_s = ""
        cur_s += piece
    if cur_s.strip():
        chunks.append(cur_s)
    return [c.rstrip() for c in chunks]


def telegram_send(title: str, message: str, priority: str = "normal", url: str | None = None,
                  chat: str | None = None) -> None:
    chat = chat or secrets.get("telegram", "chat_id")
    for part in telegram_text(title, message, url):
        telegram_api("sendMessage", {"chat_id": chat, "text": part, "parse_mode": "HTML",
                                     "disable_web_page_preview": True,
                                     "disable_notification": priority == "low"})  # low = silent


def email_send(to: str, title: str, message: str) -> None:
    """Plain-text email through SMTP (default Gmail with an app password). Credentials in Keychain:
    fly.email / smtp_user and fly.email / app_password; optional fly.email / smtp_host."""
    import smtplib
    from email.message import EmailMessage

    user = secrets.get("email", "smtp_user")
    host = secrets.get("email", "smtp_host", required=False) or "smtp.gmail.com"
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = f"✈️ {title}", user, to
    msg.set_content(plain(message) + "\n\n— fly (read and notify only; it never books or buys)")
    try:
        with smtplib.SMTP(host, 587, timeout=30) as s:
            s.starttls()
            s.login(user, secrets.get("email", "app_password"))
            s.send_message(msg)
    except Exception as e:  # noqa: BLE001 - re-raised without credentials
        raise RuntimeError(f"email: {type(e).__name__}") from None


def _ntfy(settings, title, message, priority, url, tags):
    # JSON publishing keeps emoji/UTF-8 in titles (HTTP headers are ASCII-only).
    body = {"topic": secrets.get("ntfy", "topic"), "title": title, "message": message,
            "priority": PRIORITY[priority]}
    if url:
        body["click"] = url
    if tags:
        body["tags"] = tags
    headers = {}
    token = secrets.get("ntfy", "token", required=False)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = httpx.post(settings.notify["ntfy_server"].rstrip("/"), json=body, headers=headers, timeout=15)
    r.raise_for_status()


def _pushover(title, message, priority, url):
    data = {
        "token": secrets.get("pushover", "app_token"),
        "user": secrets.get("pushover", "user_key"),
        "title": title,
        "message": message,
        "priority": {"low": -1, "normal": 0, "high": 1, "urgent": 1}[priority],
    }
    if url:
        data["url"] = url
    r = httpx.post("https://api.pushover.net/1/messages.json", data=data, timeout=15)
    r.raise_for_status()
