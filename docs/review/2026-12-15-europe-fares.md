# Finding two business seats to Europe in April and home in September 2027

Review of fly at `2293506` · 15 December 2026, Melbourne · All prices in Australian dollars per person unless marked otherwise

**Make the cheapest feasible trip for two the main result.** Keep the A$5,000 return target (A$10,000 together) and A$2,500 one-way alert. Search cash returns first, then let points and combinations beat them. I found no confirmed pair at the target. I would defer buying points on this evidence.

I used 5–30 April and 15–30 September as the primary search, retaining the existing earliest dates and 150–180 day stay. The goal notes also allow May and October–November. Show those separately. If earlier September is acceptable, include it as a second search. Do not let a fare override a hard stay limit. No credit-card products, automatic purchases, transfers or bookings are needed.

## What the current system can tell you

| Evidence on 15 December | Return per person | For two | What it means |
|---|---:|---:|---|
| Saved best award pair | A$6,945 | A$13,890 | Leaves 2 May and comes back 2 November. Outside the requested months. |
| Replay of ranked awards limited to April and September | A$7,081 | A$14,162 | Leaves 19 April via Doha to Istanbul, returns from Rome on 21 September via Bangkok and Sydney. Both return awards use A$600 tax estimates. |
| Latest scheduled Melbourne–Frankfurt cash return calendar | A$10,560.50 | A$21,121 | 10 April to 22 September. Lowest of just 14 dates in scope on this route. Calendar result only. |

I reproduced the saved winner offline using the 15:10 award snapshot, the existing detail cache and the project's prices. I disabled network lookups and state writes, then filtered the 1,780 ranked journeys by first departure month before calling `round_trips` again. This retains the existing pruning and 15 September cutoff. The result describes the existing ranking and may miss cheaper trips. None of the 115 September journeys in that filtered replay had both a flight plan and detail taxes applied for every leg. Some useful detail was already on disk but never applied to those journeys.

### Cash leads to check first

- [FirstClass lists China Eastern from Melbourne to Paris](https://www.firstclass.com.au/airfare/china-eastern-business-class-to-europe) from **A$6,135 return**, including taxes, on selected dates. It lists a six-month maximum stay, a 31 December 2026 sale end and 120 days' advance purchase. On 15 December the earliest qualifying departure by simple date subtraction is 14 April. Try **15 April–20 September** and **22 April–27 September**. Those departures reach 120 days on **16 and 23 December** respectively. Confirm the ticketing cutoff, two seats and the actual fare. No payment discount assumed.
- [Flat Beds lists Oman Air and partners](https://www.flatbeds.com.au/deals/oman-air-business-class-europe/) from Melbourne to Amsterdam at **A$6,581** and Paris at **A$6,643**. It allows different European arrival and departure cities. Ask for Paris in and Amsterdam out, and the reverse, on one ticket. Require the long stay and business on the Australia–Asia flights too. The advertised Perth–Amsterdam A$6,173 becomes A$6,613 with the project's two A$220 positioning flights.
- Both are advertised starting prices. Neither establishes availability on these dates. The China Eastern example would cost A$12,270 for two, A$2,270 above target but about A$1,892 less than the award estimate if available. An [expired Etihad sale](https://www.ozbargain.com.au/node/953271) advertised Melbourne–Paris for A$4,266 in April–June 2026. It supports watching cash fares below A$5,000, without establishing that they recur or allow five months away.

## Fix the biggest blind spots first

### 1. Make missing cash coverage visible

I reconstructed the three inbound calendar queries using the configured start, rolling 330-day end, business class, two adults and AUD. The matching cache keys for **9–15 December all contained `no_results`**. That is 21 empty responses from Frankfurt, Amsterdam and Paris to Melbourne. The history has zero `calendar_back` rows. The cause is unresolved. A cheap week cannot be ruled out.

- In `cash.py:540–569`, the route is marked checked and queue entry removed before the query completes. Track last attempt, last priced response, dates covered, errors and consecutive empties separately. Retry failures with backoff. After two empty calendars, test September alone and one exact date through the flight search. Surface a coverage warning if still empty. Never silently substitute half a return as a purchasable one-way.
- Pass direction to `cashfare.assess`. I reproduced a 20 September Frankfurt–Melbourne one-way flagged **133 days outside** because it used April's window. The current urgent band bypasses this warning, so it does not explain the empty calendars.
- Expire stale winners and keep calendar and verified totals separate. In `cash.py:420–446`, verification updates the carriers but leaves the calendar price in the table. The latest Kuala Lumpur search was empty while the displayed price dates from 5 December. Also move economy and premium economy out of the business table at `cash.py:597–600`.

### 2. Rotate dates and airports within the existing subscription

The only scheduled cash return is Melbourne–Frankfurt at exactly 165 days. Across 26 April departures and 16 September returns, **338 date pairs** pass the current 150–180 day departure-date test. Only **14 (4.1%)** are sampled by that duration. Repeating the query daily refreshes the same 14. Starting on 1 September would yield 429 pairs. For final validation use actual local arrival and departure, including overnight flights and stopovers. The date grid is only for discovery. Start with eligible dates before pruning on price, so a cheaper October result cannot hide a September sale.

The saved plan is 250 calls per month, of which fly budgets 225. Eleven daily routes alone require 330 calls in 30 days. I would trial this allocation before paying more.

| Monthly allowance | Use |
|---:|---|
| 87 | Rotate all 29 relevant departure gaps (150–178 days) across Frankfurt, Amsterdam and Paris from Melbourne. Restrict the departure window to pairs that depart Europe in September. Prioritise common dates and recent drops. |
| 31 | Daily broad business [Deals search](https://serpapi.com/google-flights-deals-api) with April outbound and September return ranges. The current monthly query is one-way. Validate returned dates locally. |
| 48 | Twice weekly in each direction for the three core routes over four weeks. Use the first few calls to diagnose the inbound gaps. |
| 12 | Rotate open-jaw, other Australian origins, Munich, Düsseldorf and Asia connections. |
| 47 | Protect for sale triggers, two-leg verification, fallback dates and comparisons. Unused capacity can refresh leading candidates near month end. |

This is monthly coverage. It cannot catch every short sale. The [calendar API](https://serpapi.com/google-flights-calendar-api) also supports fixing a promising departure and varying returns. Test long date ranges before relying on them. Record actual priced pairs. Reserve calls across runs, including the current daily and per-run limits, so a sale can be checked immediately.

### 3. Keep cash sales from disappearing

The [Google Flights tracker](https://support.google.com/travel/answer/6235879?hl=en) can back up the search with two-adult business alerts on exact pairs. It shares a data source with SerpApi. Add independent leads from [Premium-Flights regional alerts](https://premium-flights.com/business-class-flight-alerts/), [Beat That Flight Melbourne](https://www.beatthatflight.com.au/deals?city=melbourne) and specialist fare pages. Compare unique qualifying leads and time to alert over four weeks. No subscriptions have been created.

- `cash.py:85–91` rejected all three test headlines — “MEL–CDG $4,599 return in Business”, “Europe Business Class AUD 4,599” and “Fly together to Europe — Business Class companion sale”. Recognise airport codes, currency formats and high-confidence unpriced announcements. Retry failed extractions and preserve the source, expiry and price tied to **each date pair**.
- A real [Hainan post](https://www.ozbargain.com.au/node/982053) became A$4,089 Melbourne–Madrid in the feed. That figure belonged to 4–27 December. Its April departures were A$6,185–6,200 with short stays. The current optimistic 165-day assumption could make it look like A$4,849 including positioning. Reject known date conflicts and distinguish departure deadlines from travel-completion deadlines.
- Keep the immediate A$5,000 alert. Add a separate, optional daily watch for credible cash returns up to A$6,000 or a material drop with a closing ticketing deadline. Today `daily_digest` exits without new points offers. A cash-only day deserves coverage. Retry failed notification delivery before marking sent, and reserve urgent capacity for confirmed deals.

### 4. Require evidence for two in both directions

`cash.py:389–415` marks a return verified after one response. [SerpApi requires a second request using the departure token](https://serpapi.com/google-flights-api) to inspect the return. Check both sets of segments, two-adult total, baggage, maximum stay, ticket protection and cabin. Missing cabin or duration means unconfirmed. Try the next eligible date if the cheapest fails. Show a timestamp and booking link. A search match still needs seller confirmation.

On awards, 4,462 of 22,538 rows had source update dates before 1 December. Refresh detail when the source changes or the cache ages. Keep unknown seat counts as manual leads where [Seats.aero lacks counts](https://developers.seats.aero/reference/concepts-copy). Its [live API excludes Pro users](https://developers.seats.aero/reference/live-search). Confirm with the programme before buying. Bind points, taxes and seats to the chosen flights. In 49 of 608 cached records, options differed in tax amount or currency. A cheaper flight's taxes can currently be attached to the fastest flight.

## How to find a larger real discount

1. **Compare complete tickets.** Rank cash returns, open-jaws, two one-ways, awards and cash one way with points the other. A hypothetical A$2,850 outbound plus A$2,100 back qualifies at A$4,950. Never split a return into two independently usable fares. Retain dates and origins through pairing, add positioning before pruning, and try all workable connections. Only then apply the comfort preference.
2. **Price actual points purchases.** Record usable balances and limits per account across both directions. Unknown balances stay unknown. Show cash needed now and, separately, the value given up by using existing points. Model purchase increments, discount versus bonus, eligibility, transfers, posting delays and expiry. The [December Velocity sale](https://www.australianfrequentflyer.com.au/buy-velocity-points/) gives 40% off only at 250,000. For the 239,000-point Doha example, fly assumes A$3,346 for two. One qualifying 250,000 purchase costs A$3,510, leaving 11,000 points before any existing balance. [Velocity](https://www.velocityfrequentflyer.com/the-basics/buying-points) requires an existing point and allows up to 72 hours for delivery. The sale ends 15 December. Use this as a test case and defer purchase.
3. **Show the price needed to win.** Subtract all other costs from the budget before valuing points. For the A$3,052.41 outbound, the non-Velocity portion is A$1,379.41. That leaves A$1,120.59 for 119,500 points, about **A$9.38 per 1,000** before rounding. Even A$14 misses the one-way target without existing points. Recheck if the other direction is unusually cheap.
4. **Measure savings against the cheapest acceptable cash trip for two.** Show the premium over comparable economy alongside it. `sameflight.py:27–55` requests one adult and filters airlines. Reserve “same flights” for matching flight numbers, dates, cabins and routing for both passengers. Label the A$9,500 benchmark as context only. If no fresh comparable cash price exists, omit the discount percentage.

## Other routes to savings, in priority order

| Method | How to test it |
|---|---|
| Specialist through-fares and companion sales | Price two together and request an open-jaw quote. Verify that companion terms cover business. A [Qatar Australia promotion](https://www.qatarairways.com/tradeportal/en-au/valentines-offers.html) explicitly excluded it. |
| Business to Asia plus a separate business ticket | Test two overlapping returns or an award to the gateway plus a cash fare. The 5 December snapshot had Kuala Lumpur–Frankfurt at A$1,659.50 one-way. Only A$840.50 remains for Melbourne–Kuala Lumpur, bags and a buffer night under the one-way target. Count misconnection risk and keep economy feeders separate. |
| A single award with a stopover | Compare two separately priced legs with [Aeroplan's 5,000-point stopover](https://www.aircanada.com/us/en/aco/home/aeroplan/redeem/air-canada.html). [Its rules](https://www.aircanada.com/ca/en/aco/home/aeroplan/legal/aeroplan-flight-reward-policy.html) allow one per direction for up to 45 days, with country restrictions. Require a through quote. |
| Transferable points | Compare eligible linked balances before buying. [Qatar and British Airways](https://www.qatarairways.com/en/Privilege-Club/convert-and-link-accounts.html) allow instant free Avios movement. Verify award pricing separately in each programme and avoid counting the same balance twice. |
| Paid upgrades | Treat as a fallback only if happy to travel in the original cabin. [Singapore Airlines](https://www.singaporeair.com/en_UK/nz/plan-travel/yourbooking/mysqupgrade/) limits offers to eligible flights close to departure. Require confirmed upgrades for both travellers on all long sectors before counting a business fare. |

**Acceptance tests for the first release** — an empty calendar triggers a warning, an inbound September fare passes its own window, a mixed return cannot be verified, the next-best date survives a failed check, a cash-only sale reaches the digest, a combined A$4,950 trip alerts, and two directions cannot spend the same points twice. The existing 41 tests and Ruff checks passed during review. No runtime or vault settings changed.
