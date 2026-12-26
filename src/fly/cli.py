"""`fly` command-line entry point."""

from __future__ import annotations

import typer
from rich import print

from . import llm, notify, secrets
from .config import load_settings
from .vault import Vault

app = typer.Typer(help="Proactive frequent-flyer points hunting agent.", no_args_is_help=True)
secrets_app = typer.Typer(help="Manage secrets in the macOS Keychain.", no_args_is_help=True)
app.add_typer(secrets_app, name="secrets")


@secrets_app.command("set")
def secrets_set(scope: str, key: str,
                from_env: str = typer.Option(None, help="Read the value from this env var."),
                stdin: bool = typer.Option(False, help="Read the value from stdin.")):
    """Store a secret, e.g. `fly secrets set qantas password` (prompted, hidden)."""
    import os
    import sys
    if from_env:
        value = os.environ[from_env]
    elif stdin:
        value = sys.stdin.readline().strip()
    else:
        value = typer.prompt(f"{scope}/{key}", hide_input=True)
    secrets.set(scope, key, value)
    print(f"[green]Stored {scope}/{key} in Keychain.[/green]")


@secrets_app.command("check")
def secrets_check():
    """Show which expected secrets are present (never prints values)."""
    expected = [
        ("openai", "api_key"), ("ntfy", "topic"),
        ("qantas", "member_number"), ("qantas", "password"),
        ("krisflyer", "member_number"), ("krisflyer", "password"),
        ("velocity", "member_number"), ("velocity", "password"),
        ("outlook", "client_id"), ("seatsaero", "api_key"), ("serpapi", "api_key"),
        ("telegram", "bot_token"), ("telegram", "chat_id"),
    ]
    for scope, key in expected:
        mark = "[green]✓[/green]" if secrets.has(scope, key) else "[red]✗[/red]"
        print(f"{mark} {scope}/{key}")


telegram_app = typer.Typer(help="Telegram notifications.", no_args_is_help=True)
app.add_typer(telegram_app, name="telegram")


@telegram_app.command("setup")
def telegram_setup(wait: int = typer.Option(120, help="Seconds to wait for your /start message.")):
    """Link fly to your Telegram chat. First: `fly secrets set telegram bot_token` (from @BotFather)."""
    import time

    if not secrets.has("telegram", "bot_token"):
        print("[red]No bot token.[/red] Create a bot with @BotFather in Telegram, then run: "
              "fly secrets set telegram bot_token")
        raise typer.Exit(1)
    me = notify.telegram_api("getMe")
    print(f"Bot: @{me['username']}. Open Telegram, find @{me['username']} and send it: /start")
    offset, deadline = None, time.time() + wait
    while time.time() < deadline:
        ups = notify.telegram_api("getUpdates", {"timeout": 20, **({"offset": offset} if offset else {})})
        for u in ups:
            offset = u["update_id"] + 1
            m = u.get("message") or {}
            chat = m.get("chat") or {}
            if chat.get("type") == "private" and (m.get("text") or "").startswith("/start"):
                secrets.set("telegram", "chat_id", str(chat["id"]))
                notify.telegram_api("getUpdates", {"offset": offset, "timeout": 0})  # mark as read
                notify.telegram_send("fly is connected ✈️", f"Hi {chat.get('first_name', '')}! fly will send "
                                     "flight deals here. Low-priority messages arrive silently.")
                print(f"[green]Linked to {chat.get('first_name', '')} (chat id stored in Keychain).[/green] "
                      "Turn it on in config/settings.toml: providers = [\"ntfy\", \"telegram\"]")
                return
    print("[yellow]No /start received in time. Run it again.[/yellow]")
    raise typer.Exit(1)


@app.command()
def notify_test(message: str = "Hello from fly 🛫"):
    """Send a test push notification."""
    st = load_settings()
    errors = notify.send(st, "fly test", message, tags=["airplane"])
    for p in notify.providers(st):
        bad = [e for e in errors if e.startswith(p + ":")]
        print(f"[red]✗ {bad[0]}[/red]" if bad else f"[green]✓ {p}[/green]")


@app.command()
def llm_test(provider: str = typer.Option(None, help="openai or ollama")):
    """Ask the configured LLM a one-liner to check connectivity."""
    s = load_settings()
    out = llm.chat(s, [{"role": "user", "content": "Reply with exactly: ready for takeoff"}],
                   provider=provider)
    print(f"[cyan]{provider or s.llm_provider}[/cyan]: {out}")


@app.command()
def journal(entry: str):
    """Append a manual entry to today's vault journal."""
    p = Vault(load_settings()).journal(entry)
    print(f"Wrote {p}")


@app.command()
def run(dry_run: bool = typer.Option(False, help="Plan and act, but don't send pushes.")):
    """One proactive agent cycle (what launchd runs every few hours)."""
    from .agent import Agent
    print(Agent(dry_run=dry_run).run())


@app.command()
def awards():
    """Sweep seats.aero award space now and update the vault."""
    from .agent import Agent
    print(Agent().award_sweep())


@app.command()
def check(source: str):
    """Check one vault source now, e.g. `fly check "Point Hacks"`."""
    from .agent import Agent
    print(Agent().check_source(source))


@app.command()
def research(question: str):
    """Run one web-research action and apply findings to the vault."""
    from .agent import Agent
    print(Agent().research(question, "manual"))


@app.command()
def weekly(dry_run: bool = typer.Option(False, help="Write the note but don't push.")):
    """Build the weekly summary now (normally sent Sundays)."""
    from .agent import Agent
    print(Agent(dry_run=dry_run).weekly_summary(force=True))


@app.command()
def tidy():
    """Consolidate open leads (close duplicates/stale, merge, cap high priority)."""
    from .agent import Agent
    print(Agent().consolidate_leads())


@app.command()
def cash(dry_run: bool = typer.Option(False, help="Don't send pushes.")):
    """Cash business fares: read sale feeds, run due calendar sweeps, verify and alert (SerpApi budgeted)."""
    from .agent import Agent
    from .cash import CashWatcher

    agent = Agent(dry_run=dry_run)
    print(CashWatcher(agent).run())
    print(agent.compare())


@app.command()
def compare():
    """Replay saved searches locally. No notifications, state writes or network requests."""
    from .agent import Agent
    from .board import publish

    typer.echo(publish(Agent(dry_run=True),offline=True))


LAUNCHD_LABEL = "com.fly.agent"
DASH_LABEL = "com.fly.dashboard"


def _launchd_restart(label: str, plist, data: dict | None) -> None:
    """Unload, wait until the old process is gone, then load the new plist (None = just unload)."""
    import plistlib
    import subprocess
    import time
    uid = subprocess.run(["id", "-u"], check=False, capture_output=True, text=True).stdout.strip()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{label}"], check=False, capture_output=True)
    for _ in range(40):
        if subprocess.run(["launchctl", "print", f"gui/{uid}/{label}"], check=False, capture_output=True).returncode:
            break
        time.sleep(0.5)
    if data is None:
        plist.unlink(missing_ok=True)
        return
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(data))
    subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], check=True)


@app.command()
def dashboard(action: str = typer.Argument("build", help="build | open | serve | stop | status"),
              port: int = 8765,
              lan: bool = typer.Option(True, help="Serve on the home network (phone access), not only this Mac.")):
    """Build the HTML dashboard from saved data (no searches); `serve` keeps it on http://<this Mac>:PORT."""
    import shutil
    import socket
    import subprocess
    from pathlib import Path

    from . import dashboard as dash
    from .agent import Agent
    plist = Path.home() / "Library" / "LaunchAgents" / f"{DASH_LABEL}.plist"
    uid = subprocess.run(["id", "-u"], check=False, capture_output=True, text=True).stdout.strip()
    if action in ("build", "open", "serve"):
        out = dash.build(Agent(dry_run=True))
        print(f"Dashboard → {out}")
        if action == "open":
            subprocess.run(["open", str(out)], check=False)
    if action == "serve":
        data = {
            "Label": DASH_LABEL,
            # through uv, like the agent job: macOS grants iCloud Drive (vault) access per launching program
            "ProgramArguments": [shutil.which("uv") or "/opt/homebrew/bin/uv", "run", "--project", str(dash.ROOT),
                                 "fly", "web", "run", "--port", str(port)] + ([] if lan else ["--no-lan"]),
            "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
            "WorkingDirectory": str(dash.ROOT),
            "RunAtLoad": True,
            "KeepAlive": True,
            "StandardErrorPath": str(dash.ROOT / "logs" / "dashboard.err"),
        }
        _launchd_restart(DASH_LABEL, plist, data)
        host = socket.gethostname().removesuffix(".local") + ".local" if lan else "localhost"
        print(f"[green]Serving http://{host}:{port}/ (rebuilt after every run)[/green]")
    elif action == "stop":
        _launchd_restart(DASH_LABEL, plist, None)
        print("[yellow]Dashboard server stopped.[/yellow]")
    elif action == "status":
        r = subprocess.run(["launchctl", "print", f"gui/{uid}/{DASH_LABEL}"], check=False, capture_output=True, text=True)
        print(r.stdout[:600] or "not serving")


@app.command()
def schedule(action: str = typer.Argument(..., help="install | uninstall | status"),
             every_hours: int = 3):
    """Manage the launchd job that runs the agent on this Mac."""
    import plistlib
    import shutil
    import subprocess
    from pathlib import Path

    from .config import ROOT
    plist = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
    uid = subprocess.run(["id", "-u"], check=False, capture_output=True, text=True).stdout.strip()
    if action == "install":
        (ROOT / "logs").mkdir(exist_ok=True)
        data = {
            "Label": LAUNCHD_LABEL,
            "ProgramArguments": [shutil.which("uv") or "/opt/homebrew/bin/uv", "run", "--project", str(ROOT),
                                 "fly", "run"],
            "WorkingDirectory": str(ROOT),
            "StartInterval": every_hours * 3600,
            "RunAtLoad": True,
            "StandardOutPath": str(ROOT / "logs" / "agent.log"),
            "StandardErrorPath": str(ROOT / "logs" / "agent.err"),
            "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
        }
        plist.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"], check=False, capture_output=True)
        plist.write_bytes(plistlib.dumps(data))
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], check=True)
        print(f"[green]Installed: runs every {every_hours}h → {plist}[/green]")
    elif action == "uninstall":
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"], check=False, capture_output=True)
        plist.unlink(missing_ok=True)
        print("[yellow]Uninstalled.[/yellow]")
    else:
        r = subprocess.run(["launchctl", "print", f"gui/{uid}/{LAUNCHD_LABEL}"], check=False, capture_output=True,
                           text=True)
        print(r.stdout[:800] or "not installed")


@telegram_app.command("listen")
def telegram_listen(install: bool = typer.Option(False, help="Keep it running in the background (launchd)."),
                    uninstall: bool = typer.Option(False, help="Stop the background listener.")):
    """Two-way chat with the bot: family add and manage their own searches (/new, /list, /pause…)."""
    import shutil
    from pathlib import Path

    from . import telegram_bot
    from .config import ROOT
    label = "com.fly.telegram"
    plist = Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    if install or uninstall:
        if uninstall:
            _launchd_restart(label, plist, None)
            print("[yellow]Telegram listener stopped.[/yellow]")
            return
        _launchd_restart(label, plist, {
            "Label": label, "ProgramArguments": [shutil.which("uv") or "/opt/homebrew/bin/uv", "run", "--project",
                                                 str(ROOT), "fly", "telegram", "listen"],
            "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
            "WorkingDirectory": str(ROOT), "RunAtLoad": True, "KeepAlive": True,
            "StandardErrorPath": str(ROOT / "logs" / "telegram.err")})
        print("[green]Telegram listener running in the background.[/green]")
        return
    telegram_bot.listen()


web_app = typer.Typer(help="The web app: trips, trip settings, family.", no_args_is_help=True)
app.add_typer(web_app, name="web")


@web_app.command("passcode")
def web_passcode(name: str = typer.Argument(None, help="Whose passcode. Default: the person who runs fly.")):
    """Set someone's passcode for signing in on the home network."""
    from . import accounts, people
    from .vault import Vault
    folks = people.load(Vault(load_settings()))
    name = name or people.primary_admin_name()
    if name not in folks:
        print("[red]Nobody with that name uses fly. Add them with `fly people add`.[/red]")
        raise typer.Exit(1)
    code = typer.prompt(f"New passcode for {name}", hide_input=True, confirmation_prompt=True)
    try:
        accounts.set_passcode(name, code)
    except ValueError as e:
        print(f"[red]Not saved: {e}.[/red]")
        raise typer.Exit(1) from None
    print("[green]Passcode saved (hashed) in the Keychain.[/green]")


@web_app.command("run")
def web_run(port: int = 8765, lan: bool = typer.Option(True, help="Listen on the home network.")):
    """Run the web app in the foreground (`fly dashboard serve` keeps it running in the background)."""
    from . import accounts, people, webapp
    from .vault import Vault
    people.load(Vault(load_settings()))
    if not (secrets.has("web", "passcode") or accounts.ready(people.primary_admin_name() or "")):
        print("[yellow]No passcode yet: run `fly web passcode` first, or nobody can sign in.[/yellow]")
    webapp.serve(port, lan)


people_app = typer.Typer(help="People who use fly and how they get messages.", no_args_is_help=True)
app.add_typer(people_app, name="people")


@people_app.command("add")
def people_add(name: str, email: str = typer.Option(None, help="Email address (messages by email, or sign-in "
                                                                "from outside home)."),
               by_email: bool = typer.Option(False, "--by-email", help="Send messages by email, not Telegram."),
               admin: bool = typer.Option(False, help="Can see everything and change settings."),
               searches: int = typer.Option(6, help="Cash searches per month.")):
    """Add a person. Telegram: prints the personal invite link to send them."""
    from . import people
    from .vault import Vault
    v = Vault(load_settings())
    p = people.add(v, name, "email" if by_email else "telegram", email, "admin" if admin else "member", searches)
    v.journal(f"👤 added {p.name} ({p.channel})")
    link = people.invite_link(p) if p.channel == "telegram" else None
    print(f"[green]Added {p.name}.[/green]" + (f" Send them this link: {link}" if link else ""))


@people_app.command("list")
def people_list():
    """Show everyone, their message channel and whether Telegram is linked."""
    from . import people
    from .vault import Vault
    for p in people.load(Vault(load_settings())).values():
        status = ("linked" if p.reachable else "not linked yet") if p.channel == "telegram" else (p.email or "no email")
        print(f"{p.name:15} {p.role:7} {p.channel:9} {status:15} {p.searches_per_month} cash searches/month")


@people_app.command("invite")
def people_invite(name: str):
    """Make a fresh Telegram invite link for someone."""
    import secrets as pysecrets

    from . import people
    from .vault import Vault
    v = Vault(load_settings())
    p = people.load(v)[name]
    p.invite_code = pysecrets.token_urlsafe(9)
    people.save(v, p)
    print(people.invite_link(p) or "[red]No Telegram bot configured.[/red]")


watch_app = typer.Typer(help="Flexible searches (watches).", no_args_is_help=True)
app.add_typer(watch_app, name="watches")


@watch_app.command("check")
def watches_check(dry_run: bool = typer.Option(False, help="Search, but don't send messages.")):
    """Check due searches now (normally part of every run)."""
    from . import watches
    from .agent import Agent
    print(watches.run(Agent(dry_run=dry_run)))


if __name__ == "__main__":
    app()
