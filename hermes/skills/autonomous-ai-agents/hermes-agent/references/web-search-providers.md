# Web search & extract providers (config, install, diagnosis)

Covers: choosing/pinning a web provider, installing an optional provider package into the RUNNING process, the keyless rescue fallback, and ddgs (DuckDuckGo) engine quirks.

## Config keys and how to see what actually served a call

- Per-capability pins: `hermes config set web.search_backend <name>` and `hermes config set web.extract_backend <name>` (land under `web:` in the profile config.yaml). `web.backend` is the shared key; a per-capability pin wins for its capability only. Never hand-edit config.yaml.
- Confirm the live choice from the profile log instead of guessing: `grep -a "web_tools" $HERMES_HOME/logs/agent.log | tail` → lines `Web search via <provider>: '<query>'`. `web_extract` logs `Extracting content from N URL(s)`.
- Autodetect ladder lives in `tools/web_tools.py` (`_autodetect_backend`): keyed vendors first, then `_is_tool_gateway_ready()`, then `searxng`, `brave-free`, **`ddgs` (gated only on `import ddgs`)**, then plugin providers, then the keyless ring. A pin is strict: no probe, no silent reroute — a broken pin surfaces the vendor's own error.
- Keyless rescue: when the configured backend returns `success: false` (an error), `tools/web_tools.py` → `tools/web_tools_rescue.py` does a one-shot walk of the keyless ring (`exa, parallel, firecrawl, keenable`, `_KEYLESS_RING` in `plugins/web/keyless_mcp.py`) and annotates the result with `rescued_from` / `backend_error`. **A provider that returns `success: true` with an empty result list gets NO rescue** — so a provider that can return nothing must return `search_fail(...)` on empty, not an empty success. `web.keyless_fallback: false` disables the whole keyless tier.
- Keyless vendors support extraction too: pinning `web.extract_backend firecrawl` works with no API key and is a safe default when the chosen search provider cannot extract.

## Installing a provider's optional Python package (and the venv trap)

- `hermes tools post-setup <key>` — keys include `ddgs`, `chromium`, `lightpanda`, `cua_driver`, `kittentts`, `piper`, `xai_grok`, `openai_codex`. It installs into the NEWEST pm environment generation under `$HERMES_HOME/installs/*/environments/*/venv` and prints "Restart Hermes to use them.".
- pm retires older generations and launches the next Hermes process on the new one, but an ALREADY-RUNNING gateway keeps the venv it launched with. So the package is invisible to the live session until restart, and `web_search`/`web_extract` keep reporting it as missing while the CLI reports success.
- To make it importable without a restart, install into the running generation's venv:
  - find the generation from the live process: `grep -o "$HERMES_HOME/installs/[^ ]*" /proc/<gateway_pid>/maps | sed 's|/venv/lib.*||' | sort -u` (the one NOT matching the newest timestamp is the live one).
  - `uv` is not on PATH — use pm's own: `$HERMES_HOME/tools/uv-*/uv pip install --python <venv>/bin/python <pkg>==<version>`. Install the exact version the plugin's extras pin (e.g. `ddgs==9.16.1`); `--offline` fails unless the wheel is already cached.
- Plugin source edits under `$HERMES_HOME/hermes-agent/plugins/web/<name>/provider.py`: the child worker that runs the actual search re-imports from disk on every call, so `_run_ddgs_search`-style changes are live immediately; parent-side code (`search()`, `is_available()`) only reloads on gateway restart.
- These plugin files are tracked by the hermes-agent git checkout — `hermes update` overwrites local patches. Re-apply or report the loss after an update.

## ddgs (DuckDuckGo) specifics

- Search only, no extract. Installing `ddgs` makes `_ddgs_package_importable()` true, which can win autodetect for BOTH capabilities (the ddgs rung sits in the shared ladder) → `web_extract` then fails with "DuckDuckGo (ddgs) is a search-only backend". Always pin `web.extract_backend` (e.g. `firecrawl`) right after installing ddgs.
- ddgs 9.16.1 `auto` mixes engines and is mostly unusable: the `brave` engine returns JS-cloaked RELATIVE links (`/go/v1/<token>`, resolved only by Brave's WASM url-cloak — dead without a browser), and `duckduckgo`, `mojeek`, `startpage`, `wikipedia`, `grokipedia` usually answer "No results" from a rate-limited IP. `yahoo` returns clean absolute URLs.
- Verified patch in `provider.py::_run_ddgs_search`: `client.text(query, max_results=…, backend="yahoo")`, 2 attempts with ~1.5 s pause, keep only hits whose href starts with `http`; and `search()` returns `search_fail(...)` when the result list is empty so the keyless rescue covers rate-limited calls. Without the patch, results come back with `/go/v1/...` links that cannot be fetched.
- Yahoo rate-limits per IP within minutes of consecutive calls (transient "No results" that recover after a pause) — do not diagnose that as a broken install. Probe engines directly with a venv python: loop over `ddgs.engines.ENGINES["text"]` keys calling `DDGS(timeout=10).text(q, max_results=3, backend=NAME)` and print href prefixes.

## Restarting the process that actually serves the session

- A `hermes desktop` / app relaunch does NOT restart a detached gateway — the gateway pid and its start time stay the same, so plugin config/installs recorded in the new environment never load.
- Identify the live gateway by which process holds the profile log: `for p in $(ls /proc | grep -E '^[0-9]+$'); do ls -l /proc/$p/fd 2>/dev/null | grep -q "$HERMES_HOME/logs/agent.log" && echo $p; done`; then `ps -o pid,lstart,cmd -p <pid>` to see whether the start time is older than the change you made.
- `hermes gateway restart` from a terminal is the restart path. It interrupts the in-flight turn of a session served by that gateway, so when the user is waiting on an answer, tell them the command (or ask them to fully quit and relaunch the desktop app) instead of running it mid-turn.
- `hermes --version` may fail with "Could not resolve the stable source release: HTTP Error 403: rate limit exceeded" when the release check is rate-limited; it is not evidence of a broken install.
