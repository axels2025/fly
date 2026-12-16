---
type: source_index
---

# Source Registry

The agent decides **what to check next** from these: overdue sources (`last_checked` + `cadence_hours`) weighted by `yield_score`, which goes up when a source has produced useful offers.

```dataview
TABLE kind, cadence_hours, last_checked, yield_score FROM "Sources" WHERE type = "source"
```
