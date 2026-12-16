# fly

A proactive agent that hunts discounted frequent-flyer points so that travellers can fly business class cheaply. The default goal (an example in `vault-template/00 Goal/`, changed per install) is 2 travellers from Australia to Europe in April and home in September/October 2027. In scope: every loyalty program in oneworld, Star Alliance and SkyTeam, plus key non-aligned partners. The full plan is in `docs/PLAN.md`, and the trip goal is in `vault/00 Goal/`.

## Stack
- Python 3.12, managed by **uv** (`uv run fly ...`, `uv run pytest`, `uv run ruff check`).
- LLM: **OpenAI** (default) or **local Ollama** (`gemma3:12b`) through one OpenAI-compatible client in `src/fly/llm.py`. Not Anthropic, because the user has OpenAI credits. Model names live in `config/settings.toml`; check they are current.
- Memory and DB: the **Obsidian vault** at `vault/`. Markdown with YAML frontmatter. The schema is in `vault/Home.md`.
- Secrets: **macOS Keychain** via `keyring` (`src/fly/secrets.py`, service `fly.<scope>`).
- Notifications: **ntfy** (default) or Pushover (`src/fly/notify.py`).
- Runs on this Mac through **launchd**.

## Keep the humans informed
- With **every behaviour change**, add an entry to `vault/Changelog.md` (newest first, plain language). If what the agent does or how changes, update `vault/About fly.md` too.
- `vault/` is not in git: locally it is a symlink to the Obsidian vault (e.g. in iCloud). `vault-template/` is the public starter vault. Daily backups go to `state/backups/`.

## Hard rules
- **This repository is public.** Never commit personal details: names, home address, travel dates presented as the owner's, balances, account status, emails, chat ids, or machine paths. Personal data lives in the vault, `state/` and `config/settings.local.toml` only.
- **No credit cards** in any recommendation. Target: 🟢 business **return ≤ A$5,000 per person all-in** (or one direction ≤ A$2,500); a normal cash business return is A$7–12k pp, ~A$6k is already good, and they can fly economy, so business is only worth a modest premium. Thresholds are in `vault/Strategy/Decision Rules.md`.
- **Read and notify only.** Never write code that purchases points, transfers points or books flights.
- Secrets must never appear in the vault, logs, git, or LLM prompts.
- On captcha or MFA, stop and notify the human. Never bypass them.
- Points and price maths must be deterministic code. The LLM extracts and judges, and every fact keeps its source URL and timestamp.
- Vault notes are the shared memory between the agent and the humans. Keep them readable, and use `[[wikilinks]]`.
