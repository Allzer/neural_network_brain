#!/usr/bin/env python3
"""hh.ru vacancy search / vacancy fetch using Hermes preview-pane cookies (stdlib only).

Usage:
  python3 hh_vacancy_search.py search "<serp url>" [pages]
  python3 hh_vacancy_search.py vac <vacancy_id> [<vacancy_id> ...]

Search prints a table and writes serp.json next to the cwd.
Cookie DB is auto-detected (hermes-preview*/Cookies with a non-empty hhtoken),
or pass --cookie-db PATH as the first argument.
"""
import gzip
import glob
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


def find_cookie_db():
    cands = glob.glob(os.path.expanduser("~/.config/Hermes/Partitions/hermes-preview*/Cookies"))
    cands.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for p in cands:
        try:
            c = sqlite3.connect("file:%s?mode=ro&immutable=1" % p, uri=True)
            row = c.execute(
                "select value from cookies where name='hhtoken' and value != '' limit 1").fetchone()
            c.close()
            if row:
                return p
        except sqlite3.Error:
            continue
    return None


def load_cookies(db):
    tmp = os.path.join(os.path.expanduser("~"), ".cache", "hh_cookies_tmp.sqlite")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    shutil.copyfile(db, tmp)
    c = sqlite3.connect(tmp)
    parts = {}
    for name, value in c.execute(
            "select name, value from cookies where host_key like '%hh.ru%' and value != ''"):
        parts.setdefault(name, value)
    c.close()
    os.remove(tmp)
    return "; ".join(f"{k}={v}" for k, v in parts.items())


def fetch(url, cookie_db=None):
    h = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip",
        "Cookie": load_cookies(cookie_db or find_cookie_db()),
    }
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        if e.headers.get("Content-Encoding") == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        return e.code, raw.decode("utf-8", "replace")


def st(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ").strip()


def parse_serp(page):
    """2026 layout: 20 cards per page, split on data-qa="vacancy-serp__vacancy"."""
    out = []
    for ch in re.split(r'data-qa="vacancy-serp__vacancy"', page)[1:]:
        ch = ch[:14000]
        m = re.search(
            r'data-qa="serp-item__title"[^>]*href="([^"]+)"[^>]*>.*?'
            r'data-qa="serp-item__title-text"[^>]*>(.*?)</span>', ch, re.S)
        if not m:
            continue
        link = m.group(1).split("?")[0]
        if link.startswith("/"):
            link = "https://hh.ru" + link
        salm = re.search(r'((?:<data value="\d+">[^<]+</data>[\s\-–—]*)+)<data value="RUB">', ch)
        sal = st(salm.group(1)) + " ₽" if salm else ""
        gross = re.search(r"(до вычета налогов|на руки)", ch)
        comp = re.search(r'data-qa="vacancy-serp__vacancy-employer-text"[^>]*>(.*?)</span>', ch, re.S)
        exp = re.search(r'data-qa="vacancy-serp__vacancy-work-experience-[^"]+"[^>]*>(.*?)</div>', ch, re.S)
        req = re.search(r'data-qa="vacancy-serp__vacancy_snippet_requirement"[^>]*>(.*?)</div>', ch, re.S)
        resp = re.search(r'data-qa="vacancy-serp__vacancy_snippet_responsibility"[^>]*>(.*?)</div>', ch, re.S)
        out.append({
            "link": link,
            "id": link.rstrip("/").split("/")[-1],
            "title": st(m.group(2)),
            "company": st(comp.group(1)) if comp else "",
            "salary": (sal + " " + (gross.group(1) if gross else "")).strip(),
            "experience": st(exp.group(1)) if exp else "",
            "schedule": ",".join(set(re.findall(r'data-qa="vacancy-label-work-schedule-([a-z]+)"', ch))),
            "resp": st(resp.group(1))[:260] if resp else "",
            "req": st(req.group(1))[:260] if req else "",
        })
    return out


def page_text(page, start_marker, limit=6000):
    i = page.find(start_marker)
    if i < 0:
        return ""
    seg = page[i:i + limit]
    seg = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", seg, flags=re.S)
    seg = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", seg)
    seg = html.unescape(re.sub(r"<[^>]+>", " ", seg)).replace("\xa0", " ")
    seg = re.sub(r"[ \t]+", " ", seg)
    return re.sub(r"\n\s*\n+", "\n", seg).strip()


def vac_info(page):
    def dl(label):
        m = re.search(label + r"[^<]{0,140}", page)
        return re.sub(r"\s+", " ", st(page[m.start():m.start() + 220])) if m else ""

    d = {}
    m = re.search(r'data-qa="vacancy-title"[^>]*>(.*?)</h1>', page, re.S)
    d["title"] = st(m.group(1)) if m else ""
    for key, qa in (("company", "vacancy-company-name"), ("salary", "vacancy-salary"),
                    ("experience", "vacancy-experience")):
        m = re.search(r'data-qa="%s"[^>]*>(.*?)</(?:span|div|h1)>' % qa, page, re.S)
        d[key] = st(m.group(1)) if m else ""
    d["work_format"] = dl("Формат работы")
    d["oformlenie"] = dl("Оформление")
    d["published"] = dl("Дата публикации")
    d["active_response"] = "Откликнуться" in page
    m = re.search(r"Английский\s*[—\-]\s*([A-C][12])", page)
    d["english"] = m.group(1) if m else ""
    d["description"] = page_text(page, 'data-qa="vacancy-description"', 20000)[:6000]
    return d


def cmd_search(base, pages, db):
    allc = []
    for p in range(pages):
        sep = "&" if "?" in base else "?"
        url = base if p == 0 else f"{base}{sep}page={p}"
        code, page = fetch(url, db)
        cards = parse_serp(page)
        print(f"page {p}: HTTP {code}, {len(cards)} cards", file=sys.stderr)
        allc.extend(cards)
        if not cards:
            break
        time.sleep(1.5)
    json.dump(allc, open("serp.json", "w"), ensure_ascii=False, indent=1)
    for c in allc:
        print(f"{c['id']} | {c['salary'][:30]:30s} | {c['title'][:48]:48s} | "
              f"{c['company'][:26]:26s} | {c['experience']} | {c['schedule']}")


def cmd_vac(ids, db):
    for vid in ids:
        code, page = fetch(f"https://hh.ru/vacancy/{vid}", db)
        info = vac_info(page)
        print("=" * 70)
        print(vid, "HTTP", code, f"https://hh.ru/vacancy/{vid}")
        for k in ("title", "company", "salary", "experience", "work_format",
                  "oformlenie", "published", "english", "active_response"):
            print(f"{k}: {info.get(k)}")
        print("desc:", info["description"][:1500])


if __name__ == "__main__":
    args = sys.argv[1:]
    db = None
    if args[:1] == ["--cookie-db"]:
        db = args[1]
        args = args[2:]
    if not args:
        print(__doc__)
        sys.exit(2)
    if args[0] == "search":
        cmd_search(args[1], int(args[2]) if len(args) > 2 else 1, db)
    elif args[0] == "vac":
        cmd_vac(args[1:], db)
    else:
        print(__doc__)
        sys.exit(2)
