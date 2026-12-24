#!/usr/bin/env python3
"""hh.ru — отправить отклик с сопроводительным письмом по cookie-сессии превью-браузера.

Только stdlib (urllib/sqlite3/re/html). Процедура и подводные камни — в SKILL.md
(hh-ru-resume-raise, раздел «Отправка отклика по HTTP»).

Пример:
  python3 hh_apply.py 140072867 --letter-file ~/letter.txt
  python3 hh_apply.py 140072867 --letter "Здравствуйте! ..." --resume-hash <hash>

Коды возврата: 0 — отклик отправлен и подтверждён; 1 — не авторизован/нет доступа;
2 — уже откликались; 3 — ошибка запроса (капча, неполное резюме, иной error).
"""
import argparse, glob, gzip, html, json, os, re, shutil, sqlite3, sys
import urllib.error, urllib.parse, urllib.request

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
SCRATCH = os.path.expanduser("~/.hermes/profiles/glupi/cache/scratch")


def find_cookie_db(explicit=None):
    if explicit:
        return explicit
    cands = sorted(glob.glob(os.path.expanduser("~/.config/Hermes/Partitions/hermes-preview*/Cookies")))
    for path in cands:
        tmp = os.path.join(SCRATCH, "_hh_cookies_probe.sqlite")
        try:
            shutil.copyfile(path, tmp)
            con = sqlite3.connect(tmp)
            names = [r[0] for r in con.execute("select name from cookies where host_key like '%hh.ru%'")]
            con.close()
            if "hhtoken" in names:
                return path
        except Exception:
            pass
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return cands[0] if cands else None


def load_cookies(db_path):
    os.makedirs(SCRATCH, exist_ok=True)
    tmp = os.path.join(SCRATCH, "_hh_cookies.sqlite")
    shutil.copyfile(db_path, tmp)
    con = sqlite3.connect(tmp)
    parts = {}
    for name, value in con.execute(
            "select name, value from cookies where host_key like '%hh.ru%' and value != ''"):
        parts.setdefault(name, value)
    con.close()
    os.remove(tmp)
    return "; ".join(f"{k}={v}" for k, v in parts.items())


def fetch(url, cookie, headers=None):
    h = {"User-Agent": UA, "Cookie": cookie,
         "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
         "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8", "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            if e.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
        except Exception:
            pass
        return e.code, raw.decode("utf-8", "replace")


def response_state(page, vid):
    """applicantVacancyResponseStatuses[vid] из SSR-состояния страницы вакансии."""
    p = html.unescape(page)
    key = '"applicantVacancyResponseStatuses":'
    i = p.find(key)
    if i < 0:
        return None
    obj, _ = json.JSONDecoder().raw_decode(p[i + len(key):])
    return obj.get(str(vid))


def pick_resume(cookie):
    """Последнее approved-резюме (свежий вариант под backend)."""
    code, page = fetch("https://hh.ru/applicant/resumes", cookie)
    p = html.unescape(page)
    key = '"applicantResumes":'
    i = p.find(key)
    if code != 200 or i < 0:
        return None
    obj, _ = json.JSONDecoder().raw_decode(p[i + len(key):])
    best = None
    for r in obj:
        a = r.get("_attributes", {})
        title = r.get("title")
        title = title[0].get("string") if isinstance(title, list) and title else str(title)
        item = {"hash": a.get("hash"), "id": a.get("id"), "title": title,
                "status": a.get("status"), "updated": a.get("updated", 0)}
        if item["status"] == "approved" and (best is None or item["updated"] > best["updated"]):
            best = item
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("vacancy_id")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--letter")
    g.add_argument("--letter-file")
    ap.add_argument("--resume-hash", help="если не задано — берётся approved-резюме")
    ap.add_argument("--cookie-db")
    args = ap.parse_args()
    vid = str(args.vacancy_id)

    letter = args.letter
    if args.letter_file:
        with open(os.path.expanduser(args.letter_file), encoding="utf-8") as f:
            letter = f.read().strip()

    db = find_cookie_db(args.cookie_db)
    if not db:
        print("Не найдена cookie-база превью-браузера (нужен вход на hh.ru в правой панели).")
        return 1
    cookie = load_cookies(db)

    code, page = fetch(f"https://hh.ru/vacancy/{vid}", cookie)
    if code != 200 or "applicantResumes" not in page and "applicantVacancyResponseStatuses" not in page:
        print(f"Страница вакансии недоступна (HTTP {code}) или нет авторизации.")
        return 1
    st = response_state(page, vid)
    if st is None:
        print("Не удалось разобрать состояние отклика (возможно, не авторизован или вакансия в архиве).")
        return 1
    topics = (st.get("negotiations") or {}).get("topicList") or []
    if topics:
        t = topics[0]
        print(f"Уже откликались на {vid}: тема {t.get('id')} от {t.get('creationTime')}. Повтор не отправляю.")
        return 2
    if st.get("responseImpossible"):
        print("hh сообщает responseImpossible — отклик с этой сессии невозможен (видимость резюме/архив).")
        return 1

    m = re.search(r'"xsrfToken":"([^"]+)"', html.unescape(page))
    if not m:
        print("Не найден xsrfToken на странице вакансии.")
        return 1
    xsrf = m.group(1)

    resume = None
    if args.resume_hash:
        resume = {"hash": args.resume_hash, "id": None, "title": "(задан вручную)"}
    else:
        resume = pick_resume(cookie)
        if not resume:
            print("Не удалось выбрать резюме (нет approved-резюме в /applicant/resumes).")
            return 1

    data = {
        "vacancy_id": vid,
        "resume_hash": resume["hash"],
        "ignore_postponed": "true",
        "incomplete": "false",
        "mark_applicant_visible_in_vacancy_country": "true",
        "country_ids": "[]",
        "letter": letter,
        "lux": "true",
        "withoutTest": "no",
        "hhtmFromLabel": "",
        "hhtmSourceLabel": "",
    }
    req = urllib.request.Request(
        "https://hh.ru/applicant/vacancy_response/popup",
        data=urllib.parse.urlencode(data).encode(),
        headers={
            "User-Agent": UA, "Cookie": cookie,
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "X-Xsrftoken": xsrf, "X-Requested-With": "XMLHttpRequest",
            "Referer": f"https://hh.ru/vacancy/{vid}", "Origin": "https://hh.ru",
            "Accept-Language": "ru-RU,ru;q=0.9",
        }, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code, body = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode("utf-8", "replace")
    try:
        js = json.loads(body)
    except Exception:
        print(f"HTTP {code}: не JSON в ответе; вероятно капча/защита. Начало: {body[:300]}")
        return 3
    if code != 200 or str(js.get("success")).lower() != "true":
        print(f"Отклик не отправлен (HTTP {code}): {json.dumps(js, ensure_ascii=False)[:400]}")
        return 3

    # Проверка: перечитать страницу вакансии и убедиться, что тема появилась.
    code2, page2 = fetch(f"https://hh.ru/vacancy/{vid}", cookie)
    st2 = response_state(page2, vid) or {}
    topics2 = (st2.get("negotiations") or {}).get("topicList") or []
    used = st2.get("usedResumeIds") or []
    ok = bool(topics2) and topics2[0].get("hasResponseLetter") is True
    print(f"hh.ru — отклик на {vid}: {'подтверждено' if ok else 'НЕ подтверждено'} "
          f"(topic_id={js.get('topic_id')}, резюме «{resume['title']}»{', id ' + str(used[0]) if used else ''}).")
    if not ok:
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
