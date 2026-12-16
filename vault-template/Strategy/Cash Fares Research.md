---
type: strategy
date: 2026-12-05
status: proposal (not implemented)
---
# Cash business fares: research & proposal (5 Dec 2026)

## What cheap really looks like (business, AU ⇄ Europe, per person)
- **Return**:
  - Etihad "Business Value" **A$3,525–4,455** (Mar 2026). Max stay **4 months**, no lounge.
  - Hainan MEL–MAD ~A$4,089.
  - China Southern ~A$5,021–5,951.
  - Turkish/Thai A$4,880–5,816. ⚠️ some of these mix in economy cabins.
  - Vietnam Airlines, Air India and SriLankan ~A$5,500.
  - Qatar sales A$7,400–9,800. A Qatar A$5,000 return would be exceptional.
  - Normal market ~A$9,400.
- **One-way AU→Europe**: no evidence of anything under ~A$4,000. Cheap one-ways come **from Asia**: Qantas NRT–MEL A$1,891 (Nov 2026); Turkmenistan KUL–LON ~A$1,027.
- MEL is often cheaper than SYD on the same sale.
- **Sale timing (Qatar AU)**: May and June (Click Frenzy / end of financial year), early-bird sales, Black Friday. Chinese carriers and Turkish/Thai sales come every few weeks via consolidators.

## Trap: maximum stay
A return fare covering both trips needs ~163–190 days. Sale fares often allow only 3–6 months. Every return alert must show the stay length and whether the fare rules are known.

## Data sources (Dec 2026)
| Source | Status | Cost |
|---|---|---|
| **SerpApi Google Flights + Travel Explore** | works; business, one-way, return, multi-city, price history | free 250 searches/mo; US$25/1,000 |
| **Ignav** | new cheap API | 1,000 free, then US$2/1,000 |
| `fli` / `fast-flights` scrapers | free, but breach Google ToS and break often | fallback only |
| Amadeus Self-Service | **shut down 17 Jul 2026** | – |
| Kiwi, Skyscanner, Kayak | closed / partner-only | – |
| Travelpayouts | thin cached data | free |

## Deal feeds (RSS working)
- OzBargain business-class tag (best single feed)
- OzBargain airfare tag
- Australian Frequent Flyer
- Point Hacks
- FirstClass.com.au
- Premium-Flights (fares starting in Europe)

Blocked or no RSS: Executive Traveller, Secret Flying (paywalled), Flight Hacks.

Airline AU offer pages can be checked for changes daily.

## Proposal
**One comparison number for everything**: effective A$ per person per direction (EPD).
- **Cash fare** = fare + positioning − earned points value. A return counts as 2 directions only if both are used.
- **Award** = points × buy price + taxes + positioning.

**Soft preferences, never hard filters**: dates, airports, stay length, one-way/return, mixed cabins and long connections become ⚠️ flags with an A$ penalty in the score.
- **Alert:**
  - normal alert if the score is ≤ A$3,000;
  - an "off-preference but very cheap" alert if the EPD is ≤ ~A$2,250, whatever the flags;
  - digest up to A$4,000.
- **Noise control:** at most 3 pushes a day; one push per sale; re-alert only on a further 5% drop.

**Phase 1** (2–4 days, free → US$25/mo):
1. Read the RSS feeds.
2. The LLM extracts the sale details.
3. Targeted SerpApi checks on our real dates for 2 adults in business.
4. Score and alert.

**Phase 2**:
- Weekly region sweep with price history.
- Ignav trial.
- Asia-start combos (Jetstar/Scoot to KUL/SIN/BKK/NRT, then business).
- Change-watching on airline sale pages.
- One shared table for cash and award trips.

**Not worth it**: scraping airline sites, searching every date, price prediction, US/UK deal clubs, hidden-city tickets.

---
# Revised plan after independent review (5 Dec 2026), Phase 1 implemented

**Accepted from the review:**
1. **Feeds are triggers, SerpApi is the truth.** Alerts only use a fresh Google Flights price for **2 adults, business, AUD**. Feed and LLM prices only trigger a check or appear as "unverified". This protects against injected text in feeds, prices for 1 person, stale posts and LLM mistakes.
2. **Locked-down extraction.** A keyword filter runs first. The LLM call has no tools and must return strict JSON, which is validated in code: bad codes or prices are dropped, never guessed. Feed text never reaches the planner.
3. **Calendar API.** One search returns prices for every date in the window (tested: works, total for 2 adults). A return ticket with a ~165-day stay can be checked in one search. Melbourne–Frankfurt returns with that stay cost ~A$10,200 pp, dearer than two one-ways.
4. **Reuse the existing bands** (2,000/2,500/3,000/4,000). No new thresholds.
5. **Budget guardrails:**
   - Search caps: 225 a month (out of the 250 free searches), 12 a day, 4 a run.
   - Counts are reconciled with SerpApi's own account counter before every run, which costs nothing.
   - Searches pause when fewer than 25 remain.
   - Verification always runs a fresh search, not the local cache.
6. **Maximum stay is shown, not guessed.** Return alerts say "verify max stay in fare rules".
7. **Mixed cabins are never pushed** as business (economy on any segment longer than 3h).
8. **Simpler scoring:** price pp per direction + positioning. Earned points are not valued. Preference flags are text, not hidden A$ penalties.
9. **Deduplication:** one alert per route and week; repeat only if the price drops 5% more or after 7 days; max 3 cash pushes a day.

**Rejected or deferred:**
- Not used:
  - FirstClass.com.au: feed dead since Aug 2026.
  - Premium-Flights: fares start in Europe.
  - `fli`/scrapers: breach terms.
  - Search everywhere with `deep_search`.
- **Google Deals API:** tested; returns nothing for 2027 yet. Retry from ~Feb 2027.
- **Return (Europe → AU) one-way sweeps:** start automatically once Google lists those dates (~11 months ahead).
- **Phase 2:**
  - economy to Asia + business from there;
  - premium-economy fallback line;
  - airline sale-page change watch;
  - Ignav cross-check;
  - one table that ranks cash and award trips together.

**Phase 1 is live.**
- Every run, fly reads the OzBargain business-class and airfare feeds and the Australian Frequent Flyer feed.
- Each week it sweeps the routes in `cash_watch` (in [[Decision Rules]]).
- A sale post with a cash price triggers one check of that route.
- A calendar price in a go band triggers one fresh verification search, then a 💵 push.
- Results: [[Cash Fares Latest]].
