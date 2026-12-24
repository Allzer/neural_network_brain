#!/usr/bin/env python3
"""hh.ru resume raise via the logged-in Hermes preview-pane cookies.

Reads the desktop preview browser cookies (Chromium SQLite, unencrypted),
fetches the applicant profile, raises every resume that can be touched,
verifies and prints a short Russian report. Designed for cron.
"""
import html
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

COOKIE_DB = "/home/denis/.config/Hermes/Partitions/hermes-preview/Cookies"
TMP_DB = "/home/denis/.hermes/cache/scratch/hh_cron_cookies.sqlite"
PROFILE_URL = "https://hh.ru/applicant/profile/me"
TOUCH_URL = "https://hh.ru/applicant/resumes/touch"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MSK = timezone(timedelta(hours=3))


def load_cookies():
    os.makedirs(os.path.dirname(TMP_DB), exist_ok=True)
    shutil.copyfile(COOKIE_DB, TMP_DB)
    con = sqlite3.connect(TMP_DB)
    try:
        rows = con.execute(
            "select name, value from cookies where host_key like '%hh.ru%'"
        ).fetchall()
    finally:
        con.close()
    return "; ".join(f"{k}={v}" for k, v in rows if v)


def fetch_profile(cookie):
    req = urllib.request.Request(PROFILE_URL, headers={
        "User-Agent": UA, "Cookie": cookie, "Accept": "text/html",
        "Accept-Language": "ru-RU,ru;q=0.9",
    })
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "ignore")


def parse_page(raw):
    u = html.unescape(raw)
    m = re.search(r'"xsrfToken":"([^"]+)"', u)
    xsrf = m.group(1) if m else ""
    authorized = ("Мои резюме" in u) and ("applicantResumes" in u)
    idx = u.find('"applicantResumes":')
    resumes = []
    if idx != -1:
        start = u.find("[", idx)
        try:
            arr, _ = json.JSONDecoder().raw_decode(u[start:])
            for item in arr:
                a = item.get("_attributes") or {}
                title = ""
                for t in item.get("title") or []:
                    if isinstance(t, dict) and t.get("string"):
                        title = t["string"]
                        break
                resumes.append({
                    "hash": a.get("hash"),
                    "title": title,
                    "can_touch": bool(a.get("canTouch")),
                    "next_touch_at": a.get("nextTouchAt"),
                })
        except Exception as exc:
            print(f"Ошибка разбора резюме: {exc}", file=sys.stderr)
    return xsrf, authorized, resumes


def touch(cookie, xsrf, resume_hash):
    data = urllib.parse.urlencode({
        "resume": resume_hash, "undirectable": "true",
        "fingerprintIteration2": "", "fingerprintSp": "",
    }).encode()
    req = urllib.request.Request(TOUCH_URL, data=data, headers={
        "User-Agent": UA, "Cookie": cookie,
        "Content-Type": "application/x-www-form-urlencoded",
        "X-Requested-With": "XMLHttpRequest", "X-Xsrftoken": xsrf,
        "Referer": PROFILE_URL, "Origin": "https://hh.ru",
        "Accept": "application/json, text/plain, */*",
    })
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, ""
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        try:
            body = json.loads(body).get("errorKey", body)
        except Exception:
            pass
        return e.code, str(body)[:200]


def fmt_ts(ms):
    if not ms:
        return "—"
    return datetime.fromtimestamp(ms / 1000, MSK).strftime("%H:%M")


def main():
    now = datetime.now(MSK)
    cookie = load_cookies()
    try:
        raw = fetch_profile(cookie)
    except Exception as exc:
        print(f"hh.ru: не удалось открыть профиль — {exc}")
        return 1
    xsrf, authorized, resumes = parse_page(raw)
    if not authorized or not resumes:
        print("hh.ru: профиль недоступен или пользователь не авторизован в браузере правой панели — подъём не выполнен.")
        return 1

    raised, cooled, failed = [], [], []
    now_ms = int(time.time() * 1000)
    for rv in resumes:
        title = rv["title"] or rv["hash"][:8]
        if not rv["hash"]:
            continue
        allowed = rv["can_touch"] or (rv["next_touch_at"] and rv["next_touch_at"] <= now_ms)
        if not allowed:
            cooled.append((title, rv["next_touch_at"]))
            continue
        code, err = touch(cookie, xsrf, rv["hash"])
        if code == 200:
            raised.append((title, rv["hash"]))
        else:
            failed.append((title, code, err))

    verified_next = {}
    try:
        _, _, after = parse_page(fetch_profile(cookie))
        for rv in after:
            verified_next[rv["hash"]] = (rv["can_touch"], rv["next_touch_at"])
    except Exception:
        pass

    lines = [f"hh.ru — подъём резюме, {now.strftime('%d.%m.%Y %H:%M')} МСК"]
    if raised:
        parts = []
        for title, h in raised:
            can, nt = verified_next.get(h, (None, None))
            ok = "подтверждено" if can is False else "отправлено"
            parts.append(f"«{title}» ({ok}, следующее поднятие в {fmt_ts(nt)})")
        lines.append("Подняты: " + "; ".join(parts) + ".")
    if cooled:
        parts = [f"«{t}» — доступно в {fmt_ts(ts)}" for t, ts in cooled]
        lines.append("На кулдауне (не поднимались): " + "; ".join(parts) + ".")
    if failed:
        parts = [f"«{t}» — HTTP {c} {e}" for t, c, e in failed]
        lines.append("Ошибки: " + "; ".join(parts) + ".")
    if not raised and not cooled and not failed:
        lines.append("Резюме не найдены.")
    next_times = [ts for _, ts in cooled] + [verified_next.get(h, (None, None))[1] for _, h in raised]
    next_times = [ts for ts in next_times if ts]
    if next_times:
        lines.append(f"Следующий доступный подъём: {fmt_ts(min(next_times))} МСК ({datetime.fromtimestamp(min(next_times)/1000, MSK).strftime('%d.%m')}).")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
