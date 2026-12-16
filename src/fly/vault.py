"""The Obsidian vault is the agent's long-term memory and database.

Every record is a Markdown note with YAML frontmatter (machine-readable fields)
plus a human-readable body. Links use [[wikilinks]] so the graph is navigable in Obsidian.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import frontmatter

from .config import Settings

FOLDERS = {
    "goal": "00 Goal",
    "program": "Programs",
    "offer": "Offers",
    "source": "Sources",
    "strategy": "Strategy",
    "journal": "Journal",
    "lead": "Leads",
    "person": "People",
    "watch": "Watches",
}


def slug(title: str) -> str:
    return re.sub(r"[\\/:*?\"<>|#^\[\]]", "-", title).strip()


class Vault:
    def __init__(self, settings: Settings):
        self.root = settings.vault_path

    def path(self, kind: str, title: str) -> Path:
        return self.root / FOLDERS[kind] / f"{slug(title)}.md"

    def read(self, kind: str, title: str) -> frontmatter.Post | None:
        p = self.path(kind, title)
        return frontmatter.load(p) if p.exists() else None

    def write(self, kind: str, title: str, meta: dict, body: str) -> Path:
        p = self.path(kind, title)
        p.parent.mkdir(parents=True, exist_ok=True)
        post = frontmatter.Post(body, **{"type": kind, "updated": _now(), **meta})
        p.write_text(frontmatter.dumps(post) + "\n", encoding="utf-8")
        return p

    def list(self, kind: str) -> list[tuple[Path, frontmatter.Post]]:
        folder = self.root / FOLDERS[kind]
        return [(p, frontmatter.load(p)) for p in sorted(folder.glob("*.md"))]

    def journal(self, entry: str, when: dt.datetime | None = None) -> Path:
        """Append a timestamped entry to today's journal note (the agent's episodic memory)."""
        when = when or dt.datetime.now()
        p = self.root / FOLDERS["journal"] / f"{when:%Y-%m-%d}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_text(f"---\ntype: journal\ndate: {when:%Y-%m-%d}\n---\n# Journal {when:%Y-%m-%d}\n\n",
                         encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(f"- **{when:%H:%M}** {entry}\n")
        return p


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")
