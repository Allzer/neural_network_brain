---
name: hermes-preview-pane-browser
description: "Use when asked to open a browser/page in Hermes' right panel"
version: 1.0.0
platforms: [linux]
metadata:
  hermes:
    tags: [hermes, desktop, preview, browser, right-panel]
    category: desktop
---

# Hermes right-panel browser (desktop preview pane)

Use when the user says «открой внутренний браузер / браузер в правой панели / превью-панель» — the
"Browser" tab docked to the right of the chat inside the Hermes desktop app (v1.0.8+). This is NOT
`browser_exec` (that one drives a headless Chromium in the background, no visible window).

## Procedure
0. **Default rule (user preference):** whenever the user asks to open, check, or automate a site and
   does NOT name a browser, use THIS right-panel browser (`desktop_preview` + `drive_preview`), not
   Firefox and not `browser_exec`. This applies to automation/scraping tasks too. Only touch an
   external browser when the user names it (e.g. «открой firefox»).
1. Call the deferred tool `desktop_preview` with `action="open"`, `url` = the page
   (bare domain fine, e.g. `hh.ru`, `https://hh.ru`), `label` optional tab title.
   - Load schema first via `tool_describe(["desktop_preview"])` if not already loaded.
   - `about:blank` returns `success: true` but does NOT open the pane — always pass a real URL.
   - It works when the pane is closed: the open call creates the pane and the Browser tab.
2. Verify that it loaded (the tool's success only means the event was emitted): first
   `desktop_preview action="read"` for title/URL/text; if the pane is on a login wall or read is
   inconclusive, capture the desktop with `timeout 20 spectacle -b -n -f -o /tmp/.../pane.png`
   then `vision_analyze` on the PNG — the right ~1/5 of the frame shows the tab, address bar and page.
   SSH-less Wayland: Spectacle is the only true desktop capture (see kde-wayland-window-control).
3. Report back what loaded (page title/content, URL in the address bar).

## Driving the page (drive_preview)
- `desktop_preview action="read"` returns the rendered visible text of loaded external pages
  (`{kind:"url", title, url, text, start, end, total_chars}`) — good for checking auth state,
  reading content, and verifying the result of an action. Use `start`/`count` to page.
- Before any click/type: `drive_preview action="elements"` inventories links/buttons/inputs with
  stable refs (`lnk-7`, `btn-…`). Click by ref: `drive_preview action="click", ref=…`. Responses
  come back as a delta (`added`/`removed`/`changed`) — trust it instead of re-reading everything.
- Refs die on navigation/reload; re-run `elements` after any page change before acting.
- If `desktop_preview action="read"` answers «The page has not finished loading…», the pane may just
  need a nudge: call `drive_preview action="elements"` (confirms the new DOM landed), then read again.
  A reload can take a few seconds before read answers normally.
- Other actions: `type` (`text`, `submit`), `scroll` (`to`/`amount`), `press` (`key`), `reload`, `back`,
  `forward` — refs behave the same way.
- Login walls: never invent credentials; use `browser_vault` on a login form or stop and tell the user.

## Known quirks
- No `browser.headed` config change is needed for this pane. (Setting `browser.headed true` only
  affects `browser_exec`'s Chromium and starts a separate visible window — not what's wanted.)
- `browser_exec` daemon can hang after a killed Chromium (`Page.navigate timed out … waiting for the
  daemon`): kill the `browser_harness.daemon` and `chromium-*` PIDs, then retry. `pkill -f` with a
  pattern that appears in its own bash command line kills your own shell — kill by PID instead.
