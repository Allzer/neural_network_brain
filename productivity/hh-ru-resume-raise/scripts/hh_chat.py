#!/usr/bin/env python3
"""hh.ru chat (chatik): read messages and send a reply using preview-pane cookies.

Usage:
  python3 hh_chat.py read <chatId>
  python3 hh_chat.py send <chatId> "<text>"

Cookie DB auto-detected (hermes-preview*/Cookies with hhtoken); pass
--cookie-db PATH before the subcommand to override.
Read prints: id | time | author | isBot | type | text. The hh AI interviewer
is name 'ИИ-помощник' with isBot=True; anything else is a human.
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
import urllib.error
import urllib.request
import uuid

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
IFRAME_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "iframe",
    "Referer": "https://hh.ru/applicant/negotiations",
}


def find_cookie_db():
    cands = sorted(glob.glob(os.path.expanduser("~/.config/Hermes/Partitions/hermes-preview*/Cookies")),
                   key=os.path.getmtime, reverse=True)
    for p in cands:
        try:
            c = sqlite3.connect("file:%s?mode=ro&immutable=1" % p, uri=True)
            row = c.execute("select value from cookies where name='hhtoken' and value != '' limit 1").fetchone()
            c.close()
            if row:
                return p
        except sqlite3.Error:
            continue
    return None


def load_cookies(db):
    tmp = os.path.expanduser("~/.cache/hh_cookies_tmp.sqlite")
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    shutil.copyfile(db, tmp)
    c = sqlite3.connect(tmp)
    parts = {}
    for name, value in c.execute("select name, value from cookies where host_key like '%hh.ru%' and value != ''"):
        parts.setdefault(name, value)
    c.close()
    os.remove(tmp)
    return "; ".join(f"{k}={v}" for k, v in parts.items())


def http(url, cookie, headers=None, data=None, method=None):
    h = {"User-Agent": UA, "Cookie": cookie}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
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


def xsrf(cookie):
    code, page = http("https://hh.ru/applicant/negotiations", cookie, headers=IFRAME_HEADERS)
    m = re.search(r'"xsrfToken":"([^"]+)"', html.unescape(page))
    return m.group(1) if m else ""


def cmd_read(chat_id, db):
    cookie = load_cookies(db or find_cookie_db())
    code, body = http(f"https://chatik.hh.ru/chat/{chat_id}", cookie, headers=dict(IFRAME_HEADERS))
    if code != 200:
        print(f"HTTP {code}")
        return 1
    p = html.unescape(body)
    i = p.find('"chatData":{"chat":{')
    if i < 0:
        print("no chatData in page — not authorized?")
        return 1
    obj, _ = json.JSONDecoder().raw_decode(p[i + len('"chatData":'):])
    for m in obj["chat"]["messages"]["items"]:
        pd = m.get("participantDisplay") or {}
        text = (m.get("text") or "").replace("\n", " ")[:500]
        print(f"{m['id']} | {m['creationTime'][11:19]} | {pd.get('name')} | bot={bool(pd.get('isBot'))} | {m['type']} | {text}")
    return 0


def cmd_send(chat_id, text, db):
    cookie = load_cookies(db or find_cookie_db())
    token = xsrf(cookie)
    payload = json.dumps({"chatId": int(chat_id), "idempotencyKey": str(uuid.uuid4()), "text": text}).encode()
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://chatik.hh.ru",
        "Referer": f"https://chatik.hh.ru/chat/{chat_id}",
        "X-Xsrftoken": token,
        "X-Requested-With": "XMLHttpRequest",
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }
    code, resp = http("https://chatik.hh.ru/chatik/api/send", cookie, headers=headers, data=payload, method="POST")
    print("HTTP", code)
    print(resp[:500])
    return 0 if code == 200 else 1


if __name__ == "__main__":
    args = sys.argv[1:]
    db = None
    if args[:1] == ["--cookie-db"]:
        db = args[1]
        args = args[2:]
    if len(args) >= 2 and args[0] == "read":
        sys.exit(cmd_read(args[1], db))
    if len(args) >= 3 and args[0] == "send":
        sys.exit(cmd_send(args[1], args[2], db))
    print(__doc__)
    sys.exit(2)
