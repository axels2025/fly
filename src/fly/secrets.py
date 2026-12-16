"""Secrets in the macOS Keychain (via `keyring`). Nothing secret ever touches disk or the vault.

Naming: service = "fly.<scope>", username = <key>. Examples:
    fly.qantas / username, fly.qantas / password, fly.qantas / member_number
    fly.openai / api_key
    fly.ntfy / topic
"""

from __future__ import annotations

import keyring

PREFIX = "fly."


def _service(scope: str) -> str:
    return f"{PREFIX}{scope.lower()}"


def get(scope: str, key: str, required: bool = True) -> str | None:
    value = keyring.get_password(_service(scope), key)
    if value is None and required:
        raise KeyError(f"Missing secret {scope}/{key}. Set it with: fly secrets set {scope} {key}")
    return value


def set(scope: str, key: str, value: str) -> None:
    keyring.set_password(_service(scope), key, value)


def delete(scope: str, key: str) -> None:
    keyring.delete_password(_service(scope), key)


def has(scope: str, key: str) -> bool:
    return keyring.get_password(_service(scope), key) is not None
