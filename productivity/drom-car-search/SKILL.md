---
name: drom-car-search
description: "Use when hunting cars on Drom.ru; scrape, shortlist, send."
---

# Drom.ru car search → curated shortlist

Use when the user asks to find cars on drom.ru by criteria (model, engine, year, mileage, service history) and wants the listings delivered as a digest (usually to their Telegram home channel).

## Responsibility split (hard rule)
This skill owns **finding, filtering and analysing** cars. **Delivery** of the result is delegated to Hermes' own messaging: the Telegram gateway with its configured home channel, via the `hermes send` CLI. A skill must never read, print, store or pass credentials — no bot tokens, no API keys, no direct Bot API calls, no reading Hermes env/config files for secrets.

## Procedure

1. **Build the search URL.** Model path is `/<brand>/<model>/` in lowercase English (`/volkswagen/polo/`, `/skoda/rapid/`) — abbreviations like `/vw/polo/` return the 404 page. Filters go as query params: `?minyear=2017&minpower=125&maxpower=125`. Page header shows "N объявлений"; confirm the filter took effect by checking every card's hp/year.
2. **Pagination is path-based**: `/volkswagen/polo/page2/?minyear=...`. The `page=2` query param is ignored silently and returns page 1 — verify unique IDs against the stated total or you will collect 14 copies of the same 20 cards.
3. **Scrape with plain Python requests, not the browser.** auto.drom.ru serves full server HTML to curl/requests with a normal UA, no cookies needed. Decode bytes explicitly with `r.content.decode('windows-1251', 'ignore')` — the site is windows-1251 and default UTF-8 decoding gives mojibake. Avoid long `fetch` loops inside `browser_exec`'s `js()` (30 s eval timeout); run detail-page fetching in `execute_code` with `ThreadPoolExecutor(max_workers=8..10)` — ~550 pages take ~3.5 min.
4. **List cards**: `div[data-ftid="bulls-list_bull"]` (20 per page) → `bull_title` (text + href), `bull_subtitle`, `bull_description-item` spans (engine, hp, gearbox, drive, mileage), `bull_price`, `bull_location`, `bull_date`.
5. **Detail pages**: specs in `tr[data-ftid="specification-<key>"]` → `td[data-ftid="value"]` (keys: year, engine, power, transmission, drive, frametype, color, mileage, owners, wheel, generation, complectation); price `data-ftid="bulletin-price"`; description `data-ftid="info-full"`.
6. **Description extraction**: naive regex or tag-depth tracking over `info-full` leaks page CSS (`.pswp`, `.css-*` blocks) because void elements (`br`, `img`, `input`) never close, so depth never returns to zero. Either parse with `html.parser` skipping `<style>/<script>` and not counting void tags, or truncate the extracted text at the first `.css-` / `.pswp` / `Показать контакты`. Browser `innerText` contains the same junk.
7. **Drop dead listings**: raw HTML contains `Автомобиль снят с продажи`, `Автомобиль продан` or `Контактные данные закрыты`. Also keep an `ok` flag from fetch and skip entries without `specs` before reading them.
8. **Score and shortlist**: derive year/mileage/price/owners/gearbox from specs and card, detect private sellers via `Частное лицо|Собственник` in the seller text, then regex-flag the description for service evidence and red flags (see references file for the criteria pattern). Exclude tuned cars (Stage2/3) or call them out explicitly.
9. **Re-verify before sending**: re-fetch every shortlisted URL, confirm it is still active and take the fresh price — prices change between scrape and send.
10. **Compose the digest** as 2–4 plain-text blocks, each well under 4096 chars, saved to scratch files (`msg1.txt`, `msg2.txt`, …). Header states the counts (total active / how many under the mileage cap). Each item: number, year, trim, mileage, price, city (seller type), then a service-evidence line and a caveats line, with the bare listing URL on its own line at the end of the item. No HTML markup.
11. **Deliver through Hermes** (next section).

## Delivery — Hermes messaging only

Hand the composed blocks to the built-in sender; do not implement a transport in the skill:

```bash
hermes send --to telegram --file /path/to/msg1.txt      # one block per call
hermes send --to telegram 'short summary text'          # short inline text
cat msg2.txt | hermes send --to telegram                # stdin works too
hermes send --list telegram                              # shows the configured target
```

- `--to telegram` (no chat id) = the configured Telegram home channel of the Hermes gateway; the gateway credentials and chat id live in Hermes configuration and are handled inside `hermes send`. Never read, echo or hard-code them in this skill, its scripts, its references or its logs.
- Exit codes: `0` ok, `1` delivery error, `2` usage error. On 0 the CLI prints `Sent to telegram home channel (chat_id: …)` — that line is the delivery confirmation to report.
- Attachments: `hermes send --to telegram 'MEDIA:/abs/path/report.txt'` (add `[[as_document]]` before `MEDIA:` to keep an image uncompressed).
- If the user explicitly wants a message from a personal Telegram account, a specific contact or Saved Messages, switch to the `telegram-desktop-wayland` skill instead of the bot path.

## Pitfalls

- A card's `location`/`subtitle` from the list page is more reliable than re-scraping city from the detail page (`data-ftid="city"` regex grabs the wrong element); merge list-card fields into the detail record by listing id.
- Scraped detail links are canonical (`https://auto.drom.ru/<city-slug>/<brand>/<model>/<id>.html`); refetch by that URL, not by rebuilding it from city names.
- `owners` is often blank on dealer listings — treat `None` as unknown, not 1.
- Save raw + enriched JSON per batch to the workspace/scratch dir so a timeout does not lose collected listings; dedupe by listing id in Python.
- Job posts can be stale ("более месяца назад"); mention it rather than hiding it.
- Never silence a failed `hermes send` (exit 1) — report the error text instead of re-sending blindly.

## References

- `references/vw-polo-rapid-checklist.md` — inspection criteria for VW Polo / Skoda Rapid 1.4 TSI 125 hp (CZCA): year cutoffs, mileage rules, DSG/mechanics costs, belt/plugs, parts brands to trust or reject.
