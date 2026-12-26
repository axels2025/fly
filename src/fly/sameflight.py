"""Match complete two-adult cash searches to actual award segments."""

from __future__ import annotations

import re


def codes(airlines: str | list[str]) -> list[str]:
    """IATA codes from seats.aero's airlines field ("QR", "QF, EK", ...)."""
    text = ",".join(airlines) if isinstance(airlines, list) else str(airlines or "")
    return sorted({c for c in re.split(r"[^A-Z0-9]+", text.upper()) if len(c) == 2})


def exact(records, journeys, hours, want="business", pax=2):
    from .cash import recent
    from .cashfare import mixed_cabin

    plans = [j.plan() for j in journeys]
    if not plans or not all(plans):
        return None

    def signature(seg, number):
        return (str(seg.get(number) or "").replace(" ", "").upper(), seg["from"], seg["to"], seg["dep"][:10])

    wanted = [signature(s, "no") for p in plans for s in p.flights]
    options = []
    for f in records:
        if (
            f["pax"] != pax
            or not f["verified"]
            or not recent(f["observed_at"], hours)
            or mixed_cabin(f["segments"], want)
            or not all(x[0] for x in wanted)
        ):
            continue
        if wanted == [signature(s, "flight") for s in f["segments"]]:
            options.append(
                {
                    "price_pp": f["total_aud"] / pax + sum(j.ground_pp for j in journeys),
                    "trip": "return" if f["back_date"] else "one-way",
                    "airlines": f["carriers"],
                    "path": " → ".join([wanted[0][1]] + [x[2] for x in wanted]),
                    "dates": f["out_date"],
                }
            )
    return min(options, key=lambda x: x["price_pp"], default=None)


def discount_text(price_pp: float, ref: dict | None, rules: dict, directions: int = 1, short: bool = False) -> str:
    """'71% below the cash price of the same flights (…)' or an explicit fallback."""
    if ref and ref.get("price_pp"):
        pct = 100 * (1 - price_pp / ref["price_pp"])
        word = "below" if pct >= 0 else "ABOVE"
        if short:
            return (
                f"{abs(pct):.0f}% {word} the same flights in cash (A${ref['price_pp']:,.0f} {ref['trip']}, "
                f"{'/'.join(ref['airlines'])})"
            )
        return (
            f"{abs(pct):.0f}% {word} the cash price of the same flights: {', '.join(ref['airlines'])} "
            f"{ref['path']}, A${ref['price_pp']:,.0f} pp {ref['trip']} on Google Flights "
            f"({ref['dates']})"
        )
    bench = float(rules.get("cash_business_benchmark_aud_pp") or 4750) * directions
    lo, hi = rules.get("cash_business_return_range_aud_pp") or [7000, 12000]
    if short:
        return f"≈{100 * (1 - price_pp / bench):.0f}% below a typical fare (same flights not priced)"
    return (
        f"≈{100 * (1 - price_pp / bench):.0f}% below a typical "
        f"{'return' if directions == 2 else 'one-way'} (A${bench:,.0f}; normal returns A${lo:,}–{hi:,}). "
        "Same flights not found on Google Flights, so this is a rough guide"
    )


def pct_text(price_pp: float, ref: dict | None, rules: dict, directions: int = 1) -> str:
    """Very short form for one-line summaries: '50% off same flights' / '≈37% off typical fare'."""
    if ref and ref.get("price_pp"):
        pct = 100 * (1 - price_pp / ref["price_pp"])
        return f"{pct:.0f}% off same flights" if pct >= 0 else f"{-pct:.0f}% MORE than same flights"
    bench = float(rules.get("cash_business_benchmark_aud_pp") or 4750) * directions
    return f"≈{100 * (1 - price_pp / bench):.0f}% off typical fare"


def combine(a: dict | None, b: dict | None) -> dict | None:
    """Two one-way references (open-jaw round trip) as one."""
    if not a or not b:
        return None
    return {
        "price_pp": a["price_pp"] + b["price_pp"],
        "trip": "as separate one-way tickets",
        "airlines": sorted(set(a["airlines"]) | set(b["airlines"])),
        "path": f"{a['path']} + {b['path']}",
        "dates": f"{a['dates']} / {b['dates']}",
        "typical_pp": None,
    }


def typical_text(price_pp: float, typical_pp: list | None) -> str:
    """For cash fares: compare with Google's 'usual price' range for this route and cabin."""
    if not typical_pp:
        return ""
    lo, hi = typical_pp
    mid = (lo + hi) / 2
    return (
        f"{100 * (1 - price_pp / mid):.0f}% below what Google says this route usually costs in this class "
        f"(A${lo:,.0f}–{hi:,.0f} pp)"
    )
