---
name: preview-cookie-cron-script
description: "Use when porting a preview-cookie cron script (hh.ru raise)."
version: 1.0.0
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [cron, cookies, preview-pane, hh-ru, resume, automation, setup]
    category: productivity
---

# Cookie-сессия превью-браузера → скрипт для cron (шаблон hh.ru)

Как воспроизвести на другом компьютере подъём резюме hh.ru из cron, когда у cron нет доступа к браузеру правой панели (`desktop_ui`). Паттерн общий: cron получает не браузер, а файл с cookies и сеть.

Готовый рабочий пример (задача, а не инструкция по установке): скилл `hh-ru-resume-raise`,
скрипт `hh-ru-resume-raise/scripts/hh_resume_raise.py` (боевая копия `~/.hermes/scripts/hh_resume_raise.py`).
Здесь — как собрать то же с нуля и перенести на другую машину.

## Идея

- Cron-сессии не получают тулсет `desktop_ui` (`desktop_preview`/`drive_preview`) — только чаты из GUI-приложения. Поэтому cron не может кликать в правой панели.
- Зато у cron есть `terminal` (файлы + сеть + python3). Встроенный браузер Hermes — это Chromium (Electron), и его раздел `hermes-preview` пишет cookies в обычную SQLite-базу. На Linux значения в ней лежат открытым текстом.
- Скрипт: копирует базу cookies → собирает заголовок `Cookie` → делает те же HTTP-запросы, что и кнопка в интерфейсе (GET страницы за токеном + POST действия) → перечитывает страницу для проверки → печатает отчёт.

## 1. Что нужно на новой машине

- Hermes Desktop с превью-панелью; пользователь один раз залогинился на сайте в правой панели (вручную, пароль скрипт не вводит и не хранит).
- `python3` (только стандартная библиотека: `sqlite3`, `urllib`, `json`, `re`, `html`). Никаких pip-пакетов.
- Подставь свои пути: `$HOME`, расположение скрипта.

## 2. Найти базу cookies и убедиться, что она читается

Путь Chromium-раздела превью-панели (проверено на Linux):
`~/.config/Hermes/Partitions/hermes-preview/Cookies`

На macOS/Windows это Electron userData каталог Hermes (`~/Library/Application Support/Hermes/...`,
`%APPDATA%\Hermes\...`) — точный путь не проверен, найди фактический:
`find ~ -name Cookies -path '*Partitions*' 2>/dev/null`.

Проверено на Windows 10 (Hermes Desktop, профиль `glupi`): база лежит в
`%APPDATA%\Hermes\Partitions\hermes-preview-<профиль>\Network\Cookies` (обрати внимание на `Network\` в пути
у Electron/Chromium нового поколения), `value` у `hhtoken`/`hhuid`/`hhul` открытым текстом, `encrypted_value`
пуст — DPAPI не применяется. Готовая Windows-копия скрипта: `hh-ru-resume-raise/scripts/hh_resume_raise_windows.py`
(дополнительно: DNS-фолбэк через DoH `8.8.8.8`, если системный резолвер не отвечает при VPN).

Диагностика (копия обязательна — Chromium может держать лок):

```bash
cp "$COOKIE_DB" /tmp/c.sqlite
python3 - <<'PY'
import sqlite3
c = sqlite3.connect('/tmp/c.sqlite')
print([r[0] for r in c.execute('pragma table_info(cookies)')])
for r in c.execute("select host_key,name,length(value),substr(value,1,3),length(encrypted_value)
                   from cookies where host_key like '%hh.ru%'"):
    print(r)
PY
```

Ожидаемо: таблица `cookies`, у ключевых cookie (`hhtoken`, `hhuid`, `hhul`) непустой `value` и
`encrypted_value` = 0.

Если `value` пуст, а `encrypted_value` начинается с `v10` — cookies зашифрованы (keyring/Keychain/DPAPI).
Тогда: либо расшифровать (Linux `chrome safe storage`, macOS Keychain, Windows `win32crypt`), либо
не городить скрипт — выполнять действие в чате из Hermes Desktop, где `desktop_ui` доступен.

**Никогда** не копируй файл Cookies в репозиторий, скилл или постоянный путь: скрипт кладёт копию в
`~/.hermes/cache/scratch/` и не логирует значения cookie.

## 3. Разобрать действие сайта (один раз, в превью-панели)

1. Открой целевую страницу в превью-панели, залогинься.
2. Скопируй cookies тем же запросом и через `curl`/`urllib` с заголовком `Cookie` забери HTML страницы.
3. Найди в HTML то, чем пользуется фронтенд:
   - у hh.ru — `"xsrfToken":"<32 hex>"` (перед разбором сделай `html.unescape`, иначе токен с `&quot;` и т.п. не найдётся) и JSON `"applicantResumes": [...]`, где у каждого резюме `_attributes.hash`, `_attributes.canTouch`, `_attributes.nextTouchAt` (эпоха, мс);
   - признак авторизации — на hh.ru наличие «Мои резюме» и `applicantResumes`; если их нет — не авторизован.
4. Определи мутирующий запрос (у hh.ru — `POST https://hh.ru/applicant/resumes/touch`, тело `resume=<hash>&undirectable=true`):
   - метод, URL, `Content-Type`, payload, обязательные заголовки (`X-Xsrftoken`, `X-Requested-With: XMLHttpRequest`, `Referer`, `Origin`), реалистичный `User-Agent`.
   - пустые поля вроде `fingerprintIteration2`/`fingerprintSp` сервер принимает.
5. Приучи себя различать ответы (у hh.ru): `200` — поднято; `403` — нет/неверный XSRF; `409` с `{"errorKey":"TOUCH_LIMIT_EXCEEDED"}` — кулдаун (значит авторизация и запрос корректны).

## 4. Собрать скрипт

Скопируй `hh-ru-resume-raise/scripts/hh_resume_raise.py` в `~/.hermes/scripts/` и правь под сайт/машину.
Скелет и что важно в каждой части:

- `COOKIE_DB` / `TMP_DB` — пути базы cookies и копии в scratch (поправь на новой машине).
- `load_cookies()` — `shutil.copyfile`, затем `sqlite3` `select name, value from cookies where host_key like '%host%'`, склейка `k=v; ...`. Домены бери по `host_key`, чтобы не тащить cookie чужих сайтов.
- `fetch_profile(cookie)` — `urllib.request.Request` с `User-Agent`, `Cookie`, `Accept-Language`.
- `parse_page(raw)` — `re.search(r'"xsrfToken":"([^"]+)"')` и `json.JSONDecoder().raw_decode(...)` от позиции `"applicantResumes":` (устойчивее жадных regex по вложенному JSON).
- `touch(cookie, xsrf, hash)` — `urllib.parse.urlencode(...).encode()`, POST с заголовком `X-Xsrftoken`, разбор ошибок `urllib.error.HTTPError` (тело → `errorKey`).
- Логика: поднимать только если `canTouch` или `nextTouchAt <= now`; остальные печатать как «На кулдауне» с временем доступности.
- Проверка: после POST перечитать профиль и убедиться, что `canTouch` стал `False` и появился новый `nextTouchAt`; так в отчёте появляется «подтверждено».
- Отчёт на русском: что поднято, что на кулдауне, ошибки, ближайшее время следующего подъёма. Время `nextTouchAt` — UTC-эпоха мс, показывай в нужной зоне (в примере МСК), а не в локали сервера.
- Коды возврата: `0` — прогон выполнен, `1` — не авторизован/нет доступа. Никаких попыток решить капчу или перелогиниться.

## 5. Проверить вручную ДО cron

```bash
python3 ~/.hermes/scripts/hh_resume_raise.py
echo $?
```

- Ожидаемо: «hh.ru — подъём резюме, <дата> <время> МСК», список «Подняты: «…» (подтверждено, следующее поднятие в HH:MM)», код 0.
- Выйти из аккаунта в панели и повторить: должно быть «профиль недоступен или пользователь не авторизован…», код 1 — это признак того, что проверка авторизации работает.
- Повторный запуск в кулдауне: те же резюме должны попасть в «На кулдауне», без ложных «Подняты».

## 6. Подключить cron

`cronjob_manage action="create"`:
- `name`: «Автоматическое поднятие в поиске резюме на hh.ru» (по вкусу);
- `schedule`: `every 2h` (кулдаун hh.ru — 4 ч, так каждый второй прогон будет отчётом «на кулдауне»);
- `prompt`: «Запусти в терминале команду `python3 <абсолютный путь>/hh_resume_raise.py` и верни её stdout дословно как мини-отчёт (это подъём резюме в поиске на hh.ru). Если вывод пустой или скрипт завершился с ошибкой — сообщи об этом и код возврата. Ничего другого не делай.»;
- `enabled_toolsets`: `["terminal"]`;
- `deliver`: `inbox,telegram` (или `inbox`) — рабочий вариант; agent-задача с `terminal` реально доставляет в оба места.

Нюансы:
- `no_agent: true` + `script` (скрипт как сама задача) для доставки в `inbox` не годится — cronjob_manage её отклоняет; `no_agent` имеет смысл только если нужна доставка без inbox.
- В поле `script` допускается только имя файла относительно `~/.hermes/scripts/` (абсолютный путь отклоняется), а в `prompt` — любой.
- Абсолютный путь в `prompt` пиши под новую машину; проверь прогон `cronjob_manage action="run"` и посмотри вывод в `~/.hermes/cron/output/<job_id>/`.
- Планировать промпт, который зовёт `desktop_preview`/`drive_preview`, нельзя — в cron этих тулов нет; скрипт с cookies и есть обход.
- Эмуляция десктопного чата из cron (клики через uinput в окне приложения) — не вариант: зависит от разблокированного экрана, фокуса и координат.

## 7. Чек-лист переноса на другой компьютер

- [ ] Найти фактический путь `Cookies` превью-панели и прописать его в `COOKIE_DB` (и `TMP_DB`).
- [ ] Проверить, что значения cookie для нужного домена не зашифрованы (см. §2).
- [ ] Залогиниться на сайте в правой панели Hermes (один раз, вручную).
- [ ] Скопировать скрипт в `~/.hermes/scripts/<имя>.py`, поправить константы и тексты.
- [ ] `python3`-прогон: код 0 и «подтверждено» либо ожидаемый кулдаун.
- [ ] Создать cron-задачу (`enabled_toolsets: ["terminal"]`, `deliver: inbox,telegram`), сделать пробный `run`.
- [ ] Убедиться, что первый плановый прогон пришёл в inbox/Telegram.

## Другой профиль Hermes (а не default)

У каждого профиля своя партиция превью-браузера и свой cron:
- Cookies профиля `<name>` лежат в `~/.config/Hermes/Partitions/hermes-preview-<name>/Cookies` (проверено: у профиля `glupi` — `hermes-preview-glupi`, hh.ru-сессия там своя, но того же аккаунта).
- Скрипт кладётся в `~/.hermes/profiles/<name>/scripts/hh_resume_raise.py`, в копии меняются `COOKIE_DB` и `TMP_DB` (у каждой копии своя временная база, иначе гонка при одновременном запуске).
- Задача создаётся из CLI: `hermes -p <name> cron create "every 2h" "<промпт>" --name "..." --deliver inbox`. CLI не умеет `enabled_toolsets` — после создания добить через API: `sys.path.insert(0, "~/.hermes/hermes-agent"); from cron.jobs import use_cron_store, update_job; with use_cron_store("~/.hermes/profiles/<name>"): update_job(job_id, {"enabled_toolsets": ["terminal"]})`.
- Доставка: `inbox` работает и для не-default профиля (файлится в Inbox этого профиля, `cron_inbox` в `model_config` сессии); проверять через `hermes -p <name> cron runs <job_id>` → `delivery=delivered` и `~/.hermes/profiles/<name>/cron/output/<job_id>/`.
- Два таких job'а на один аккаунт сайта не конфликтуют: серверный кулдаун всё равно блокирует; разнесённые расписания просто повышают шанс попасть в первое окно после кулдауна.

## Подводные камни

- Сессия живёт, пока живы cookies превью-панели. Очистка данных браузера, выход из аккаунта или истёкший токен ломают скрипт — он должен честно печатать «не авторизован» и код 1, а не падать трейсбеком. Восстановление: войти в аккаунт в превью-панели заново.
- Cookies привязаны к домену: фильтруй по `host_key LIKE '%hh.ru%'`, не собирай все подряд.
- Кулдаун считает сервер; никогда не верь локальным часам вместо `nextTouchAt` и не заявляй подъём, если `canTouch=false`.
- Если сайт сменил вёрстку/поле в JSON/заголовки — скрипт сломается; чинится повторным разбором §3. Признак: разбор вернул 0 резюме.
- Скрипт рассчитан на stdlib; не добавляй зависимостей — cron-сессия должна запускать его из коробки.
