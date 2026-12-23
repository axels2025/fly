"""Live points-sale facts per program. Deterministic: no LLM, no web."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass


@dataclass
class Promo:
    program: str
    price: float  # A$ per 1,000 points, promo
    base: float | None  # A$ per 1,000 points, normal price
    best: float | None  # cheapest promo price in promo_history
    valid_to: dt.date
    source: str | None
    covered: bool  # award sweep returns space priced in this program

    @property
    def off_base(self) -> float | None:
        return 1 - self.price / self.base if self.base else None

    @property
    def days_left(self) -> int:
        return (self.valid_to - dt.date.today()).days

    def strong(self, rules: dict) -> bool:
        """At or near the best price seen, or a deep cut on the normal price."""
        share = float(rules.get("promo_alert_max_share_of_base", 0.6))
        vs_best = float(rules.get("promo_alert_max_vs_best", 1.15))
        return bool((self.base and self.price <= self.base * share) or (self.best and self.price <= self.best * vs_best))

    def key(self) -> str:
        return f"{self.program}|{self.valid_to}|{self.price:.2f}"


def _date(v) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def live(programs: dict, covered_sources: set[str], today: dt.date | None = None) -> list[Promo]:
    """programs: {title: frontmatter.Post or dict}. Returns sales still running, cheapest first."""
    today = today or dt.date.today()
    out = []
    for title, post in programs.items():
        price, valid_to = post.get("buy_price_aud_per_1000"), _date(post.get("buy_price_valid_to"))
        if not price or not valid_to or valid_to < today:
            continue
        hist = [float(h["price_aud_per_1000"]) for h in post.get("promo_history") or [] if h.get("price_aud_per_1000")]
        base = post.get("base_price_aud_per_1000")
        out.append(Promo(title, float(price), float(base) if base else None, min(hist) if hist else None, valid_to,
                         post.get("buy_price_source"), post.get("seatsaero_source") in covered_sources))
    return sorted(out, key=lambda p: p.price)


def alert_text(p: Promo, best: tuple[float, str] | None = None, target_oneway: float | None = None,
               needed: float | None = None) -> str:
    """best: cheapest one-way business trip pp that uses this program at the sale price, and its description."""
    bits = [f"💸 **{p.program}** sale · A${p.price:.2f}/1000"]
    if p.off_base:
        bits.append(f"{p.off_base:.0%} below normal A${p.base:.2f}")
    if p.best:
        bits.append(f"best seen A${p.best:.2f}")
    ends = p.valid_to.strftime("%-d %b")
    lines = [" · ".join(bits), f"   Ends {ends} ({p.days_left} day{'s' if p.days_left != 1 else ''} left, check the exact time)"]
    if best and target_oneway:
        verdict = "✅ meets" if best[0] <= target_oneway else "❌ above"
        lines.append(f"   Best trip using it: ≈A${best[0]:,.0f} pp one way, {verdict} the A${target_oneway:,.0f} target"
                     f"\n   {best[1]}")
        if needed and needed < p.price:
            lines.append(f"   This program meets the target at A${needed:.2f}/1000 or less")
    elif p.covered:
        lines.append("   No complete trip uses it in the latest award sweep.")
    if not p.covered:
        lines.append("   ⚠️ The award sweep has no prices in this program: check award costs on its own site before buying.")
    lines.append("   Buying now is speculative unless a specific award is confirmed. Read-only alert.")
    if p.source:
        lines.append(f"   {p.source}")
    return "\n".join(lines)
