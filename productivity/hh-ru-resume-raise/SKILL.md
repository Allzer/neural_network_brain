---
name: hh-ru-resume-raise
description: "Use when asked to raise hh.ru resumes in search."
version: 1.0.0
platforms: [linux]
metadata:
  hermes:
    tags: [hh, hh-ru, resume, job-search, preview-pane]
    category: productivity
---

# hh.ru — подъём резюме в поиске

Recurring task: открыть профиль соискателя на hh.ru и нажать «Поднять в поиске» у каждого резюме.

## Procedure
1. Browser: Hermes right-panel browser by default (user preference unless another browser is named
explicitly). Open the profile URL directly:
   `desktop_preview action="open", url="https://hh.ru/applicant/profile/me", label="hh.ru — профиль"`.
   Do NOT use `browser_exec` for this task.
2. Check authorization with `desktop_preview action="read"` (start=0, count≈2000):
   - Authorized: title «Профиль», page shows the user's name, «Мои резюме», resume cards.
   - Not authorized: login form / «Войти» / phone prompt — stop and tell the user; never guess
     credentials (vault only via browser_vault on a login form).
3. Inventory the resume cards: `drive_preview action="elements"`; each resume has a link labeled
   «Поднять в поиске» (one ref per resume, e.g. `lnk-7`, `lnk-8`).
4. Click each raise link by ref: `drive_preview action="click", ref=…`. No confirmation modal
   appears; after the click the link disappears and the card text becomes «Поднять в HH:MM».
   **Click ONLY links labeled «Поднять в поиске».** Never click other card controls («Открыть»,
   «Дополнить», «Настройки поиска», resume titles, «Автоподнятие» etc.) — they navigate to edit/
   visibility/settings pages and are out of scope for a raise run.
5. Verify by reading the resume section again (and after a reload): every raised resume shows
   «Поднять в HH:MM» and no «Поднять в поиске» link remains for it. Cards already on cooldown show
   their next slot from the start; list them as cooldown, not as raised.
   Note: after a reload the resume card order can change (raised ones move to the top) — match cards
   by resume title, not by position.
6. Report in Russian: which resumes were raised, what time the run happened, and when to repeat.

## Searching for vacancies
- Search URL (remote, Moscow, 1–3 yrs): `https://hh.ru/search/vacancy?text=Python+backend+%D1%80%D0%B0%D0%B7%D1%80%D0%B0%D0%B1%D0%BE%D1%82%D1%87%D0%B8%D0%BA&schedule=remote&area=1&experience=between1And3&order_by=relevance`
  via `desktop_preview action="open"`.
- Clicking a vacancy title with `drive_preview action="click"` does NOT navigate the pane (the link opens
  elsewhere / as new tab), and refs die afterwards. Read the card list with `desktop_preview action="read"`
  (or curl the search HTML with a desktop UA and grep `data-qa="serp-item__title"` for `/vacancy/<id>`)
  and open the vacancy directly: `desktop_preview action="open", url="https://hh.ru/vacancy/<id>"`.
- Card order on the page differs from HTML order; match by title+company, not by index.
- Check each candidate's card top (`desktop_preview action="read"`, first ~1500 chars) for format
  (удалённо vs гибрид), employment type and experience; the search filter can show hybrid vacancies as «Можно удалённо».
- Apply only when the user explicitly asks; otherwise just report the chosen vacancy (title, company,
  salary, format, stack match, link) and ask whether to apply.

## Rules and pitfalls
- **Only click «Поднять в поиске»** (raise link). This is the single action of this task: no
  «Открыть», no «Дополнить», no visibility/search-settings edits, no «Откликнуться».
- Resume card showing «Многие не видят ваше резюме» + «Открыть» (no «Поднять в поиске» link):
  the resume's visibility is restricted, so it cannot be raised. Skip it (do NOT click «Открыть» —
  it leads to the «Видимость резюме» page), do not change visibility without explicit permission,
  and report it to the user as "не поднимается: ограниченная видимость".
- Cooldown: free raise is once every 4 hours per resume; the card shows the next available slot
  as «Поднять в HH:MM» (same for all resumes raised together). Next run = that time, e.g. run at
  11:15 → repeat at 15:15 the same day. HH renders the time in the browser/app local timezone —
  not necessarily Moscow; compare with the local clock (a fresh raise shows now+4h).
- If «Поднять в HH:MM» is already shown before any click, the resume is on cooldown — do not claim
  a raise happened; report the time it becomes available.
- Captcha: if a captcha appears instead of the page, do not solve/guess it — stop and tell the user
  in chat that a captcha blocks the run.
- Inventory via `drive_preview action="elements"` can omit some cards (e.g. a card without links,
  or later cards when the list is long) — trust `desktop_preview action="read"` for the full list of
  resumes and their states, and map each «Поднять в поиске» ref to its resume by the preceding card
  title in the read text.
- After `drive_preview action="reload"`, `desktop_preview action="read"` may answer «The page has not
  finished loading…» for a few seconds; call `drive_preview action="elements"` to confirm the new DOM,
  then read again. Refs are stale after reload — re-inventory before clicking.
- Both resumes (or all cards) can be clicked in sequence in one pass; the page state updates
  server-side without reload, so read/elements delta is enough to confirm each click.

## End-to-end: find → verify → send link to Telegram
1. Open the search URL above in `desktop_preview` (label «hh.ru — поиск»). The first `read` may answer
   «has not finished loading»; opening the same URL again (or another `read` a moment later) makes the
   pane load. `curl` with a desktop UA may return an older/cached 9-card page — trust the pane (21 cards),
   not curl, for what the user sees.
2. Criteria from the user's resume (hh_clicker PDF): Python Backend Middle, ~3y10m, remote,
   Python/FastAPI/Flask/PostgreSQL/Redis/Kafka/gRPC/Docker/Linux + Go, interest in AI/RAG.
   Prefer cards with «Подходит по навыкам на N%», salary stated, fresh publication date.
3. Verify a candidate by opening `https://hh.ru/vacancy/<id>` directly in the pane and reading
   the whole text: salary, experience, employment/format ("Формат работы: удалённо" vs гибрид),
   **оформление** (трудовой договор vs ГПХ/самозанятый/ИП — a real downside worth reporting),
   stack requirements, publication date, active «Откликнуться» button.
4. Send the link with `telegram-desktop-wayland`'s `tg_fast.py 'text with https://hh.ru/vacancy/<id>'`:
   it switches to «Denis Shapkarin» and opens chat «Денис» by itself. After a suspicious exit code
   (e.g. 6 with a window-switcher on the screenshot) take a fresh spectacle shot and confirm the
   bubble + preview card + ✓✓ and empty input before considering a resend.
5. Report: title, company, salary, format/оформление, stack match, link, what was sent to Telegram
   and when; ask before applying (never click «Откликнуться» unasked).
