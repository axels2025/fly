---
type: program_index
---

# Programs Index

Every loyalty program of every member airline in oneworld, Star Alliance and SkyTeam, plus key non-aligned partners.

- **tier A**: strong fit for AU↔Europe or the SIN/BKK/HAN stopovers. Watched closely.
- **tier B**: useful partner currency. Watched regularly.
- **tier C**: low relevance. Checked occasionally.

The agent raises a Lead (`account_needed: true`) when an account should be opened. The humans open accounts with the shared email; the agent never does. Alliance memberships change, so the agent should verify any marked "verify".

```dataview
TABLE alliance, tier, owned, sells_points, last_promo_seen FROM "Programs" WHERE type = "program" SORT tier ASC
```
