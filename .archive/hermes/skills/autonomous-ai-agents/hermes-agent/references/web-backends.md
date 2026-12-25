# Web search & extract backends

`web_search` and `web_extract` resolve independently. Always check BOTH after any
backend change — they share one autodetect ladder but are pinned by separate keys.

Keys (`hermes config set web.<key> <value>`):

| Key | Effect |
|-----|--------|
| `web.search_backend` | strict pin for `web_search` only (no availability probe, no fallback) |
| `web.extract_backend` | strict pin for `web_extract` only |
| `web.backend` | shared pin for both |
| `web.keyless_fallback` | default `true` — keyless free-tier ring after keyed providers |

Resolution (`tools/web_tools.py`): capability pin > `web.backend` > autodetect
(keyed env vars → `nous` managed gateway → keyless ring `exa, parallel, firecrawl,
keenable`) > default `firecrawl`.

- `nous` is the managed gateway route (`firecrawl` for extract, `perplexity` for
  search). It errors "Nous Tool Gateway is not available (not entitled or
  unreachable)" when the profile has no entitlement — a plain vendor pin such as
  `firecrawl` uses the keyless free tier instead and works without any account.
- Read `_autodetect_backend` in `tools/web_tools.py` before promising what an
  unconfigured install will pick; free tiers trail paid, and `ddgs` sits in that
  ladder gated only on package importability.

## ddgs (DuckDuckGo, keyless)

Setup: `hermes tools post-setup ddgs` installs `ddgs` (+ `primp`, `lxml`), then
`hermes config set web.search_backend ddgs`.

**Pitfall — the running gateway cannot import the package it just installed.**
`post-setup` provisions a NEW pm environment generation
(`~/.hermes/installs/*/environments/<hash>/venv`), while a live gateway keeps the
older generation's venv on its `sys.path`. A pin then logs
`web_search backend 'ddgs' failed (ddgs package is not installed ...); one-shot
keyless rescue` and the rescue still returns results — the tool call looks
successful. Verify by reading the log line (`tools.web_tools: Web search via ddgs`)
and confirming no WARNING follows it; do not trust the tool's success alone.

Fix without restarting the gateway: find the venv the live process actually uses,
then install into it with the bundled uv (`uv` is not on PATH):

```bash
GWPID=$(pgrep -f 'hermes_cli.main' | head -1)
grep -o '/home/*/.hermes/installs/[^ ]*' /proc/$GWPID/maps | sed 's|/venv/lib.*||' | sort -u
UV=$(ls ~/.hermes/tools/uv-*/uv | head -1)
$UV pip install --python <venv>/bin/python ddgs==9.16.1   # try --offline first; the cache may already hold it
```

A restart is the clean path (`hermes gateway restart` / `/restart`) because the
next launch picks the newest generation — but that aborts the running turn when
the gateway also serves the current session.

**Pitfall — ddgs is search-only and hijacks extract autodetect.** `ddgs` is
gated only on `import ddgs` and sits in the shared autodetect tuple, so once the
package is importable it also wins the ladder for `web_extract`, which fails with
"DuckDuckGo (ddgs) is a search-only backend and cannot extract URL content".
Whenever you make ddgs importable (or pin it), pin `web.extract_backend` to a
capable provider in the same step — e.g.
`hermes config set web.extract_backend firecrawl` (keyless tier, no API key).

## Verification recipe

1. `web_search` once → `grep -a 'tools.web_tools' <profile>/logs/agent.log | tail -3`
   must show `Web search via <backend>` with no `WARNING` on the next line.
2. `web_extract` one URL → must return content, not a search-only / gateway error.
3. Only then report success; the pin alone is not evidence the backend loaded.
