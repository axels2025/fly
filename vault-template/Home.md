---
type: index
---
# ✈️ fly — mission control

📖 [[About fly]] — what it does and how · ✅ [[To do]] · 📝 [[Changelog]] · 🗓️ latest summary in `Weekly/` · 🎫 `Awards/Award Space Latest`

The agent's long-term memory. Humans read it; the agent reads **and** writes it.

- 🎯 Goals: [[Trip 2027-04 Australia → Europe]] · [[Trip 2027-09 Europe → Australia]]
- 💳 Programs: [[Qantas Frequent Flyer]] · [[KrisFlyer]] · [[Velocity]] · all programs: [[_Programs Index]]
- 🔎 Where to look: `Sources/` (see [[Source Registry]])
- 🧠 How to think: [[Decision Rules]] · [[Acquisition Avenues]] · [[Cash Fare Benchmarks]]
- 💡 Open leads: `Leads/` · Offers found: `Offers/`
- 📓 What happened: `Journal/` (one note per day)

## Folder schema
| Folder | One note per… | Key frontmatter |
|---|---|---|
| 00 Goal | trip objective | travellers, origins, destinations, window, cabin, status |
| Programs | loyalty program | owned, balance, balance_checked, buy_points_base_rate, transfer_partners |
| Offers | concrete offer seen | program, kind, bonus_pct, cost_per_point_aud, valid_from, valid_to, score, notified |
| Sources | place to check | url, kind, cadence_hours, last_checked, yield_score |
| Leads | idea worth investigating | status (open/investigating/dead/acted), priority |
| Strategy | durable reasoning | — |
| Journal | day | — (append-only log of every agent run) |
| People | person who uses fly | role (admin/member), notify (telegram/email), email, searches_per_month, copy_admin |
| Watches | flexible search (anyone's) | owner, from, to, trip, depart_from/to, stay_min/max, cabin, pax, max_price_aud_pp, sources, status; fly adds best_cash_*, best_award_*, checked_* |
