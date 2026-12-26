# Family access from outside home (Cloudflare Tunnel + Access)

This is a one-time setup, done by whoever runs fly (the admin). Family then open a web address, type their email, and enter the code Cloudflare emails them. They never see Cloudflare. fly still runs only on this Mac; Cloudflare only passes signed-in people through to it.

Cost: Cloudflare's free plan covers this (Zero Trust free tier: up to 50 users). You need a domain on Cloudflare, about A$15–20 a year if you don't have one.

## 1. Cloudflare account and domain
1. Create a free account at dash.cloudflare.com.
2. Add a domain you own (or buy one in Cloudflare Registrar). Follow Cloudflare's steps to change its nameservers.

## 2. Tunnel from this Mac
```sh
brew install cloudflared
cloudflared tunnel login                 # opens the browser; pick your domain
cloudflared tunnel create fly
cloudflared tunnel route dns fly fly.<your-domain>
```
Create `~/.cloudflared/config.yml`:
```yaml
tunnel: fly
credentials-file: /Users/<you>/.cloudflared/<tunnel-id>.json
ingress:
  - hostname: fly.<your-domain>
    service: http://127.0.0.1:8766     # fly's tunnel listener: localhost only, port = web port + 1
  - service: http_status:404
```
Keep it running in the background: `sudo cloudflared service install` (or `brew services start cloudflared`).

## 3. Access: only your family can get in
In the Cloudflare dashboard, go to **Zero Trust → Access → Applications → Add an application → Self-hosted**:
- Application domain: `fly.<your-domain>`.
- Policy: **Allow**. Include **Emails**: list each family member's address.
- Login method: **One-time PIN** (codes by email; nobody needs a password).
- After saving, open the application and copy its **Application Audience (AUD) Tag**.
- Your team domain is shown under **Zero Trust → Settings → Custom pages**, e.g. `yourteam.cloudflareaccess.com`.

## 4. Tell fly
Add to `config/settings.local.toml` (not in git):
```toml
[web]
team_domain = "yourteam.cloudflareaccess.com"
access_aud = "<the AUD tag>"
```
Then restart the web app: `uv run fly dashboard serve`. fly now also listens on `127.0.0.1:8766`. It only accepts requests carrying a Cloudflare Access token that is correctly signed for your team and this application. It matches the token's email to a person in `vault/People` (their `email` field). Anyone else sees "Not set up for you yet".

## 5. Each family member
1. On the People page, add them with their email address (and Telegram or email for messages).
2. Send them `https://fly.<your-domain>`. They enter their email, then the code they receive, and see their **Trips**.

## Safety notes
- Without step 3, fly's tunnel listener rejects everyone: no valid Access token, no entry. Still, never route the tunnel to port 8765 (the home-network listener).
- Members only see and change their own trips, plus those shared with them. Admins (role `admin`) see the dashboard, settings and people.
- To remove someone, delete their email from the Access policy and from their People note.
