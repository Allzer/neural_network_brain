# Troubleshooting

### Voice not working
1. Check `stt.enabled: true` in config.yaml
2. Verify provider: `python -c "import pm; pm.sync_venv(['stt-whisper'], explicit=True)"` or set API key
3. In gateway: `/restart`. In CLI: exit and relaunch.

### Tool not available
1. `hermes tools` — check if toolset is enabled for your platform
2. Some tools need env vars (check `.env`)
3. `/reset` after enabling tools

### Model/provider issues
1. `hermes doctor` — check config and dependencies
2. `hermes auth` — re-authenticate OAuth providers (or `hermes auth add <provider>`)
3. Check `.env` has the right API key
4. **GitHub Copilot** (`copilot` / `copilot-acp`) lives in the `github-copilot` labs plugin (`hermes plugins install github-copilot`); sign in with `hermes auth add copilot` — `gh` CLI logins are not read.

### Changes not taking effect
- **Tools/skills:** `/reset` starts a new session with updated toolset
- **Config changes:** In gateway: `/restart`. In CLI: exit and relaunch.
- **Code changes:** Restart the CLI or gateway process
- **A newly installed web backend (e.g. `ddgs`) is not importable in the live gateway** — `hermes tools post-setup <backend>` provisions a new pm environment generation, which a running gateway does not pick up until restart; the pinned backend then fails and a silent keyless rescue answers instead. Install into the venv the live process uses, and pin `web.extract_backend` too — see `references/web-backends.md`.

### web_extract shows a stale page (result caching)
`web_search`/`web_extract` cache results for 20 minutes (PR #94618) — a
repeat fetch of the same URL within the TTL is served from cache, which
can look like "my website changes aren't showing up."

Automatic carveouts (always fetched live, never cached):
- localhost / 127.0.0.1 / `*.local` / `*.localhost` / single-label LAN
  hostnames / private + link-local IP ranges (dev servers, hot-reload
  builds, chat-GUI artifact previews)
- URLs matched by `security.website_blocklist`
- failed responses and keyless-rescue-served responses

Developing a site tested over the PUBLIC internet (Vercel/Netlify
preview, ngrok/cloudflared tunnel, staging domain)? Public DNS isn't
auto-carved-out — list the host in config.yaml:

```yaml
web:
  cache_exempt_hosts:      # always fetched live; effective immediately
    - mysite.vercel.app
    - "*.ngrok-free.app"
    - mysite.dev           # suffix match: also covers preview.mysite.dev
```

Blunt instruments: `web.cache_ttl_minutes: 1` (min) or
`web.cache_enabled: false` disables both caches entirely.

### Skills not showing
1. `hermes skills list` — verify installed
2. `hermes skills config` — check platform enablement
3. Load explicitly: `hermes -s name` (or the skill's own `/<name>` slash command)

### Gateway issues
Check logs first: `read_file` the last page of `~/.hermes/logs/gateway.log` (offset from `total_lines`), or `search_files` it for `[Ff]ailed to send|[Ee]rror` (matches come back oldest first, 50 at a time: for the newest, repeat with `offset` 50, 100, … until a call returns fewer than 50).

Common gateway problems:
- **Gateway dies on SSH logout**: Enable linger: `sudo loginctl enable-linger $USER`
- **Gateway dies on WSL2 close**: WSL2 requires `systemd=true` in `/etc/wsl.conf` for systemd services to work. Without it, gateway falls back to `nohup` (dies when session closes).
- **Gateway crash loop**: Reset the failed state: `systemctl --user reset-failed hermes-gateway`
- **Platform "not connected" / cron `blocked_config` / `hermes send` says "No home channel set"**: platform credentials and the home channel are per PROFILE (a profile does not inherit the root `.env`); a job is validated against the profile that owns it and is blocked before the agent runs. See `references/messaging-delivery-and-profiles.md`.
- **Two profiles sharing one bot token**: the multiplex refuses the second adapter — `both configure telegram with the same credential — refusing to start the duplicate`. Give each profile its own bot.

### Checking a messaging platform end-to-end (Telegram)

Use the standard Hermes commands for the active profile (`$HERMES_HOME`) — they resolve the
profile's own credentials; never echo or dump the profile's secrets file.

1. **Gateway alive?** `hermes gateway status` (multiplexer PID and served profiles) and
   `hermes gateway list`. A profile's gateway can be served by the default-profile multiplexer —
   status may list it under "Other profiles".
2. **Setup sane?** `hermes doctor` runs static checks including platform configuration.
3. **Adapter connected?** Read/search the profile's `logs/gateway.log` for `[Telegram]`: healthy
   means `Connected to Telegram (polling mode)`, `polling confirmed healthy: getUpdates
   progressing`, `set_my_commands OK`. Check `logs/errors.log` for send failures; the standard
   WARN lines at connect time are normal, not errors.
4. **Home channel set?** `hermes config get platforms.telegram.home_channel` — a missing block
   explains `No home channel set for telegram …` from bare `hermes send --to telegram` and breaks
   cron delivery. Set it by sending `/sethome` in the bot chat (or via `hermes gateway setup`);
   see `references/messaging-delivery-and-profiles.md`. Profiles do not inherit the default
   profile's config or secrets.
5. **Never call Telegram `getUpdates` by hand while the gateway runs** — the gateway holds the
   single long poll, so a manual call makes it fail with `409 Conflict`. Verify from the logs.
6. **Outbound:** `hermes send --list` shows known targets; `hermes send --to telegram:<chat_id>
   --json "<text>"` → `{"success": true, "message_id": "N"}` is the delivery proof. Bare
   `hermes send --to telegram --json "<text>"` proves the home channel. `hermes send` talks to the
   Bot API directly (no gateway needed), so it validates credentials, not the gateway's own reply
   path. Confirm the user actually saw the test message in the intended chat before claiming it
   reached the right person.
7. **Inbound path is separate:** the adapter being connected does not prove the gateway replies.
   Only after a real `platform=telegram` inbound line and a matching `response ready` in
   `gateway.log` is the loop verified — otherwise state plainly that inbound is untested and ask
   the user to message the bot.

Deep reference: `references/messaging-delivery-and-profiles.md` (per-profile credentials, home
channel, cron preflight `blocked_config`, two cron stores).

### Platform-specific issues
- **Discord bot silent**: Must enable **Message Content Intent** in Bot → Privileged Gateway Intents.
- **Slack bot only works in DMs**: Must subscribe to `message.channels` event. Without it, the bot ignores public channels.
- **Windows-specific issues** (`Alt+Enter` newline, WinError 10106, UTF-8 BOM config, line endings): see `references/windows-quirks.md`.

### Auxiliary models not working
If `auxiliary` tasks (vision, compression, session_search) fail silently, the `auto` provider can't find a backend. Either set `OPENROUTER_API_KEY` or `GOOGLE_API_KEY`, or explicitly configure each auxiliary task's provider:
```bash
hermes config set auxiliary.vision.provider <your_provider>
hermes config set auxiliary.vision.model <model_name>
```

### "Reset permissions" / auto-approving everything
See `references/security-privacy.md` — wipe the "Always allow" stores, don't touch yolo mode.

