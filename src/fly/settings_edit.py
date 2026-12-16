"""Edit the main trip's settings in place: Goal notes, Decision Rules (frontmatter) and config/settings.local.toml.

Frontmatter is edited line by line so comments and key order in the notes survive (a YAML round-trip would drop
them). Every change is journalled and logged in the Changelog by the caller.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import tomllib
from pathlib import Path

import yaml

# field id → (where, key, kind). where: out | back (Goal notes), rules (Decision Rules), trip (settings.local.toml)
FIELDS = {
    "outbound_window": ("out", "outbound_window", "dates"),
    "return_window": ("back", "return_window", "dates"),
    "min_stay_days": ("rules", "min_stay_days", "int"),
    "max_stay_days": ("rules", "max_stay_days", "int"),
    "green_return_max_aud_pp": ("rules", "green_return_max_aud_pp", "int"),
    "notify_max_aud_pp": ("rules", "notify_max_aud_pp", "int"),
    "telegram_max_aud_pp": ("rules", "telegram_max_aud_pp", "int"),
    "promo_alert_max_share_of_base": ("rules", "promo_alert_max_share_of_base", "float"),
    "promo_alert_max_vs_best": ("rules", "promo_alert_max_vs_best", "float"),
    "gateways": ("trip", "gateways", "codes"),
    "alternates": ("trip", "alternates", "routes"),
    "via": ("trip", "via", "codes"),
    "watch_return_pp": ("trip", "watch_return_pp", "int"),
}
LABELS = {
    "outbound_window": "Outbound: earliest and latest departure",
    "return_window": "Return: earliest and latest departure",
    "min_stay_days": "Shortest stay (days)",
    "max_stay_days": "Longest stay (days)",
    "green_return_max_aud_pp": "🟢 Target: return per person (A$)",
    "notify_max_aud_pp": "🟢 Target: one way per person (A$)",
    "telegram_max_aud_pp": "Daily message lists trips up to (A$ pp one way)",
    "promo_alert_max_share_of_base": "Sale alert when price ≤ this share of normal (0.6 = 60%)",
    "promo_alert_max_vs_best": "…or within this factor of the best sale seen (1.15 = 15%)",
    "gateways": "European gateways for cash searches",
    "alternates": "Other routes to check (e.g. MEL-MUC)",
    "via": "Asian hubs for split trips",
    "watch_return_pp": "Cash watch: show returns up to (A$ pp)",
}


def parse_value(kind: str, raw) -> object:
    """Form input → typed value. Raises ValueError with a readable message."""
    if kind == "dates":
        a, b = (str(x).strip() for x in raw)
        da, db = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        if db < da:
            raise ValueError("the latest date is before the earliest")
        return [a, b]
    if kind == "int":
        v = int(float(str(raw).strip()))
        if v < 0:
            raise ValueError("must be 0 or more")
        return v
    if kind == "float":
        v = float(str(raw).strip())
        if not 0 < v < 10:
            raise ValueError("must be between 0 and 10")
        return v
    items = [x.strip().upper() for x in re.split(r"[\s,]+", str(raw)) if x.strip()]
    pat = r"[A-Z]{3}" if kind == "codes" else r"[A-Z]{3}-[A-Z]{3}"
    bad = [x for x in items if not re.fullmatch(pat, x)]
    if bad:
        raise ValueError(f"not {'airport codes' if kind == 'codes' else 'routes like MEL-MUC'}: {', '.join(bad)}")
    return items


def set_frontmatter(text: str, key: str, value) -> str:
    """Replace (or add) one top-level key in a note's frontmatter, keeping every other line as it is."""
    if not text.startswith("---\n"):
        raise ValueError("note has no frontmatter")
    end = text.index("\n---", 4)
    head, rest = text[4:end].split("\n"), text[end:]
    block = yaml.safe_dump({key: value}, allow_unicode=True, sort_keys=False, default_flow_style=False).rstrip()
    out, i, done = [], 0, False
    while i < len(head):
        line = head[i]
        if re.match(rf"{re.escape(key)}\s*:", line):
            comment = re.search(r"\s+#.*$", line) if not isinstance(value, list) else None
            out.append(block + (comment.group(0) if comment else ""))
            i += 1
            while i < len(head) and (head[i].startswith(("- ", "  ")) or head[i] == "-"):
                i += 1
            done = True
            continue
        out.append(line)
        i += 1
    if not done:
        out.append(block)
    return "---\n" + "\n".join(out) + rest


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def write_local_toml(path: Path, section: str, updates: dict) -> None:
    """Merge updates into one table of settings.local.toml (fly owns this file; it is gitignored)."""
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    data.setdefault(section, {}).update(updates)
    lines = ["# Written by fly's settings page. Overrides config/settings.toml. Not in git.", ""]
    for table, values in data.items():
        if not isinstance(values, dict):
            continue
        lines.append(f"[{table}]")
        lines += [f"{k} = {_toml_value(v)}" for k, v in values.items() if not isinstance(v, dict)]
        lines.append("")
    path.write_text("\n".join(lines))


def changelog_entry(text: str, who: str, changes: list[str], today: str) -> str:
    """Add the changes under today's 'Settings changed' heading (created if missing), newest first."""
    head = f"## {today} · Settings changed on the dashboard"
    bullets = "".join(f"- {who}: {c}\n" for c in changes)
    if head in text:
        i = text.index(head) + len(head) + 1
        return text[:i] + "\n" + bullets + text[i:].lstrip("\n")
    i = text.index("# Changelog\n") + len("# Changelog\n")
    return text[:i] + f"\n{head}\n\n{bullets}" + text[i:]
