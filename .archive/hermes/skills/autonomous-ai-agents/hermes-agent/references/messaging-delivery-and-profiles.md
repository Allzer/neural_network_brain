# Messaging delivery, profiles, and the home channel

Depth for: "bot connected but no messages arrive", `hermes send` failing, cron jobs failing with
`no gateway credentials configured` / `No home channel set`, bot tokens in the wrong profile,
and checking a Telegram connection end-to-end.

## Rules that decide almost every case

- **One bot credential belongs to exactly ONE profile.** The multiplexer refuses to start a
  duplicate: `Profile 'default' and 'X' both configure telegram with the same credential — refusing
  to start the duplicate (one credential cannot be consumed twice)`. Move the credential between
  profiles instead of copying it into two secrets files.
- **Profiles do not inherit the default profile's secrets or config.** Each profile resolves its
  credentials and home channel from its own `$HERMES_HOME` (config file + secrets file under that
  directory; the default profile's `HERMES_HOME` is `~/.hermes`). A value that works in `default`
  is invisible to `profiles/<name>`. For the same reason, platform settings belong in the profile
  that is supposed to send/receive there.
- **The secrets file is secrets-only.** Never echo, copy or dump it; never paste a token into a
  document, chat or skill. Configure values through the standard Hermes interfaces (`hermes setup`,
  `hermes gateway setup`, `hermes config set`), not by editing the file by hand.
- **A cron job delivers only to platforms connected in the profile that OWNS the job.** The
  pre-dispatch check (`cron/scheduler_preflight.py::_preflight_check_delivery`) loads
  `load_gateway_config()` for the job's profile and compares `get_connected_platforms()`. If the
  platform is missing, the run is blocked *before any model call*: `status=blocked_config`,
  `delivery_outcome=suppressed`, log line `… BLOCKED by pre-dispatch config validation … (no LLM
  call was made)`. The task did NOT run — it is not just a failed notification.
- **`deliver=<platform>` / `inbox,<platform>` and bare `hermes send --to <platform>` also need the
  home channel in that same profile.** Missing → `No home channel set for telegram to determine
  where to send the message`.
- **Duplicated jobs across profiles are a common accidental state** (same job name, two profiles).
  Always list jobs in BOTH places before diagnosing: `~/.hermes/cron/jobs.json` (default profile)
  and `~/.hermes/profiles/<name>/cron/jobs.json` (profile stores; also `cron/executions.db`,
  `cron/deliveries.db`). Keep ONE job — in the profile that owns the bot credential — and
  pause/remove the other.

## Home channel: what it is for

Default destination for Hermes-initiated messages: cron deliveries, `hermes send --to <platform>`
without a chat id, gateway online / restart / shutdown notices, operator warnings (cron store
problems, grant expiry, unauthorized-sender notice), handoff targets. Replies to a user's inbound
message go back to the originating chat and do NOT need a home channel.

Canonical storage: `platforms.<platform>.home_channel` block in that profile's `config.yaml`
(`platform`, `chat_id`, `name`, optional `thread_id` / `user_id`).

Safe ways to set it:
- Ask the user to send `/sethome` in the bot chat — this persists both the config block and the
  legacy `<PLATFORM>_HOME_CHANNEL` env var and syncs the live gateway.
- The `hermes gateway setup` wizard offers the home channel while configuring a platform.
- Inspect the resolved value without printing any secret:
  `hermes config get platforms.<platform>.home_channel`.
- Do NOT hand-edit `config.yaml`; use the commands above (a stray indent can break the live
  gateway).
- The bot cannot start a chat by itself: the `chat_id` must be a chat where that bot already has a
  conversation (the user must have written to it at least once).

## Verification recipe (Telegram, standard Hermes commands only)

No script needs to read the secrets file — the CLI resolves credentials for the active profile
(`$HERMES_HOME`). Point `HERMES_HOME` at the profile you are diagnosing first.

- `hermes gateway status` — gateway alive, multiplexer PID, which profiles it serves;
  `hermes gateway list` — every profile and its gateway state.
- `hermes doctor` — static setup checks, including platform configuration.
- `hermes config get platforms.telegram` — platform block and `home_channel` for the active
  profile (no secret values in the output).
- `hermes send --list` — delivery targets known to the active profile.
- Adapter health from the profile's `logs/gateway.log` (read/search the log): healthy means
  `[Telegram] Connected to Telegram (polling mode)`,
  `Telegram polling confirmed healthy: getUpdates progressing`, `set_my_commands OK`.
- Outbound proof: `hermes send --to telegram:<chat_id> --json` → `{"success": true, "chat_id": …,
  "message_id": "N"}`; bare `hermes send --to telegram --json` proves the home channel and returns a
  `note` naming it. The `message_id` is the delivery proof.
- Cron proof: `hermes cron list`, then `hermes cron run <job_id>` → `Ran now: succeeded`; confirm in
  the profile's cron DB (`executions.db` row `status=completed`, `delivery_outcome=delivered`;
  `deliveries.db` `status=delivered`) and in `logs/agent.log`: `Job '<id>': delivered to
  telegram:<chat> via live adapter … message_id=`.
- Inbound proof is separate: the adapter being connected does not prove the gateway replies. Only
  a real `platform=telegram` inbound line plus a matching `response ready` in `gateway.log`
  verifies the loop — otherwise state plainly that inbound is untested and ask the user to message
  the bot.
- Never call Telegram `getUpdates` by hand while the gateway runs: the gateway holds the single
  long poll, and a manual call makes it fail with `409 Conflict`. Read the logs instead.

## Cron preflight: `delivery platform 'X' has no gateway credentials configured`

- `[blocked_config]` vs `[blocked_config:silent]`: the same finding; `:silent` only marks that the
  failure notice was not broadcast. `executions.delivery_outcome` is `suppressed` for the silent
  variant, `failed` when the delivery attempt itself ran.
- Fixes, in order of preference: keep the job in the profile that owns the bot credential; drop
  the platform from `deliver` (`deliver: inbox`); or provision a separate bot for this profile.
- A satellite profile whose deliveries are routed by the primary gateway via `profile_routes` is
  exempt; a plain second profile is not.

## Two cron stores — check both

- Jobs, executions and deliveries are per profile: `~/.hermes/cron/jobs.json` (default) and
  `~/.hermes/profiles/<name>/cron/jobs.json`. The dashboard can show jobs from either — the same
  task is often duplicated across profiles (created once per profile by different sessions).
  Compare `id`, `deliver`, `last_status` before diagnosing.
- `cron/executions.db` table `executions`: `started_at, finished_at, status, delivery_outcome,
  error`. `cron/deliveries.db` table `deliveries`: `status`, `error`, and `owner_pid` /
  `owner_started_at` — the pid that attempted delivery, which shows whether failures began with a
  gateway restart (old pid delivered, new pid blocked).
- Root-profile logs: `~/.hermes/logs/gateway.log` and `~/.hermes/logs/gateway-restart.log`
  (the restart transcript repeats the cron warnings and the multiplex/credential errors of the
  restart). Profile logs live in `profiles/<name>/logs/`.

## Pitfalls

- The shell session often runs with `HERMES_HOME=<profile>` exported. `hermes cron …` then acts on
  THAT profile, not the profile of the cwd — `Job … not found` means wrong profile. Address the
  default profile explicitly: `HERMES_HOME=~/.hermes hermes cron pause <id>`.
- A job's sibling profile may hold a *different copy* of the script/cookie DB (e.g.
  `~/.hermes/scripts/x.py` vs `~/.hermes/profiles/<p>/scripts/x.py`, different browser
  partitions). Move the job first, then diff the two copies — they are not guaranteed identical.
- Passing log output through `tail`/`head` hides the real exit code; re-run the probe cleanly when
  a failure indicator appears in the text.
- Prefer standard CLI commands over scripts that import Hermes internals (`gateway.config`,
  `hermes_cli.config`): the bundled `~/.hermes/tools/python-3.*/bin/python3` may lack their
  dependencies (`ruamel`). If a script must import them, run it with a Python that already has the
  deps and with `PYTHONPATH=~/.hermes/hermes-agent` and `HERMES_HOME=<profile>`; do not pip install
  into the tool python.
- Transient `ConnectTimeout` bursts to Telegram API IPs / `api.telegram.org` happen; the adapter
  logs `reconnecting`, then `Telegram polling recovered: getUpdates progressing`. Treat one
  recovered burst as network noise, not a config fault (verify with the outbound proof above).
- Changing a job's `deliver`: `hermes cron edit <id> --deliver inbox,telegram` (comma list; `inbox`
  alone is valid). `no_agent`/script-only jobs cannot deliver to `inbox`.
