# fly — Development Plan

**Mission:** get two travellers to Europe and back in business class, for **60–80% less than the cash fare**, and **without credit cards**.
- Outbound 5–25 Apr 2027, BNE/SYD/MEL → AMS/FRA/BER/BRU/CDG.
- Return 20 Sep – 10 Oct 2027, anywhere in Europe → BNE/SYD/MEL.
- One booking per direction. Stops up to 6 h, or 24–48 h in BKK/SIN/HAN or the Middle East.

Find discounted ways to buy or earn the right points across **every loyalty program in oneworld, Star Alliance and SkyTeam** (55 programs in `vault/Programs`, tiered A/B/C), and alert the humans to act. The humans open new accounts when the agent makes the case.

## Architecture

```
            launchd (every N hours, on this Mac)
                         │
                    ┌────▼────┐   reads goal, last runs, source freshness, open leads
                    │ Planner │◄──────────────── Obsidian vault (memory + DB)
                    │ (LLM)   │   decides the next 1–5 actions from a fixed tool menu
                    └────┬────┘
        ┌────────────────┼──────────────────┬───────────────────┐
   ┌────▼─────┐   ┌──────▼──────┐   ┌───────▼───────┐   ┌───────▼───────┐
   │ Public   │   │ Logged-in   │   │ Award-space   │   │ Research      │
   │ sources  │   │ portals     │   │ search        │   │ (new avenues) │
   │ RSS/web  │   │ Playwright  │   │               │   │ web search    │
   └────┬─────┘   └──────┬──────┘   └───────┬───────┘   └───────┬───────┘
        └────────────────┴────────┬─────────┴───────────────────┘
                            ┌─────▼─────┐  deterministic maths (AUD/pt, total cost)
                            │ Evaluator │  + LLM judgement against Decision Rules
                            └─────┬─────┘
                 ┌────────────────┼───────────────┐
            write Offer/Lead   append Journal   ntfy push (if worthy)
```

- **LLM:** OpenAI (planner = strong model, worker = cheap model). Local **Ollama gemma3:12b** goes through the same OpenAI-compatible client, as a fallback or for cheap extraction. Embeddings come from `nomic-embed-text` for vault recall.
- **Memory:** the Obsidian vault. Notes have frontmatter, so they work as a database. The Journal is episodic memory, Strategy is semantic memory, and Sources keep their own freshness and yield.
- **Secrets:** macOS Keychain (`fly secrets set <scope> <key>`). They never go into the vault, git or LLM prompts.
- **Autonomy:** read and notify only. Purchase and booking tools are deliberately absent.

## Phases

### Phase 0 — Initialise ✅
Repo, uv project, config, Keychain secrets, ntfy/Pushover notifier, LLM layer (OpenAI and Ollama), vault schema and seed notes.

### Phase 1 — Plumbing verified
- [x] Store secrets: OpenAI key, ntfy topic. (FF logins: Phase 4)
- [x] `fly llm-test` passes for both providers; `fly notify-test` sent.
- [ ] Vault index helpers: query notes by frontmatter, find overdue sources, embedding search over notes.

### Phase 2 — Public collectors and inbox (no airline logins)
- [x] Fetchers for blog RSS and public promo pages, with an LLM extractor that turns them into a structured `Offer`. Cover the buy-points page of every tier A/B program.
- [ ] **Outlook inbox reader**: Microsoft Graph, read-only `Mail.Read`, MSAL device-code login, token cache in Keychain. Filter on known program sender domains. Promo emails are often member-only and arrive first.
- [ ] **Cash fare benchmarks**: a source for cash business fares (options: Duffel API, SerpApi Google Flights, or manual entry). The savings rule depends on it.
- [ ] De-duplication (same offer seen in many places goes to one note with several sources).
- [x] The Evaluator computes true cost = points purchase + taxes/surcharges + positioning, then saving vs. cash. It pushes at ≥60/70/80% (thresholds in `vault/Strategy/Decision Rules.md` frontmatter).

### Phase 3 — The brain (active, not reactive)
- [x] Planner loop: build context from the vault (goal, last 7 days of Journal, overdue Sources, open Leads), then the LLM picks actions as JSON tool calls, then they run, then results are written back.
- [x] Research action (OpenAI web_search): the LLM proposes *new* sources and avenues and records them as Leads or Sources. Their `yield_score` decides whether they are kept.
- [ ] Weekly reflection: summarise what worked and propose edits to the Decision Rules for the human to approve.
- [x] launchd job (`fly schedule install`, every 3h) and a lockfile. Heartbeat alert still to do.

### Phase 4 — Logged-in portals
- [ ] Playwright with **persistent per-program browser profiles** (`browser-profiles/`, gitignored). The human logs in once by hand, then the agent reuses the session.
- [ ] Read balances, member-only buy-points prices and transfer bonuses for Qantas, KrisFlyer and Velocity.
- [ ] On MFA or captcha: stop, notify, and wait for a human login. Never try to bypass them.
- [ ] Rate limits per `min_login_interval_minutes`.

### Phase 5 — Award availability
- [ ] Candidate itineraries: e.g. BNE–SIN–AMS on SQ (KrisFlyer), QF/EK via DXB, QR via DOH (Avios/Qantas), TG via BKK.
- [x] seats.aero client written (`fly awards`); waiting on the API key. Use the **seats.aero Pro** API (about US$12.99/mo, personal non-commercial use, 1,000 cached calls/day) instead of scraping airline award search. Subscribe monthly only while actively searching. Programs it doesn't cover (e.g. KrisFlyer) are checked through the logged-in portal on a low cadence.
- [ ] Search both goals: outbound Apr and return Sep/Oct.
- [ ] Link Offers to itineraries: "Buy X Velocity points now, transfer to KrisFlyer, book SIN–AMS on 12 Apr for 2".

### Phase 5b — Cash business fares (2026-12-05)
Design: `vault/Strategy/Cash Fares Research.md`, revised after an independent review. Code: `src/fly/cash.py` (watcher), `src/fly/cashfare.py` (deterministic maths), `src/fly/serpapi.py` (budgeted client).
- [x] Phase 1:
  - sale feeds (OzBargain, AFF) as triggers only;
  - strict-JSON LLM extraction;
  - SerpApi calendar sweeps of `cash_watch` routes;
  - fresh verification for 2 adults in business before any 💵 push;
  - soft-preference flags;
  - dedupe and caps (225/month, 12/day, 4/run);
  - `Cash Fares/Cash Fares Latest` note;
  - weekly line.
- [x] Phase 2 (2026-12-05): Asia-start fares (separate tickets, costed); unconfirmed alerts for sale posts Google can't confirm (agent-only fares); monthly premium-economy line + Deals check; points-vs-cash table. Airline sale pages dropped (bot-blocked).
- [ ] Later:
  - Europe→AU one-way sweeps (automatic once Google lists the dates, ~Dec 2026–Jan 2027);
  - newsletters (Beat That Flight, Flight Hacks) via a dedicated mailbox;
- [x] 2026-12-23: Ignav date scans over the full windows, with a named seller required. Asia-start and split trips removed. Strict stop rules.
- [x] 2026-12-26: new app (trip cards, day grid, check/save/hide), search around the best finds, route-level price correction, Telegram /trips.
- [x] 2026-12-26: other Australian cities on winning dates, fuller alerts with one follow-up, comfort filters, sign-in lockout, atomic state files.
- [ ] Phase 3 (if useful): Telegram instead of ntfy (two-way). Multi-user only after checking the seats.aero and SerpApi terms.

### Phase 6 — Hardening
- [ ] Tests for the evaluators, run metrics, and a cost tracker for LLM spend.

## Phases 7–12 · Flexible searches for us and family (2026-12-16)

Scope: fly stays on the owner's Mac, used by the household and family. No hosting for anyone else. Anyone can install the repo with their own keys and subscriptions. The main trip engine (AU⇄Europe business for two) stays as it is. Flexible searches run on a separate, simpler engine so the main trip can't break.

### Phase 7 — Settings page for the main trip
- [x] The dashboard becomes a small local web app (Python standard library, no new dependencies). A **Trip settings** page edits: outbound and return windows, stay min/max, travellers, green targets, alert thresholds, sale-alert thresholds, gateways, alternates and via hubs.
- [x] Where it saves: Goal notes and Decision Rules (frontmatter), and gateways/alternates/via in `config/settings.local.toml` (gitignored, merged at load). Each change is journalled and added to the Changelog automatically ("Sam changed return window: … → …").
- [x] Everything is editable (2026-12-26): class, adults and children, home and departure airports, destinations, stops and stopovers, airlines, prices. Results are kept per class and party (`state/search/`), price targets per class (`money_by_class`).

### Phase 8 — People and flexible searches ("watches")
- [x] `vault/People/<Name>.md`: role (admin or member), how to reach them (telegram or email), monthly search allowance. Telegram chat ids live in the Keychain, not the vault.
- [x] `vault/Watches/<title>.md`: owner, from/to airports (up to 3 each), one-way or return, departure window, stay range, cabin (economy, premium economy, business, first), travellers, max price pp, sources (cash, award), active or paused. fly writes the latest results into the note.
- [x] Engine `src/fly/watches.py` (deterministic):
  - **cash:** one Google Flights calendar search per check, giving the cheapest date in the window, for the whole party;
  - **award:** one seats.aero cached search per check in the right cabin with enough seats, priced at the program's current points price plus taxes (seats.aero's figure, otherwise a cautious estimate per cabin).
- [x] Budget: watch cash searches use what's left of the SerpApi plan after the main trip (≈20/month on the free plan), shared out by each person's allowance. Award checks run every 2 days. Cash checks are spaced to fit the budget.
- [x] Alerts go to the watch's owner when a price is ≤ their max and lower than last time (one message per new low). Admins can choose to get copies.

### Phase 9 — Messages for family
- [x] **Telegram invite links**: `fly people add "Name"` or the People page creates a personal link. The person installs Telegram, taps the link and presses Start. Each run links the chat to their profile.
- [x] **Email** as an alternative: SMTP through a dedicated Gmail with an app password (Keychain), for people who won't use Telegram.

### Phase 10 — Family access from outside the home network (code done; Cloudflare setup is the owner's)
- [x] Two listeners:
  - **home network**, which asks for a passcode (Keychain);
  - **localhost only, for Cloudflare Tunnel**, which reads the person from Cloudflare Access's verified email header.
  Members see and edit only their own watches; admins see everything.
- [x] `docs/cloudflare.md`: the owner's one-time setup (Cloudflare account and a domain, `cloudflared` tunnel, Access policy with one-time email codes for the listed family addresses, launchd job). Family just open a web address and type a code sent to their email.

### Phase 11 — Adding searches through Telegram
- [x] A small background listener (launchd) for the bot. A guided `/new` conversation (from, to, dates, cabin, travellers, max price), plus `/list`, `/pause` and `/delete` for their own watches.

### Phase 11b — One family app (2026-12-26)
- [x] Personal passcodes and one-time sign-in links instead of one household passcode (`accounts.py`). No sign-up.
- [x] Family trips use the main trip's fare engine (`trips.py`, `scan.py`, `fareview.py`) in any class, for any party, one way or return, with their own stop rules. They can be shared.
- [x] Turns: every other run serves family trips, and people take turns, all within the one Ignav allowance.

### Phase 12 — For the main trip, then the rest
- [ ] **Funding planner** (points per person per program vs. sales and caps, buy now or wait) and **sale calendar** (expected next sale from past sales).
- [ ] Later: "unusually cheap" signal, watching a specific flight, award date grid, snooze or "not for us" buttons, booking checklist, points expiry, phone home-screen app, upgrade options, open-source packaging (licence, setup guide).

## Risks
- **Program terms:** automated logins can break a program's terms and trigger account locks. Mitigations: read-only access, low frequency, human-like sessions, using the human's own browser profile, stopping on any challenge.
- **Timeliness:** April 2027 is close. Award space for 2 is scarce and some promos last 48h. Phase 2 and the availability checks should start early, even by hand.
- **LLM errors:** all prices and points maths are deterministic code. The LLM only extracts and judges, and every claim keeps its source URL.

## Decisions (2026-12-04)
- Savings target 60–80% vs. cash. No hard budget cap, but every purchase must map to a specific itinerary.
- No credit cards.
- Outlook promo emails: yes, read-only.
- seats.aero: recommended (about US$13/mo). Waiting for the human's OK.
- Return trip: 20 Sep – 10 Oct 2027.
- All alliance programs in scope. The humans open accounts on request.

## Price bands (2026-12-04)
Updated 2026-12-06/07: a normal cash business **return** is A$7–12k pp (~A$6k is already good). Green = return ≤ A$5k pp all-in (or one direction ≤ A$2.5k), alerted at once; everything else yellow. Above ~A$4k per direction they fly economy.

## Open questions
1. OK to subscribe to seats.aero Pro (≈ US$13 / A$20 per month) from Phase 5?
2. Which cash-fare source: manual, Duffel, or SerpApi?
3. Azure app registration for Outlook (free; I'll guide you through it in Phase 2).
