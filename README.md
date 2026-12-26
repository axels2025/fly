# fly ✈️

**fly is a personal agent that hunts for cheap business-class flights.** It looks for business class at a fraction of the normal cash fare, whether the ticket is paid in cash, in airline points bought during a sale, or a mix of both. It watches loyalty programs across oneworld, Star Alliance, SkyTeam and the main non-aligned airlines. Family and friends can also add their own flight searches (any route, any cabin, including economy) and get their own alerts.

fly **reads and notifies only**. It never buys points, transfers points or books flights. Every price it reports comes with its source and time, and all money maths is plain, tested code; the language model only extracts facts from pages and plans what to check next.

It runs on your own Mac. There is no hosted service: install it with your own accounts and API keys.

---

## What it does

- **Main trip, all business.** For the goal in your vault (by default an example: two travellers, Australia → Europe in April, home in September/October), fly finds complete return trips. It combines:
  - **award seats** from seats.aero, priced at what the points would cost you to buy *today*, including sale prices;
  - **cash fares** from Google Flights (through SerpApi);
  - getting on from the European airport, stop length, stay length and both travellers.
- **An app for deciding.** Real fares as cards with flights and stops drawn to scale, a day-by-day price grid, *Check now*, and *Save*/*Hide* that steer later searches and messages. Telegram: `/trips`, `/check 1`, `/save 1`.
- **Points sales.** Tracks every program's normal and sale price per 1,000 points, purchase limits and past sales. It sends one alert when a sale is unusually good, including the best trip that sale would buy.
- **Best case.** Shows what the same seats would cost if every program were at its best-ever sale price: a realistic floor for your target.
- **Searches for anyone ("watches").** Any route, one way or return, dates, stay length, cabin (economy, premium economy, business, first), number of travellers and a price limit. Family trips get the same real-fare search as the main trip, taking turns with it. fly checks points every 2 days, and messages the owner when a price at or below their limit is lower than before.
- **Messages.** Telegram (family just tap an invite link), email, ntfy or Pushover. Family can also set up searches by chatting with the bot (`/new`, `/list`, `/pause`…).
- **Web app.** Dashboard (health, sales, best trips, cash trend, award space, program prices, to-do), **All trips**, **Family** and **Trip settings**, on your home network. Everyone has their own passcode and sees their own trips and those shared with them. Family can use it from elsewhere through Cloudflare Access ([docs/cloudflare.md](docs/cloudflare.md)).
- **Memory in Obsidian.** Everything fly knows is plain Markdown notes in a vault you can read and edit: goals, rules, programs, sources, offers, leads, a daily journal and a changelog.

## Requirements

| | Needed | Notes |
|---|---|---|
| **macOS** | yes | Secrets in the Keychain and background jobs through launchd. The core is plain Python, but the scheduling and secrets setup assume a Mac. |
| **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)** | yes | `brew install uv` |
| **OpenAI API key** *or* **[Ollama](https://ollama.com)** | yes | For reading pages and planning. Local Ollama (`gemma3:12b`) works without any API cost. |
| **[seats.aero](https://seats.aero) Pro** | for award seats | About US$10–13/month, personal use. Each user needs their own key. |
| **[SerpApi](https://serpapi.com)** | for cash fares | Free plan: 250 searches/month. fly budgets them strictly. |
| **[Ignav](https://ignav.com)** | optional | Scans every date and names the seller. 1,000 free requests, once; fly stops at 950. |
| **Telegram bot** (free, via @BotFather) or **ntfy** | for alerts | Pushover and email (SMTP, e.g. a Gmail app password) also work. |
| **[Obsidian](https://obsidian.md)** | optional | The vault is plain Markdown; Obsidian just makes it pleasant to read. |
| **Cloudflare** account and a domain | optional | Only if family should open the web pages from outside your home. |

Python dependencies (installed by `uv sync`): `httpx`, `feedparser`, `keyring`, `openai`, `playwright` (headless Chromium for reading pages), `python-frontmatter`, `rich`, `typer`, `pyjwt[crypto]`.

## Install

```sh
git clone https://github.com/axels2025/fly.git
cd fly
uv sync
uv run playwright install chromium

# 1. Your vault: copy the starter vault somewhere (e.g. iCloud for Obsidian on your phone) and link it
cp -R vault-template ~/Documents/fly-vault
ln -s ~/Documents/fly-vault vault           # or set [vault] path in config/settings.local.toml

# 2. Secrets go into the macOS Keychain (never into files)
uv run fly secrets set openai api_key       # or use Ollama: [llm] provider = "ollama"
uv run fly secrets set seatsaero api_key
uv run fly secrets set serpapi api_key
uv run fly secrets set ignav api_key        # optional date scans
uv run fly secrets set telegram bot_token   # then: uv run fly telegram setup
uv run fly secrets check

# 3. Try it
uv run fly notify-test
uv run fly run --dry-run                    # one cycle without sending messages

# 4. Run it in the background
uv run fly schedule install                 # the agent, every 3 hours
uv run fly web passcode                     # your passcode for the web app
uv run fly dashboard serve                  # web app on http://<your-mac>.local:8765
uv run fly telegram listen --install        # family can chat with the bot
```

Then make it yours:
- **Your trip:** edit `vault/00 Goal/*` and `vault/Strategy/Decision Rules.md`, or change everything (class, travellers, airports, dates, stops, prices) on the **Trip settings** page.
- **Your accounts:** set `owned: true` and balances in `vault/Programs/*`.
- **Your people:** add them on the **Family** page, which gives you a one-time sign-in link to send them.

Personal overrides go in `config/settings.local.toml`, which is never committed.

## Everyday use

| Command | What it does |
|---|---|
| `fly run` | One full cycle: awards, cash, sales, searches, planner actions, digest, dashboard (what launchd runs) |
| `fly compare` | Replay saved data offline: no API calls, no messages |
| `fly dashboard open` | Rebuild and open the dashboard |
| `fly watches check` | Check family trips now |
| `fly people add/list/invite` | Manage people and Telegram invite links |
| `fly awards` / `fly cash` | Live award sweep / cash fare checks |
| `fly research "question"` | One web-research action, results saved to the vault |

## Architecture

```
                 ┌──────────── launchd (every 3 h) ────────────┐
                 │                 fly run                      │
                 ▼                                              │
   sources ──► agent.py ──► deterministic maths ──► vault notes ─┼─► dashboard.py ─► webapp.py ◄── you / family
 (seats.aero,     │  plan (LLM)    evaluate · market            │                       ▲   (home network or
  SerpApi, RSS,   │  extract (LLM) funding · promos             │                       │    Cloudflare Access)
  program pages)  │                watches · cashfare           │                       │
                  └──► notify.py / people.py ──► Telegram · email · ntfy ◄── telegram_bot.py (/new, /list…)
```

| Layer | Modules |
|---|---|
| Loop and planning | `agent.py` (run cycle, LLM planner, research, digest), `llm.py` (OpenAI or Ollama, one client) |
| Data sources | `seatsaero.py` (award seats), `serpapi.py` (Google Flights, hard monthly/daily/run budget and cache), `web.py` (RSS and headless page text), `sales.py` (sale posts as leads only), `fx.py` (currency) |
| Deterministic maths | `evaluate.py` (journeys, bands), `market.py` (combining tickets), `funding.py` (points needed vs. purchase limits), `cashfare.py`, `sameflight.py`, `verify.py`, `itinerary.py`, `promos.py` (sales), `watches.py` and `trips.py` (family trips), `cabins.py` (classes and parties) |
| Main trip cash search | `scan.py` and `ignav.py` (date scans, sellers), `fares.py` (best real fares, price history, saved and hidden trips), `cash.py` (sale discovery, calendar sweeps, verification), `schedule.py` (search rotation), `board.py` (whole-trip comparison) |
| Memory | `vault.py` (Obsidian notes with YAML frontmatter; schema in `vault-template/Home.md`), `state/` (JSON caches and history, not in git) |
| People and messages | `people.py` (profiles, invite links, per-person delivery), `notify.py` (Telegram, ntfy, Pushover, email), `telegram_bot.py` (chat commands) |
| Web | `dashboard.py` (main page from saved data), `fareview.py` (trip cards, day grid, Check now), `appstyle.py` (style and script), `webapp.py` (pages, sessions, Cloudflare Access JWT check), `accounts.py` (personal passcodes, one-time links), `forms.py` (trip fields and checks), `main_settings.py` and `settings_edit.py` (edits notes in place, keeps comments, logs to Changelog) |
| Settings and secrets | `config.py` (`config/settings.toml` + `settings.local.toml`), `secrets.py` (macOS Keychain, `fly.<scope>`) |

**Design rules:**
- Read and notify only.
- No credit-card strategies.
- Secrets never in files, logs, the vault or LLM prompts.
- Stop and notify on captcha or MFA, never bypass.
- Money maths in tested code with source and timestamp.
- The vault is the shared memory between the agent and the humans.

## Development

```sh
uv run pytest -q
uv run ruff check
```

Plans and reviews are in [docs/](docs/): [PLAN.md](docs/PLAN.md) (phases and decisions), [PHASES.md](docs/PHASES.md), [cloudflare.md](docs/cloudflare.md) and independent reviews in `docs/review/`.

## Caveats

- Award seats and prices change by the minute. An alert is an invitation to check with the airline, not a guarantee.
- Buying points is only worthwhile for a specific trip you have seen with seats. Points purchases can take days to post.
- Respect each service's terms: seats.aero Pro is for personal use, and SerpApi bills per search.
- This is not financial advice.

## Licence

[MIT](LICENSE)
