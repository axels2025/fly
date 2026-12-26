"""Edit the main trip's settings in place (the fields themselves are in forms.py): Goal notes, Decision Rules (frontmatter) and config/settings.local.toml.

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


def _flow(v) -> str:
    return yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10_000).strip().removesuffix("...").strip()


def set_map(text: str, key: str, values: dict, drop: bool = True) -> str:
    """Update a map such as `stops:` line by line. Lines whose value stays keep their comment and place.
    drop=False leaves keys that are not in values alone."""
    if not text.startswith("---\n"):
        raise ValueError("note has no frontmatter")
    end = text.index("\n---", 4)
    head, rest = text[4:end].split("\n"), text[end:]
    at = next((i for i, line in enumerate(head) if re.match(rf"{re.escape(key)}\s*:", line)), None)
    if at is None:
        head, at = [*head, f"{key}:"], len(head)
    elif not re.match(rf"{re.escape(key)}\s*:\s*(#.*)?$", head[at]):  # written on one line, or empty as {}
        old = yaml.safe_load(head[at]).get(key) or {}
        head[at : at + 1] = [f"{key}:", *(f"  {k}: {_flow(v)}" for k, v in old.items())]
    stop = at + 1
    while stop < len(head) and head[stop].startswith((" ", "#")):
        stop += 1
    left, body = dict(values), []
    for line in head[at + 1 : stop]:
        m = re.match(r"\s+(['\"]?)([^'\":#]+)\1\s*:\s*(.*)$", line)
        if not m:
            body.append(line)
            continue
        k = m[2].strip()
        if k not in left:
            body += [] if drop else [line]
            continue
        new, old = left.pop(k), (yaml.safe_load(f"x: {m[3]}") or {}).get("x")
        note = re.search(r"\s+#.*$", m[3])
        body.append(line if new == old else f"  {k}: {_flow(new)}" + (note[0] if note else ""))
    body += [f"  {k}: {_flow(v)}" for k, v in left.items()]
    return "---\n" + "\n".join(head[: at + 1] + body + head[stop:]) + rest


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
