"""Load non-secret configuration from config/settings.toml."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    raw: dict
    root: Path

    @property
    def vault_path(self) -> Path:
        p = Path(self.raw["vault"]["path"])
        return p if p.is_absolute() else self.root / p

    @property
    def llm_provider(self) -> str:
        return os.environ.get("FLY_LLM_PROVIDER", self.raw["llm"]["provider"])

    def llm(self, provider: str | None = None) -> dict:
        return self.raw["llm"][provider or self.llm_provider]

    @property
    def notify(self) -> dict:
        return self.raw["notify"]

    @property
    def agent(self) -> dict:
        return self.raw["agent"]


def load_settings(path: str | Path | None = None) -> Settings:
    path = Path(path or os.environ.get("FLY_CONFIG", ROOT / "config" / "settings.toml"))
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    local = path.with_suffix(".local.toml")
    if local.exists():
        with open(local, "rb") as f:
            _deep_merge(raw, tomllib.load(f))
    return Settings(raw=raw, root=ROOT)


def _deep_merge(base: dict, over: dict) -> None:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v
