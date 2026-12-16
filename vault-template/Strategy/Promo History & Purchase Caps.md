---
type: strategy
---
# Promo History & Purchase Caps

Per program, the agent keeps `buy_cap_per_transaction`, `buy_cap_per_year` (per account), `buy_cap_note` and `promo_history` in the program note. From those it estimates:
- **cadence**: average days between promos;
- **typical best price**: median of past promo prices, A$/1000;
- **waiting risk**: chance that no equal or better promo comes before the booking deadline.

## Household experience
- **LifeMiles (the second traveller):** previously bought the maximum allowed in one promo, then more at the next promo, to reach a business redemption. It worked. Caps make multi-promo buying normal.

```dataview
TABLE buy_cap_per_transaction, buy_cap_per_year, last_promo_seen, length(promo_history) AS promos FROM "Programs" WHERE type = "program" AND sells_points = true
```
