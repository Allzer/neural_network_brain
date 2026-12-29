#!/usr/bin/env python3
"""Ежедневный поиск вакансий hh.ru под резюме Python backend (удалённо, опыт 3–6 лет).

Печатает в stdout ТОЛЬКО готовые сообщения для Telegram о новых подходящих вакансиях.
Пустой stdout = новых подходящих вакансий нет (cron ничего не отправляет).
Диагностика пишется в stderr и в лог-файл. Cookie-сессия берётся из превью-браузера
Hermes (как в hh_resume_raise.py). Только стандартная библиотека Python.

Запуск: python3 hh_vacancy_daily.py
"""
import glob
import gzip
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

HERMES_HOME = os.environ.get("HERMES_HOME") or os.path.expanduser("~/.hermes/profiles/glupi")
STATE_FILE = os.environ.get("HH_VACANCY_STATE") or os.path.join(HERMES_HOME, "hh_vacancy_state.json")
LOG_FILE = os.path.join(HERMES_HOME, "logs", "hh_vacancy_daily.log")
TMP_DB = os.path.join(os.path.expanduser("~/.hermes/cache/scratch"), "hh_vacancy_daily_cookies.sqlite")
COOKIE_DB_GLOB = "~/.config/Hermes/Partitions/hermes-preview*/Cookies"

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
MSK = timezone(timedelta(hours=3))

QUERIES = [
    "Python backend developer",
    "FastAPI",
    "backend разработчик",
    "Python разработчик",
    "python backend",
    "Python-разработчик",
]
SEARCH_URL = ("https://hh.ru/search/vacancy?text={q}&schedule=remote&area=113"
              "&experience=between3And6&salary=200000&currency_code=RUR"
              "&order_by=publication_time")
PAGES = 2

# Работодатели, куда не откликаемся (бигтех / крупные банки и интеграторы).
BLACK_COMPANY = [
    "сбер", "sber", "тинькофф", "т-банк", "tbank", "альфа", "втб", "газпромбанк",
    "райффайзен", "совкомбанк", "росбанк", "псб", "мтс", "билайн", "мегафон", "ozon",
    "озон", "wildberries", "яндекс", "yandex", "vk", "авито", "avito", "тензор", "1с",
    "касперск", "kaspersky", "positive", "росатом", "ростех", "роснано", "ржд", "сибур",
    "бюро 1440", "т1", "ай-теко", "крок", "ланит", "согаз", "россельхоз", "открытие",
    "росгосстрах", "ростелеком", "иннотех", "т-тех", "тконто", "domclick", "домклик",
    "банк", "билла", "точка банк", "рсхб", "уралсиб", "почта банк", "хоум кредит",
    "uzum", "бкс",
]

# По названию отбрасываем то, что заведомо не подходит (не backend / другой стек / не тот грейд).
BAD_TITLE_RE = re.compile(
    r"full\s?-?\s?stack|senior|сеньор|\blead\b|лид|teamlead|team lead|tech lead|техлид|"
    r"архитектор|architect|\bphp\b|symfony|\bdjango\b|\bdrf\b|nestjs|nest\.js|"
    r"react\b|\bvue\b|typescript|frontend|front-end|фронт|"
    r"c#|\.net\b|\bjava\b|\b1с\b|\bqa\b|тестирован|test|devops|\bdwh\b|\betl\b|sas\b|"
    r"data\s?engineer|data\s?scien|дата\s?сайентист|data\s?quality|качеств[ао]\s+данн|"
    r"\bml\b|mlops|\bnlp\b|analytics\s+engineer|аналитик|"
    r"\bgo\b|golang|ведущий|главный|стажёр|стажер|junior|джун|"
    r"инженер-конфигуратор|\bbss\b|поддержк|преподаватель|ментор|wordpress|bitrix|битрикс|"
    r"sql-разработчик|flutter|android|ios\b|[cс]\+\+|kofax|\brpa\b|"
    r"эвристическ|алгоритм|\bсотрудник\b|научн|разработчик\s+на\s+c\b|security|devsecops|"
    r"руководитель|\bsre\b|jira|atlassian|confluence|дисциплин|методист|автор\s|"
    r"продакт|менеджер|маркет|писател|рекрут|дизайнер|ux\b|ui\b|ии-систем",
    re.IGNORECASE,
)


def log(msg):
    line = f"[{datetime.now(MSK).strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, file=sys.stderr)
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def find_cookie_db():
    for p in sorted(glob.glob(os.path.expanduser(COOKIE_DB_GLOB)),
                    key=os.path.getmtime, reverse=True):
        try:
            con = sqlite3.connect("file:%s?mode=ro&immutable=1" % p, uri=True)
            row = con.execute(
                "select value from cookies where name='hhtoken' and value != '' limit 1").fetchone()
            con.close()
            if row:
                return p
        except sqlite3.Error:
            continue
    return None


def load_cookies(db):
    os.makedirs(os.path.dirname(TMP_DB), exist_ok=True)
    shutil.copyfile(db, TMP_DB)
    try:
        con = sqlite3.connect(TMP_DB)
        rows = con.execute(
            "select name, value from cookies where host_key like '%hh.ru%' and value != ''").fetchall()
        con.close()
    finally:
        try:
            os.remove(TMP_DB)
        except OSError:
            pass
    parts = {}
    for name, value in rows:
        parts.setdefault(name, value)
    return "; ".join(f"{k}={v}" for k, v in parts.items())


def fetch(url, cookie, tries=2):
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip",
        "Cookie": cookie,
    }
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers)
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
        except Exception as e:  # таймаут, DNS, обрыв
            last = e
            time.sleep(1.5)
    raise last


def st(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s)).replace("\xa0", " ").strip()


def parse_serp(page):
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
        comp = re.search(r'data-qa="vacancy-serp__vacancy-employer-text"[^>]*>(.*?)</span>', ch, re.S)
        exp = re.search(r'data-qa="vacancy-serp__vacancy-work-experience-[^"]+"[^>]*>(.*?)</div>', ch, re.S)
        out.append({
            "link": link,
            "id": link.rstrip("/").split("/")[-1],
            "title": st(m.group(2)),
            "company": st(comp.group(1)) if comp else "",
            "salary": sal,
            "experience": st(exp.group(1)) if exp else "",
        })
    return out


def page_text(page, start_marker, limit=20000):
    i = page.find(start_marker)
    if i < 0:
        return ""
    seg = page[i:i + limit]
    seg = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", seg, flags=re.S)
    seg = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", seg)
    seg = html.unescape(re.sub(r"<[^>]+>", " ", seg)).replace("\xa0", " ")
    seg = re.sub(r"[ \t]+", " ", seg)
    return re.sub(r"\n\s*\n+", "\n", seg).strip()


def visible_text(page):
    seg = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S)
    seg = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", seg)
    seg = html.unescape(re.sub(r"<[^>]+>", " ", seg)).replace("\xa0", " ")
    seg = re.sub(r"[ \t]+", " ", seg)
    return re.sub(r"\n\s*\n+", "\n", seg)


def card_info(page, serp_title):
    vis = visible_text(page)
    def line(label):
        m = re.search(r"^\s*" + label + r"\s*:\s*(.+)$", vis, re.M)
        return m.group(1).strip() if m else ""
    m = re.search(r'data-qa="vacancy-title"[^>]*>(.*?)</h1>', page, re.S)
    title = st(m.group(1)) if m else serp_title
    m = re.search(r'data-qa="vacancy-company-name"[^>]*>(.*?)</span>', page, re.S)
    company = st(m.group(1)) if m else ""
    m = re.search(r'data-qa="vacancy-salary"[^>]*>(.*?)</span>', page, re.S)
    salary = st(m.group(1)) if m else ""
    exp_card = line("Опыт работы")
    if not exp_card:
        m = re.search(r'data-qa="vacancy-experience"[^>]*>(.*?)</span>', page, re.S)
        exp_card = st(m.group(1)) if m else ""
    m = re.search(r"Дата публикации:\s*(\d{2}\.\d{2}\.\d{4})", page)
    published = m.group(1) if m else ""
    return {
        "title": title,
        "company": company,
        "salary": re.sub(r"\s+", " ", salary).strip(),
        "exp_card": exp_card,
        "fmt": line("Формат работы"),
        "oform": line("Оформление"),
        "published": published,
        "desc": page_text(page, 'data-qa="vacancy-description"', 20000)[:9000],
    }


def salary_ok(salary):
    nums = [int(re.sub(r"\D", "", n)) for n in re.findall(r"\d[\d\s\u202f]{2,}\d", salary)]
    nums = [n for n in nums if n >= 1000]
    if not nums:
        return True  # "ЗП не указана" — пропускаем с пометкой
    return max(nums) >= 200000


def evaluate(info, serp_title):
    """Возвращает (ok, причина)."""
    title = info["title"] or serp_title
    if BAD_TITLE_RE.search(title):
        return False, "bad_title"
    comp_low = info["company"].lower()
    if any(b in comp_low for b in BLACK_COMPANY):
        return False, "black_company"
    fmt_norm = re.sub(r"\s+", " ", info["fmt"]).strip().lower()
    if fmt_norm != "удалённо":
        return False, f"format={fmt_norm!r}"
    exp_norm = info["exp_card"].replace("–", "-").replace("—", "-")
    if "3-6" not in exp_norm:
        return False, f"exp={info['exp_card']!r}"
    if not salary_ok(info["salary"]):
        return False, "salary_below_200k"
    desc = info["desc"]
    low = desc.lower()
    if "python" not in (title + " " + desc).lower():
        return False, "not_python"
    if re.search(r"от\s+(?:4|5|6|7|8|9|10)\s*(?:-?х\s*)?лет", low) or \
            re.search(r"(?:не менее|минимум)\s+(?:4|5|6|7|8|9|10)\s*лет", low):
        return False, "requires_4plus_years"
    if re.search(r"full\s?-?\s?stack|фулстек|фуллстек", low):
        return False, "fullstack"
    if re.search(r"\b(django|drf)\b", low):
        return False, "requires_django"
    return True, "ok"


def format_message(info, vid):
    title = info["title"]
    company = info["company"]
    salary = re.sub(r"\s+", " ", info["salary"]).strip()
    dates = []
    if info["published"]:
        dates.append("опубл. " + info["published"])
    head = f"Новая вакансия hh.ru: {title}"
    if company:
        head += f" — {company}"
    parts = ["удалённо", "опыт 3–6 лет"]
    parts.append("ЗП: " + (salary if salary else "не указана"))
    if info["published"]:
        parts.append("опубл. " + info["published"])
    if info["oform"]:
        parts.append("оформление: " + info["oform"])
    return head + "\n" + " · ".join(parts) + f"\nhttps://hh.ru/vacancy/{vid}"


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"seen": {}}


def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE) or ".", exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def prune_state(state, days=45):
    cut = datetime.now(MSK) - timedelta(days=days)
    seen = {}
    for vid, rec in state.get("seen", {}).items():
        try:
            ts = datetime.fromisoformat(rec.get("ts", ""))
        except Exception:
            continue
        if ts >= cut:
            seen[vid] = rec
    state["seen"] = seen


def main(dry_run=False):
    db = find_cookie_db()
    if not db:
        log("не найдена cookie-база превью-браузера (hhtoken)")
        return 1
    try:
        cookie = load_cookies(db)
    except Exception as e:
        log(f"не удалось прочитать cookies: {e}")
        return 1

    state = load_state()
    seen = state.setdefault("seen", {})
    now_iso = datetime.now(MSK).isoformat(timespec="seconds")

    # 1. поисковая выдача
    candidates = {}
    failed_queries = 0
    for q in QUERIES:
        url = SEARCH_URL.format(q=urllib.request.quote(q))
        for p in range(PAGES):
            u = url + (f"&page={p}" if p else "")
            try:
                code, page = fetch(u, cookie)
            except Exception as e:
                log(f"поиск q={q!r} p={p}: ошибка {e}")
                failed_queries += 1
                continue
            if code != 200:
                log(f"поиск q={q!r} p={p}: HTTP {code}")
                failed_queries += 1
                continue
            cards = parse_serp(page)
            new_n = 0
            for c in cards:
                if c["id"] not in candidates:
                    candidates[c["id"]] = c
                    new_n += 1
            log(f"поиск q={q!r} p={p}: HTTP 200, карточек {len(cards)}, новых {new_n}")
            time.sleep(1.2)
    log(f"всего уникальных карточек: {len(candidates)}; ошибок запросов: {failed_queries}")
    if not candidates:
        log("выдача пуста — все запросы не удались")
        return 1

    # 2. уже отправленные отклики
    applied = set()
    try:
        code, neg = fetch("https://hh.ru/applicant/negotiations", cookie)
        if code == 200:
            applied = set(re.findall(r"/vacancy/(\d+)", neg))
        else:
            log(f"negotiations: HTTP {code}")
    except Exception as e:
        log(f"negotiations: ошибка {e}")
    log(f"отклики (negotiations): {len(applied)} id")

    # 3. разбор новых карточек
    fits = []
    to_fetch = []
    for vid, c in candidates.items():
        if vid in seen:
            continue
        if vid in applied:
            seen[vid] = {"status": "applied", "title": c["title"], "ts": now_iso}
            continue
        if BAD_TITLE_RE.search(c["title"]) or any(b in c["company"].lower() for b in BLACK_COMPANY):
            seen[vid] = {"status": "prefiltered", "title": c["title"], "ts": now_iso}
            continue
        to_fetch.append(c)
    log(f"новых к проверке карточкой: {len(to_fetch)}")

    for i, c in enumerate(to_fetch):
        vid = c["id"]
        try:
            code, page = fetch(f"https://hh.ru/vacancy/{vid}", cookie)
        except Exception as e:
            log(f"карточка {vid}: ошибка {e} (повторим в следующий прогон)")
            continue
        if code != 200:
            log(f"карточка {vid}: HTTP {code}")
            continue
        info = card_info(page, c["title"])
        try:
            ok, why = evaluate(info, c["title"])
        except Exception as e:
            log(f"карточка {vid}: ошибка оценки {e}")
            continue
        if ok:
            fits.append((vid, info))
            seen[vid] = {"status": "matched", "title": info["title"], "ts": now_iso}
            log(f"ПОДХОДИТ {vid}: {info['title']} — {info['company']} | {info['salary']} | {info['published']}")
        else:
            seen[vid] = {"status": "skipped:" + why, "title": info["title"], "ts": now_iso}
            log(f"пропуск {vid}: {why} | {info['title']} — {info['company']}")
        if i + 1 < len(to_fetch):
            time.sleep(1.2)

    prune_state(state)
    state["updated"] = now_iso
    if not dry_run:
        save_state(state)

    out = "\n\n".join(format_message(info, vid) for vid, info in fits)
    if out:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main(dry_run="--dry-run" in sys.argv))
