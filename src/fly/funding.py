"""Price a shared requirement for two once per programme. Never move balances."""

import math
from dataclasses import dataclass
from itertools import product


@dataclass(frozen=True)
class Cost:
    cash: float
    value: float
    valid: bool
    detail: str
    deadline: str = ""


def effective(base, bonus=0, discount=0):
    if base <= 0 or bonus < 0 or bonus > 300 or not 0 <= discount < 100 or (bonus and discount):
        raise ValueError("invalid offer")
    return base * (1 - discount / 100) / (1 + bonus / 100)


def choices(account, today):
    """Each account is explicitly authorised to fund this programme. One purchase per account."""
    balance = account.get("balance")
    if balance is None or balance < 0 or not account.get("eligible"):
        return []
    if account.get("expires", "9999") < today:
        balance = 0
    # Configured linked sources include transfer ratio, minimum, block, fee and posting delay.
    ratio = account.get("ratio", 1)
    block = account.get("block", 1)
    if ratio <= 0 or block <= 0:
        return []
    value = account.get("value_per_1000")
    if balance and (value is None or value < 0):
        return []
    result = [(0, 0, 0, "", "")]
    cap = min(account.get("cap_tx", 0), max(0, account.get("cap_year", 0) - account.get("bought", 0)))
    bundles = [(0, 0, 0, "", "")]
    for tier in account.get("tiers", []):
        if not today <= tier.get("until", "") or tier.get("from", "") > today:
            continue
        if not tier.get("source", "").startswith("https://") or tier["per_1000"] <= 0 or tier.get("step", 0) <= 0:
            continue
        bonus = tier.get("bonus", 0)
        rate = effective(tier["per_1000"], bonus, tier.get("discount", 0))
        for n in range(tier["min"], min(cap, tier["max"]) + 1, tier["step"]):
            if n <= 0:
                continue
            amount = math.floor(n * (100 + bonus) / 100)
            cost = rate * n * (100 + bonus) / 100000 + tier.get("fee", 0)
            cost *= 1 + tier.get("fx_pct", 0) / 100
            if cost > 0:
                bundles.append((amount, round(cost, 2), n, tier["until"], tier["source"]))
    for amount, cash, base, expiry, source in bundles:
        units = ((balance + amount) // block) * block
        if units < account.get("minimum", 1):
            continue
        pts = math.floor(units * ratio)
        fee = account.get("transfer_fee", 0)
        if pts <= 0 or fee < 0:
            continue
        text = f"{account.get('name', 'account')} balance {balance:,}, buy {base:,}, posts in {account.get('hours', 0)}h"
        if source:
            text += f" · {source}"
        result.append((pts, cash + fee, (value or 0) / 1000, text, expiry, amount, block, ratio))
    return result


def fund(program, need, accounts, estimate, today, pax=2):
    """Require documented pooling or individually feasible redemptions for every traveller (one account each)."""
    choices_by_account = [choices(a, today) for a in accounts]
    usable = [(a, c) for a, c in zip(accounts, choices_by_account) if c]
    best = None
    for combo in product(*(c for a, c in usable)):
        if sum(c[0] for c in combo) < need:
            continue
        active = [(a, c) for (a, _), c in zip(usable, combo) if c[0]]
        pooled = all(a.get("pool") for a, c in active)
        if len(active) > 1 and not pooled and (len(active) != pax or min(c[0] for a, c in active) < need / pax):
            continue
        if pax > 1 and len(active) == 1 and not active[0][0].get("can_book_two") and not pooled:
            continue
        remaining = need
        paid = value = 0
        notes = []
        deadlines = []
        for a, c in sorted(active, key=lambda x: x[1][2] / x[1][7]):
            pts, price, unit, msg, until, bought, block, ratio = c
            use = min(remaining, pts) if pooled or len(active) == 1 else need // pax
            if not use:
                continue
            transferred = max(a.get("minimum", 1), math.ceil(use / ratio / block) * block)
            transferred = math.ceil(transferred / block) * block
            value += max(0, transferred - bought) * unit
            remaining -= use
            paid += price
            notes.append(f"{msg}, use {transferred:,}, {pts - use:,} destination-equivalent left")
            if until:
                deadlines.append(until)
        option = Cost(
            round(paid, 2),
            round(value, 2),
            True,
            f"{program} {need:,} · " + " / ".join(notes),
            min(deadlines, default=""),
        )
        if best is None or (option.cash + option.value, option.cash) < (best.cash + best.value, best.cash):
            best = option
    if best:
        return best
    return Cost(
        need * estimate / 1000, 0, False, f"{program} {need:,} · estimated only, check balances, caps and rates"
    )
