# Hermes desktop app UI tools (preview pane, panes, tabs)

Use when the user asks about something visible in the Hermes desktop app window — the right-side pane, a
"Browser" tab, the preview, or another pane: «правая панель», «внутренний браузер Hermes», «открой вкладку
Browser», «покажи в превью», «правая панель с браузером».

## Terminology — preview pane vs `browser_exec`
- The right-hand pane beside the chat with a **Browser** tab and address bar is the **desktop preview pane**,
driven by the `desktop_ui` tools (`desktop_preview`, `focus_pane`, …). «Внутренний браузер Hermes» and
«правая панель» mean this.
- `browser_exec` is a different thing: a separate headless Chromium (packaged under
`~/.hermes/tools/chromium-*/`, launched with `--headless=new` unless `browser.headed` is on) used for agent web
work; it is invisible on the desktop and has no window.
- Default to this pane for any web task unless the user names another browser: the standing preference
is to open, check, and automate sites in the right-panel browser (`desktop_preview` + `drive_preview`),
not `browser_exec` or Firefox. Only use another browser when the user says so explicitly.
- When the wording is genuinely ambiguous, look once at the screen (screenshot, below) instead of guessing —
a screenshot the user attaches shows the pane they mean.

## Procedure — open the browser tab in the right pane
1. `desktop_preview(action="read")` — tells whether a tab is already loaded (`kind`, `url`, `title`, `text`).
   The error "No preview tab answered: no page is loaded …" means only that nothing is loaded yet (or the pane
   is closed) — it is not a tool failure.
2. `desktop_preview(action="open", url="https://<real page>", label="Browser")` → returns
   `{"success": true, "url": …, "label": …}`. The pane opens beside the chat for the current window.
3. Pass a **real URL or an existing file path**; a blank target like `about:blank` returns success but the pane
   does not visibly appear — open an http(s) URL (or a local .html path) instead.
4. Verify it loaded: `desktop_preview(action="read", start=0, count=2000)` returns the rendered visible text
   of loaded external pages (`{kind:"url", title, url, text, start, end, total_chars}`). A transient
   «The page has not finished loading…» right after opening/reload settles in a second or two — call
   `drive_preview(action="elements")` to confirm the DOM landed, then read again. Use Spectacle + vision only
   when `read` is inconclusive or you need visual proof (KDE; on other desktops use the `computer_use` screenshot).

## Driving the page (`drive_preview`)
- Inventory first: `drive_preview(action="elements")` returns clickable/typable elements with stable refs
  (`lnk-7`, `btn-sign-in`, role/label/value). Act by ref: `click`, `hover`, `type` (`text`, `submit`),
  `scroll` (`to`/`amount`), `press` (`key`), `back`, `forward`, `reload`.
- Trust the delta response (`added`/`changed`/`removed`/`rebound`) instead of re-inventorying after each action.
- Refs die on navigation/reload — run `elements` again before acting on the new page.
- Login walls: never invent credentials; call `browser_vault` (action=list first) on a login/2FA/checkout form,
  or stop and tell the user.

Other panes: `focus_pane(pane="chat"|"files"|"terminal"|"review"|"sessions")`.

## Pitfalls
- Do not answer a "visible browser in the app" request by changing browser config: `browser.headed` turns the
  headless `browser_exec` Chromium into a desktop window, which is not the preview pane. If it was set while
  chasing the wrong interpretation, revert with `hermes config unset browser.headed`.
- A stuck `browser_exec` session (IPC errors like "… timed out after 30s waiting for the daemon") is reset by
  killing the harness daemon and its Chromium: `pgrep -af 'browser_harness|chromium'` then `kill <pids>`.
  Never `pkill -f <chromium path>`: the pattern also matches the invoking shell's own command line, so the
  shell is killed before anything else runs — use explicit PIDs or a bracket pattern such as `[c]hrome`.
