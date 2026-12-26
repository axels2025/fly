---
type: strategy
green_return_max_aud_pp: 5000
notify_max_aud_pp: 2500
high_max_aud_pp: 2500
urgent_max_aud_pp: 2500
digest_max_aud_pp: 4000
telegram_max_aud_pp: 3000  # daily digest messages only show trips up to this (A$ pp per direction); all are in the vault
promo_alert_max_share_of_base: 0.6  # points sale pushed once when ≤ 60% of the normal price…
promo_alert_max_vs_best: 1.15  # …or within 15% of the best sale price seen
cash_business_benchmark_aud_pp: 4750
cash_business_return_range_aud_pp:
- 7000
- 12000
cash_economy_benchmark_aud_pp: 1250
europe_airports:
  FRA: 0
  MUC: 0
  BER: 0
  HAM: 0
  DUS: 0
  CGN: 0
  STR: 0
  NUE: 0
  HAJ: 0
  LEJ: 0
  BRE: 0
  DTM: 0
  FMO: 0
  NRN: 0
  DRS: 0
  FKB: 0
  AMS: 0
  EIN: 0
  RTM: 0
  GRQ: 0
  MST: 0
  CDG: 0
  ORY: 0
  BRU: 60
  LUX: 60
  CRL: 60
  LGW: 150
  LHR: 150
  STN: 150
  MAN: 250
  DUB: 250
  ZRH: 150
  BSL: 120
  GVA: 160
  PRG: 150
  VIE: 170
  CPH: 160
  WAW: 280
  BUD: 280
  MXP: 170
  IST: 450
  HEL: 350
  OSL: 350
  ARN: 350
  BCN: 350
  FCO: 350
  MAD: 380
  LIS: 420
  ATH: 450
au_airports:  # allowed departure airports; flights from Melbourne to them are not priced
  MEL: 0
  AVV: 0
  SYD: 0
  CBR: 0
  ADL: 0
  BNE: 0
  OOL: 0
  PER: 0
  AKL: 0
  WLG: 0
  CHC: 0
min_stay_days: 150
max_stay_days: 180
bargain_stay_days: 190
comfort:  # flags only, never drops a trip (see [[About fly]])
  max_hours: 30               # door-to-door time above this is flagged
  long_wait_hours: 6          # a connection longer than this is flagged
  min_self_transfer_hours: 3  # between two separate bookings, less is flagged as tight
  narrowbody_hours: 3         # a single-aisle jet (737/A320) on a flight this long is flagged
  early_hour: 6               # departures before this local time are flagged
  tie_aud_pp: 150             # trips within this many A$ pp of each other: the shorter one is listed first
cash_monthly_cap: 900
cash_daily_cap: 40
cash_run_cap: 6
cash_sweep_days:
  out: 1
  back: 1
  rt: 1
  pe: 30
  eco: 30
  deals: 30
cash_watch:
  out:
  - MEL-FRA
  - MEL-AMS
  - MEL-CDG
  - SYD-FRA
  - BNE-FRA
  - PER-FRA
  - ADL-FRA
  back:
  - FRA-MEL
  - AMS-MEL
  - CDG-MEL
  rt:
  - MEL-FRA
  pe:
  - MEL-FRA
  eco:
  - MEL-FRA
  deals:
  - MEL,SYD
stops:  # strict: a trip that breaks these is left out (counted in [[Cash Fares Latest]])
  max_wait_hours: 6           # a connection up to this long is fine anywhere
  min_stopover_hours: 24      # anything longer must be a real city stop of at least this long…
  max_stopover_hours: 48      # …and at most this long
  max_stops: 2                # per direction
  stopover_airports: [BKK, DMK, SIN, HAN, DOH, DXB, DWC, SHJ, AUH, MCT, BAH, KWI, RUH, JED, DMM, AMM]
---

# Decision Rules

These are the starting rules. The agent proposes changes here (logged in Journal), and the human approves them.

1. **Availability first.** A points offer only matters if it moves us toward a bookable redemption for **2 pax business** within one of the [[Trip 2027-04 Australia → Europe|outbound]] or [[Trip 2027-09 Europe → Australia|return]] windows.
2. **True cost** = points purchase cost (incl. fees and FX) + taxes and carrier surcharges + getting on from the European airport. Use the AUD/USD rate on the day. Programs with high surcharges can wipe out the saving, so always include them.
3. **Green or yellow** (changed 2026-12-06: a cash business return is easy to find at ~$6,000 pp, so we aim lower). True cost **per person, all-in**, AUD:
   | | rule | action |
   |---|---|---|
   | 🟢 **green** | return ticket, or outbound + return together, **≤ $5,000** (`green_return_max_aud_pp`); or one direction **≤ $2,500** (`notify_max_aud_pp`, half of that) | **alert straight away** (Telegram ping) |
   | 🟡 **yellow** | anything else up to $4,000 per direction (`digest_max_aud_pp`) | digest and weekly summary only, no ping |
   | — | above $4,000 per direction | ignored: just fly economy |
   Why $5,000: a normal business return costs **$7,000–12,000 pp** (airline and season), so `cash_business_benchmark_aud_pp` = $4,750 per direction (half the ~$9,500 midpoint) is what savings are measured against. ~$6,000 is already a good return price; we can fly economy, so business is only worth a modest premium. Travel agents don't tell us about the super-special deals: that is fly's job.
   Always show the discount vs. the **cash price of the same flights** (same airlines, route and dates on Google Flights; for cash fares, Google's usual price range for the route), and the extra cost vs. economy. Only if the same flights can't be priced, fall back to the typical fare and say it's a rough guide.
4. **No credit cards** in any recommendation. Hotel-points sales and paid transfers are OK.
5. **Staged accumulation, not speculation.** Every purchase is tied to a **target journey**: a complete trip seen with seats for 2, or a route and program whose space reliably appears for 2. Purchase caps often mean the points must be bought **over several promos and across both accounts** (the first traveller + the second traveller; pool or transfer for booking where the program allows it). For each target, the agent reports:
   - points needed (both pax), minus household balance;
   - how much can be bought **now**, under per-transaction/annual caps × 2 accounts;
   - the shortfall and the **waiting risk**: from [[Promo History & Purchase Caps]], how often promos recur, the typical best price, and how long until the next one is likely;
   - a recommendation: buy now (and how much in each account), or wait.

   Buying the capped amount now is fine when the target is solid, the price is in the go-band, and history says the next promo is likely before seats need to be booked. the second traveller did exactly this with LifeMiles before, and it worked.
6. **New accounts.** Recommend opening an account only when it is needed for a concrete deal. Raise a Lead with the reason.
7. **Don't spam.** One push per offer. Everything else goes in the daily digest.
8. **Be gentle with logins.** Visit each logged-in program at most every `min_login_interval_minutes`. On a captcha or MFA, stop and ask.
9. **Flexible airports.** Home is **Melbourne** (example). Business-class trips may start or end at any airport in `au_airports` (SYD, BNE, ADL, PER, CBR, AKL, WLG, …). The flight between home and another Australian/NZ airport is **not included** in any price or target (2026-12-23): the travellers find that themselves when the price is good.
   In Europe, landing anywhere in **Germany, the Netherlands or Paris costs 0**: we pick up a hire car there, and the hire cost is not counted. Any other European airport needs a cheap flight to or from AMS/DUS/CGN/FRA or nearby. Its number in `europe_airports` is that flight, per person, **including checked bags for a 6-month stay and the lost day** (e.g. IST ≈ A$450: Istanbul is 3.5 h from Cologne). Far airports only win when they are clearly cheaper overall.
   The European end is added to the trip's true cost. Airports not listed are ignored. Edit either list freely.
10. **Stay length.** Visa limits (example): aim for **≤ 180 days in Europe** (`max_stay_days`). A return that is an absolute bargain (≤ `high_max_aud_pp`, A$2,500 pp) may stretch it to `bargain_stay_days` (190); it is flagged ⚠️. Round trips with fewer than `min_stay_days` (150) are not paired. Strictly the rule counts Schengen days, so time in the UK or Istanbul does not count, but we keep it simple.
11. **Cash fares count too** (see [[Cash Fares Research]] and [[Cash Fares Latest]]). A cash business fare is judged on the same scale: A$ per person per direction, without flights within Australia. A return ticket whose dates cover both trips (stay 150–190 days) is halved. Every other return is counted as one direction and flagged "throw-away".
   - **Alerts use only verified prices**: a fresh Google Flights result for 2 adults in business, in AUD.
   - Sale posts from feeds are only *triggers* and are never alerted on directly.
   - A long segment in economy ("mixed cabin") is never pushed as a business bargain.
   - Off-preference fares (dates, airports, stay) are flagged ⚠️ and pushed only if they are in the urgent band.
   - **One ticket per direction** (2026-12-23). Each direction is a single booking between Australia/NZ and Europe, or one return booking. Separate Australia–Asia and Asia–Europe tickets or awards are never searched, combined or alerted.
   - **Stops** (`stops`): up to **6 hours** anywhere, or **24–48 hours in Bangkok, Singapore, Hanoi or the Middle East**. A wait between 6 and 24 hours, a longer stop or a long stop elsewhere makes the trip invalid.
   - **A seller is required.** A date-scan price counts only when a named airline or agency sells that exact trip as one booking. The seller's price is used, not the listed one.
   - Every cash alert shows the **saving vs. cash business** and the **extra cost vs. economy**.
   - **Premium economy** (`pe`) is swept monthly as a reference line in [[Cash Fares Latest]], never alerted.
   - **Google Deals** (`deals`): once a month, Google's own "cheaper than usual" list from MEL/SYD.
   - **Sale posts Google can't confirm** (often agent-only fares) get a low-priority 💵❔ "Unconfirmed" alert when their best-case price meets the target. Check with the seller.
   - Budget: fly uses at most 90% of the SerpApi plan's monthly searches (never more than `cash_monthly_cap`), spread evenly over the days left in the month; `cash_daily_cap` and `cash_run_cap` are hard ceilings. How often each kind of route is checked: `cash_sweep_days` (days). Melbourne routes go first when the budget is tight. A ≥10% drop on one route triggers a same-day re-check of the sibling routes (once a day). Routes: `cash_watch` (out = one-way to Europe, back = one-way home, rt = return ticket with a ~165-day stay). Edit freely.
12. **Cite everything.** Every fact has a source URL and a timestamp.
