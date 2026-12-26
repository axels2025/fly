"""Signing in: every person has their own passcode, set through a one-time link from the admin.

Passcodes are kept only as salted hashes in the Keychain (fly.web / passcode:<Name>). A link works once and for a
week. There is no way to sign up without one. A new passcode ends that person's earlier sign-ins.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import secrets as pysecrets

from . import secrets

MIN_LENGTH = 8
LINK_DAYS = 7


def hash_passcode(code: str, salt: bytes | None = None) -> str:
    salt = salt or pysecrets.token_bytes(16)
    return salt.hex() + "$" + hashlib.pbkdf2_hmac("sha256", code.encode(), salt, 200_000).hex()


def check_passcode(code: str, stored: str | None) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    return hmac.compare_digest(hash_passcode(code, bytes.fromhex(salt)), stored)


def stored(name: str) -> str | None:
    return secrets.get("web", f"passcode:{name}", required=False)


def ready(name: str) -> bool:
    return bool(stored(name))


def set_passcode(name: str, code: str) -> None:
    if len(code) < MIN_LENGTH:
        raise ValueError(f"use at least {MIN_LENGTH} characters")
    secrets.set("web", f"passcode:{name}", hash_passcode(code))


def forget(name: str) -> None:
    if ready(name):
        secrets.delete("web", f"passcode:{name}")


def adopt_household(admin: str | None) -> None:
    """The shared passcode from before becomes the first admin's own, and opens no other account."""
    old = secrets.get("web", "passcode", required=False)
    if admin and old and not ready(admin):
        secrets.set("web", f"passcode:{admin}", old)


def session_key(name: str, key: bytes) -> bytes:
    """Signs one person's cookie. It changes with their passcode, so a reset signs every device out."""
    mine = stored(name) or ""
    if mine and mine == secrets.get("web", "passcode", required=False):
        return key  # unchanged since the shared passcode: stay signed in
    return hmac.new(key, b"session|" + mine.encode(), hashlib.sha256).digest()


# ---------------------------------------------------------------- one-time links
def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def new_link(joins: dict, name: str, now: dt.datetime) -> tuple[dict, str]:
    """(joins to save, code). Only a hash of the code is saved. Earlier links for this person stop working."""
    code = pysecrets.token_urlsafe(24)
    live = {k: j for k, j in joins.items() if j["until"] > now.isoformat() and j["name"] != name}
    live[_digest(code)] = {"name": name, "until": (now + dt.timedelta(days=LINK_DAYS)).isoformat(timespec="seconds")}
    return live, code


def who_joins(joins: dict, code: str, now: dt.datetime) -> str | None:
    j = joins.get(_digest(code or ""))
    return j["name"] if j and j["until"] > now.isoformat() else None
