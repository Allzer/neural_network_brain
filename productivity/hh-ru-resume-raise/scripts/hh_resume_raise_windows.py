#!/usr/bin/env python3
"""hh.ru resume raise via the logged-in Hermes preview-pane cookies (Windows, profile glupi).

Reads the desktop preview browser cookies (Chromium SQLite, unencrypted),
fetches the applicant profile, raises every resume that can be touched,
verifies and prints a short Russian report. Designed for cron.
"""
import html
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

PROFILE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COOKIE_DB = os.path.join(
    os.environ.get("APPDATA", ""),
    "Hermes", "Partitions", "hermes-preview-glupi", "Network", "Cookies",
)
TMP_DB = os.path.join(PROFILE_DIR, "cache", "scratch", "hh_cron_cookies.sqlite")
PROFILE_URL = "https://hh.ru/applicant/profile/me"
TOUCH_URL = "https://hh.ru/applicant/resumes/touch"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MSK = timezone(timedelta(hours=3))
_ORIG_GETADDRINFO = socket.getaddrinfo


def doh_resolve(host):
    """Fallback resolver over HTTPS (8.8.8.8) when the system resolver fails."""
    url = "https://8.8.8.8/resolve?name=%s&type=A" % urllib.parse.quote(host)
    req = urllib.request.Request(url, headers={
        "Accept": "application/dns-json", "User-Agent": UA,
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    for ans in data.get("Answer", []):
        if ans.get("type") == 1 and ans.get("data"):
            return ans["data"]
    return None


def _getaddrinfo(host, port, *args, **kwargs):
    try:
        return _ORIG_GETADDRINFO(host, port, *args, **kwargs)
    except socket.gaierror:
        if not host or host in ("localhost", "::1", "127.0.0.1"):
            raise
        try:
            ip = doh_resolve(host)
        except Exception:
            ip = None
        if not ip:
            raise
        return _ORIG_GETADDRINFO(ip, port, *args, **kwargs)


socket.getaddrinfo = _getaddrinfo


def load_cookies():
    rows = None
    try:
        os.makedirs(os.path.dirname(TMP_DB), exist_ok=True)
        shutil.copyfile(COOKIE_DB, TMP_DB)
        con = sqlite3.connect(TMP_DB)
        try:
            rows = con.execute(
                "select host_key, name, value from cookies "
                "where host_key in ('hh.ru', '.hh.ru') and length(value) > 0"
            ).fetchall()
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        # Chromium may hold a lock on the live DB: read it in place, read-only.
        if not os.path.exists(COOKIE_DB):
            raise
        con = sqlite3.connect(f"file:{COOKIE_DB}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "select host_key, name, value from cookies "
                "where host_key in ('hh.ru', '.hh.ru') and length(value) > 0"
            ).fetchall()
        finally:
            con.close()
    # Dedupe by name; prefer the host-only 'hh.ru' cookie over '.hh.ru'.
    best = {}
    for host, name, value in rows:
        if name not in best or host == "hh.ru":
            best[name] = value
    return "; ".join(f"{k}={v}" for k, v in best.items())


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
    try:
        cookie = load_cookies()
    except Exception as exc:
        print(f"hh.ru: не удалось прочитать cookies превью-браузера — {exc}")
        return 1
    if "hhtoken=" not in cookie:
        print("hh.ru: в превью-браузере нет cookie hhtoken — пользователь не авторизован, подъём не выполнен.")
        return 1
    try:
        raw = fetch_profile(cookie)
    except Exception as exc:
        print(f"hh.ru: не удалось открыть профиль — {exc}")
        return 1
    xsrf, authorized, resumes = parse_page(raw)
    if not authorized or not resumes:
        print("hh.ru: профиль недоступен или пользователь не авторизован в браузере правой панели — подъём не выполнен.")
        return 1

    raised, cooled, blocked, failed = [], [], [], []
    now_ms = int(time.time() * 1000)
    for rv in resumes:
        title = rv["title"] or (rv["hash"] or "")[:8]
        if not rv["hash"]:
            continue
        if not rv["can_touch"] and not rv["next_touch_at"]:
            # Карточка без ссылки «Поднять в поиске» — обычно «Многие не видят ваше резюме».
            blocked.append(title)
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
    if blocked:
        lines.append("Не поднимается (ограниченная видимость, в карточке «Многие не видят ваше резюме»): "
                     + "; ".join(f"«{t}»" for t in blocked) + ".")
    if failed:
        parts = [f"«{t}» — HTTP {c} {e}" for t, c, e in failed]
        lines.append("Ошибки: " + "; ".join(parts) + ".")
    if not raised and not cooled and not failed and not blocked:
        lines.append("Резюме не найдены.")
    next_times = [ts for _, ts in cooled] + [verified_next.get(h, (None, None))[1] for _, h in raised]
    next_times = [ts for ts in next_times if ts]
    if next_times:
        lines.append(f"Следующий доступный подъём: {fmt_ts(min(next_times))} МСК ({datetime.fromtimestamp(min(next_times) / 1000, MSK).strftime('%d.%m')}).")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
