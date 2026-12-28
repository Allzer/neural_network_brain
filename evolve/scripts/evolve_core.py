#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""evolve — недельный анализ работы профиля Hermes (только стандартная библиотека).

Реализация: чтение state.db (mode=ro), расчёт метрик, поиск повторяющихся
проблем, хранение отчётов/предложений/решений в evolve/evolve.sqlite3,
команды /evolve. Сетевого доступа нет. Текст переписки и результаты
инструментов не сохраняются и не выводятся.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import platform
import re
import sqlite3
import sys
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "1.0.0"
SCHEMA_VERSION = 1
MSK = timezone(timedelta(hours=3), "MSK")  # Europe/Moscow, фиксированный UTC+3
WEEK = 7 * 86400
MAX_SUMMARY = 1500
MAX_PROPOSALS_SHOWN = 5
RETENTION_WEEKS = 12
REJECT_HIDE_WEEKS = 4
LOOKBACK_USER = 30 * 86400

MONTHS_GEN = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]

SAFE_TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")
SAFE_SKILL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$")
EVOLVE_CMD_RE = re.compile(r"^\s*/evolve(\s|$)", re.I)
SERVICE_PREFIXES = (
    "[important", "[system", "<system", "[cron", "[scheduled",
    "note: the following", "[context", "[system message",
)

THRESHOLDS = {
    "failure_min_occurrences": 3,
    "failure_min_sessions": 2,
    "automation_min_len": 3,
    "automation_min_sessions": 3,
    "correction_min_occurrences": 2,
    "correction_min_sessions": 2,
    "max_proposals_shown": MAX_PROPOSALS_SHOWN,
}

KIND_LABELS = {
    "failure": "повторный сбой",
    "correction": "возможная коррекция",
    "automation": "возможная автоматизация",
    "duplicate_skills": "возможный дубль навыка",
}
KIND_ORDER = {"failure": 0, "correction": 1, "automation": 2, "duplicate_skills": 3}

ERROR_LABELS = {
    "timeout": "тайм-аут",
    "permission": "нет доступа",
    "not_found": "не найдено",
    "network": "сетевая ошибка",
    "syntax": "синтаксическая ошибка",
    "missing_dependency": "нет зависимости",
    "missing_command": "команда не найдена",
    "bad_json": "некорректный JSON",
    "killed_signal": "прервано сигналом",
    "approval_blocked": "заблокировано подтверждением",
    "stale_write_blocked": "запись отклонена (устаревшая версия)",
    "cancelled": "отменено",
    "unclassified": "неклассифицированная ошибка",
}

CORRECTION_MARKERS = [
    ("missed_requirement", ("я просил", "я же просил", "ты пропустил", "я имел в виду", "you missed", "i asked")),
    ("wrong_result", ("это неверно", "неверно", "неправильно", "ты ошибся", "ошибся", "это не то", "не то, что", "that is wrong", "that's wrong", "incorrect")),
]
CORRECTION_LABELS = {
    "missed_requirement": "упущено требование",
    "wrong_result": "неверный результат",
}


# --------------------------------------------------------------------------
# Ошибки
# --------------------------------------------------------------------------

class SourceError(Exception):
    """Источник state.db недоступен или несовместим."""


class EvolveError(Exception):
    """Безопасная ошибка команды (текст можно показывать)."""


# --------------------------------------------------------------------------
# Время / форматирование
# --------------------------------------------------------------------------

def week_start_for(ts: float) -> float:
    dt = datetime.fromtimestamp(ts, MSK)
    monday = dt.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=dt.weekday())
    return monday.timestamp()


def week_iso(ts: float) -> str:
    return datetime.fromtimestamp(week_start_for(ts), MSK).strftime("%Y-%m-%d")


def iso_ts(iso: str) -> float:
    return datetime.strptime(iso, "%Y-%m-%d").replace(tzinfo=MSK).timestamp()


def fmt_period(ws: float, we: float) -> str:
    a = datetime.fromtimestamp(ws, MSK)
    b = datetime.fromtimestamp(we - 1, MSK)
    if a.year == b.year and a.month == b.month and a.day == b.day:
        return f"{a.day} {MONTHS_GEN[a.month - 1]} {a.year}"
    if a.year == b.year and a.month == b.month:
        return f"{a.day}–{b.day} {MONTHS_GEN[a.month - 1]} {a.year}"
    if a.year == b.year:
        return f"{a.day} {MONTHS_GEN[a.month - 1]} – {b.day} {MONTHS_GEN[b.month - 1]} {a.year}"
    return f"{a.day} {MONTHS_GEN[a.month - 1]} {a.year} – {b.day} {MONTHS_GEN[b.month - 1]} {b.year}"


def fmt_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m.%Y %H:%M")


def fmt_pct(value):
    if value is None:
        return "н/д"
    return f"{value:.1f}".replace(".", ",") + "%"


def plural_sessions(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "сессии"
    return "сессиях"


def detect_os_name() -> str:
    if sys.platform.startswith("linux"):
        try:
            with open("/etc/os-release", "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("NAME="):
                        val = line.split("=", 1)[1].strip().strip('"').strip("'")
                        if val:
                            return val
        except OSError:
            pass
    return platform.system() or "unknown"


def resolve_profile_home(explicit=None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("EVOLVE_PROFILE_HOME") or ""
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def detect_profile_name(profile_home: Path) -> str:
    p = profile_home
    if p.parent.name == "profiles":
        return p.name
    if p.name == ".hermes":
        return "default"
    return p.name or "profile"


def install_key(profile_home: Path) -> str:
    raw = f"{platform.node()}|{str(profile_home.resolve())}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------
# Мини-настройки из config.yaml (без PyYAML) и каталог навыков
# --------------------------------------------------------------------------

def _strip_quotes(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    return v


def read_skills_config(profile_home: Path) -> dict:
    """Читает блок skills: из config.yaml. Возвращает dict с ключами
    create_dir, external_dirs, write_approval (None если неизвестно)."""
    cfg = profile_home / "config.yaml"
    out = {"create_dir": None, "external_dirs": [], "write_approval": None, "parsed": False}
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    lines = text.splitlines()
    in_block = False
    current_list_key = None
    for line in lines:
        if not in_block:
            if re.match(r"^skills:\s*$", line):
                in_block = True
                out["parsed"] = True
            continue
        if not line.strip():
            continue
        if not line[0].isspace():
            if line.lstrip().startswith("#"):
                continue
            break  # следующий ключ верхнего уровня
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", stripped)
        if m:
            key, val = m.group(1), m.group(2).strip()
            current_list_key = None
            if key == "create_dir" and val:
                out["create_dir"] = os.path.expanduser(_strip_quotes(val))
            elif key == "write_approval" and val:
                low = _strip_quotes(val).lower()
                if low in ("true", "yes", "on"):
                    out["write_approval"] = True
                elif low in ("false", "no", "off"):
                    out["write_approval"] = False
            elif key == "external_dirs":
                current_list_key = "external_dirs"
                if val.startswith("["):
                    inner = val.strip("[]")
                    for part in inner.split(","):
                        part = _strip_quotes(part)
                        if part:
                            out["external_dirs"].append(os.path.expanduser(part))
        elif stripped.startswith("- ") and current_list_key == "external_dirs":
            out["external_dirs"].append(os.path.expanduser(_strip_quotes(stripped[2:])))
    return out


def parse_frontmatter(text: str) -> dict:
    """Минимальный разбор YAML-шапки SKILL.md (name/description)."""
    res = {}
    if not text.startswith("---"):
        return res
    end = text.find("\n---", 3)
    if end == -1:
        return res
    block = text[3:end]
    for line in block.splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$", line.strip())
        if m:
            res[m.group(1)] = _strip_quotes(m.group(2))
    return res


def discover_skills(profile_home: Path, skills_cfg: dict) -> dict:
    """Возвращает {'skills': [...], 'limitations': [...]}."""
    roots = []
    seen_roots = set()

    def add_root(path, label):
        if not path:
            return
        try:
            rp = Path(path).expanduser().resolve()
        except OSError:
            return
        if rp in seen_roots or not rp.is_dir():
            return
        seen_roots.add(rp)
        roots.append((rp, label))

    add_root(profile_home / "skills", "profile")
    add_root(skills_cfg.get("create_dir"), "create_dir")
    labels = {"profile": "profile", "create_dir": "create_dir"}
    for d in skills_cfg.get("external_dirs") or []:
        add_root(d, "external")
    skills = []
    limitations = []
    seen_files = set()
    for root, label in roots:
        try:
            entries = sorted(root.rglob("SKILL.md"))
        except OSError:
            limitations.append("каталог навыков недоступен")
            continue
        for f in entries:
            parts = set(f.relative_to(root).parts)
            if parts & {".git", "node_modules", "__pycache__", ".venv"}:
                continue
            try:
                real = f.resolve()
            except OSError:
                continue
            if real in seen_files:
                continue  # разные пути к одному файлу = одна копия
            seen_files.add(real)
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            fm = parse_frontmatter(text)
            name = str(fm.get("name") or f.parent.name).strip()
            if not SAFE_SKILL_RE.match(name):
                name = f.parent.name
            desc = str(fm.get("description") or "").strip()
            try:
                rel = str(f.parent.relative_to(root).as_posix())
            except ValueError:
                rel = f.parent.name
            if rel in (".", ""):
                rel = "."
            skills.append({
                "name": name,
                "description": desc,
                "root_label": label,
                "rel_path": rel,
                "real_path": str(real),
                "skill_dir": str(real.parent),
                "text": text,
            })
    return {"skills": skills, "limitations": limitations, "roots": [str(r) for r, _ in roots]}


# --------------------------------------------------------------------------
# Адаптер state.db (только чтение)
# --------------------------------------------------------------------------

def _columns(conn, table: str) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _parse_json(text):
    if not text:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _chunks(seq, size):
    seq = list(seq)
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


class StateAdapter:
    """Читает согласованный снимок state.db в режиме mode=ro + query_only."""

    REQUIRED_SESSION = {"id", "started_at"}
    REQUIRED_MESSAGE = {"id", "session_id", "role", "timestamp"}

    def __init__(self, state_db: Path, profile_name: str):
        self.path = Path(state_db)
        self.profile_name = profile_name
        self.limitations = []

    def _open(self):
        if not self.path.exists():
            raise SourceError("state.db профиля не найден")
        try:
            uri = self.path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=5)
        except sqlite3.Error as exc:
            raise SourceError(f"не удалось открыть state.db: {type(exc).__name__}")
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA busy_timeout=5000")
        except sqlite3.Error as exc:
            conn.close()
            raise SourceError(f"state.db недоступен только для чтения: {type(exc).__name__}")
        return conn

    def load(self, week_start: float, week_end: float, build_time: float) -> dict:
        conn = self._open()
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"sessions", "messages"}.issubset(tables):
                raise SourceError("в state.db нет таблиц sessions/messages")
            scols = _columns(conn, "sessions")
            mcols = _columns(conn, "messages")
            if not self.REQUIRED_SESSION.issubset(scols) or not self.REQUIRED_MESSAGE.issubset(mcols):
                missing = []
                if not self.REQUIRED_SESSION.issubset(scols):
                    missing.append("sessions")
                if not self.REQUIRED_MESSAGE.issubset(mcols):
                    missing.append("messages")
                raise SourceError("несовместимая схема state.db: не хватает полей in " + ",".join(missing))

            conn.execute("BEGIN")
            worker_ids = set()
            if "worker_executions" in tables:
                try:
                    worker_ids = {r[0] for r in conn.execute(
                        "SELECT DISTINCT session_id FROM worker_executions "
                        "WHERE kind IN ('cron','child','compute')")}
                except sqlite3.Error:
                    worker_ids = set()

            session_rows = list(conn.execute("SELECT * FROM sessions"))
            return self._process(conn, session_rows, scols, mcols, worker_ids,
                                 week_start, week_end, build_time)
        except sqlite3.Error as exc:
            raise SourceError(f"ошибка чтения state.db: {type(exc).__name__}")
        finally:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            conn.close()

    # ----------------------------------------------------------------
    def _session_filter(self, rows, worker_ids, scols):
        limitations = self.limitations
        excluded = defaultdict(int)
        has_source = "source" in scols
        has_created_source = "created_source" in scols
        has_chat_type = "chat_type" in scols
        has_user_id = "user_id" in scols
        has_parent = "parent_session_id" in scols
        has_model_config = "model_config" in scols
        has_profile = "profile_name" in scols
        os_uid = os.getuid() if hasattr(os, "getuid") else None

        prelim = []
        ext_users = defaultdict(set)
        for r in rows:
            src = (r["source"] if has_source else None) or ""
            cs = (r["created_source"] if has_created_source else None) or ""
            if src in ("cron", "subagent") or cs in ("cron", "subagent"):
                excluded["служебные сессии (cron/subagent)"] += 1
                continue
            if has_parent and r["parent_session_id"]:
                excluded["дочерние сессии"] += 1
                continue
            if has_user_id and (r["user_id"] or "") == "cron-owner":
                excluded["фоновые задания"] += 1
                continue
            if r["id"] in worker_ids:
                excluded["фоновые задания"] += 1
                continue
            if has_model_config:
                mc = _parse_json(r["model_config"])
                if isinstance(mc, dict) and any(k in mc for k in ("_delegate_from", "_subagent_id", "cron_inbox")):
                    excluded["делегированные/фоновые сессии"] += 1
                    continue
            if has_profile and (r["profile_name"] or "") and r["profile_name"] != self.profile_name:
                excluded["чужие профили"] += 1
                continue
            ctype = (r["chat_type"] if has_chat_type else None)
            if ctype is not None and ctype != "dm":
                excluded["групповые чаты"] += 1
                continue
            if ctype is None:
                excluded["неопределённый тип чата"] += 1
                continue
            uid = (r["user_id"] if has_user_id else None) or ""
            if src in ("local", "gui") or cs == "desktop":
                if uid.startswith("uid:"):
                    if os_uid is not None and uid != f"uid:{os_uid}":
                        excluded["другие пользователи"] += 1
                        continue
                elif uid:
                    excluded["другие пользователи"] += 1
                    continue
                prelim.append(r)
            else:
                if not uid:
                    excluded["неопределённый владелец"] += 1
                    continue
                prelim.append(r)
                ext_users[src].add(uid)

        ambiguous_sources = {s for s, users in ext_users.items() if len(users) > 1}
        result = []
        for r in prelim:
            src = (r["source"] if has_source else None) or ""
            uid = (r["user_id"] if has_user_id else None) or ""
            if src not in ("local", "gui") and src in ambiguous_sources:
                excluded["неоднозначный владелец (несколько DM)"] += 1
                continue
            result.append(r)
        for reason, n in sorted(excluded.items()):
            if n:
                limitations.append(f"исключено записей: {reason} — {n}")
        return result

    def _process(self, conn, session_rows, scols, mcols, worker_ids,
                 week_start, week_end, build_time):
        limitations = self.limitations
        included = self._session_filter(session_rows, worker_ids, scols)
        included_ids = {r["id"] for r in included}
        if not included_ids:
            return {
                "sessions": {}, "calls": [], "queries": [], "corrections": [],
                "assistant_events": [], "limitations": limitations,
                "excluded_all": True,
            }

        has_active = "active" in mcols
        has_compacted = "compacted" in mcols
        has_compressed = "_compressed_summary" in mcols
        has_uid = "message_uid" in mcols
        has_pmid = "platform_message_id" in mcols
        has_tool_calls = "tool_calls" in mcols
        has_tool_uids = "tool_call_uids" in mcols
        has_tool_call_id = "tool_call_id" in mcols
        has_tool_call_uid = "tool_call_uid" in mcols
        has_tool_name = "tool_name" in mcols
        has_content = "content" in mcols

        select_cols = ["id", "session_id", "role", "timestamp"]
        for optional in ("content", "tool_calls", "tool_call_id", "tool_call_uid",
                         "tool_call_uids", "tool_name", "message_uid",
                         "platform_message_id", "active", "compacted",
                         "_compressed_summary"):
            if optional in mcols:
                select_cols.append(optional)
        col_sql = ", ".join(select_cols)

        def row_is_live(r):
            if has_active and r["active"] == 0:
                return False
            if has_compacted and r["compacted"] == 1:
                return False
            if has_compressed and r["_compressed_summary"] == 1:
                return False
            return True

        if has_tool_calls is False:
            limitations.append("поле tool_calls отсутствует: вызовы инструментов не учтены")

        # 1) сообщения окна
        window_rows = []
        for chunk in _chunks(sorted(included_ids), 200):
            ph = ",".join("?" * len(chunk))
            q = (f"SELECT {col_sql} FROM messages WHERE session_id IN ({ph}) "
                 f"AND timestamp >= ? AND timestamp < ? ORDER BY timestamp, id")
            window_rows.extend(conn.execute(q, (*chunk, week_start, week_end)).fetchall())

        # 2) сообщения владельца для границ ходов (с запасом назад)
        user_rows = []
        look_ts = week_start - LOOKBACK_USER
        for chunk in _chunks(sorted(included_ids), 200):
            ph = ",".join("?" * len(chunk))
            q = (f"SELECT {col_sql} FROM messages WHERE session_id IN ({ph}) "
                 f"AND role='user' AND timestamp >= ? AND timestamp < ? "
                 f"ORDER BY timestamp, id")
            user_rows.extend(conn.execute(q, (*chunk, look_ts, week_end)).fetchall())

        # 3) разбор вызовов инструментов в окне
        calls = []
        call_index = {}
        assistant_events = []
        parse_notes = defaultdict(int)
        for r in window_rows:
            if not row_is_live(r):
                continue
            if r["role"] == "assistant":
                if r["session_id"] in included_ids:
                    assistant_events.append((r["session_id"], r["timestamp"]))
                if has_tool_calls and r["tool_calls"]:
                    tcs = _parse_json(r["tool_calls"])
                    if not isinstance(tcs, list):
                        parse_notes["tool_calls"] += 1
                        continue
                    uid_map = _parse_json(r["tool_call_uids"]) if has_tool_uids else None
                    if not isinstance(uid_map, dict):
                        uid_map = {}
                    for idx, item in enumerate(tcs):
                        if not isinstance(item, dict):
                            continue
                        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
                        raw_name = fn.get("name") or item.get("name") or ""
                        if not isinstance(raw_name, str) or not SAFE_TOOL_RE.match(raw_name):
                            parse_notes["tool_name"] += 1
                            continue
                        call_id = item.get("id") or item.get("call_id") or item.get("call_uid")
                        if not isinstance(call_id, str) or not call_id:
                            call_id = f"noid:{r['id']}:{idx}"
                            parse_notes["call_id"] += 1
                        key = (r["session_id"], call_id)
                        if key in call_index:
                            continue  # дубль после сжатия/повтора
                        rec = {
                            "session_id": r["session_id"],
                            "call_id": call_id,
                            "call_uid": uid_map.get(call_id) if isinstance(uid_map.get(call_id), str) else None,
                            "name": raw_name,
                            "ts": float(r["timestamp"]),
                            "message_id": r["id"],
                            "skill_arg": None,
                        }
                        if raw_name == "skill_view":
                            args = fn.get("arguments")
                            if isinstance(args, str):
                                args_d = _parse_json(args)
                            elif isinstance(args, dict):
                                args_d = args
                            else:
                                args_d = None
                            if isinstance(args_d, dict):
                                nm = args_d.get("name")
                                if isinstance(nm, str) and SAFE_SKILL_RE.match(nm):
                                    rec["skill_arg"] = nm
                        call_index[key] = rec
                        calls.append(rec)
        for k, n in parse_notes.items():
            limitations.append(f"не разобрано вызовов ({k}): {n}")

        # 4) результаты инструментов по ID вызовов (на момент построения отчёта)
        results = {}
        if calls and (has_tool_call_id or has_tool_call_uid) and has_content:
            tcols = ["id", "session_id", "timestamp", "content"]
            for optional in ("tool_call_id", "tool_call_uid", "tool_name", "active", "compacted",
                             "_compressed_summary"):
                if optional in mcols:
                    tcols.append(optional)
            ids_all = set()
            for c in calls:
                if not c["call_id"].startswith("noid:"):
                    ids_all.add(c["call_id"])
                if c["call_uid"]:
                    ids_all.add(c["call_uid"])
            rows_by_key = defaultdict(list)
            for chunk in _chunks(sorted(ids_all), 250):
                ph = ",".join("?" * len(chunk))
                conds = []
                if has_tool_call_id:
                    conds.append(f"tool_call_id IN ({ph})")
                if has_tool_call_uid:
                    conds.append(f"tool_call_uid IN ({ph})")
                q = (f"SELECT {', '.join(tcols)} FROM messages WHERE role='tool' AND ("
                     + " OR ".join(conds) + ")")
                params = (*chunk,) * len(conds)
                for tr in conn.execute(q, params):
                    rows_by_key[(tr["session_id"], tr["tool_call_id"] if has_tool_call_id else None)].append(tr)
                    if has_tool_call_uid and tr["tool_call_uid"]:
                        rows_by_key[(tr["session_id"], "__uid__" + tr["tool_call_uid"])].append(tr)
            for c in calls:
                cand = list(rows_by_key.get((c["session_id"], c["call_id"]), []))
                if c["call_uid"]:
                    cand += rows_by_key.get((c["session_id"], "__uid__" + c["call_uid"]), [])
                uniq = {}
                for tr in cand:
                    uniq[tr["id"]] = tr
                if not uniq:
                    continue
                cand = sorted(uniq.values(),
                              key=lambda t: (0 if (has_active and t["active"] == 0) else 1, t["id"]))
                results[(c["session_id"], c["call_id"])] = cand[0]
        elif calls:
            limitations.append("поля связи вызова с результатом отсутствуют")

        # 5) ходы, запросы владельца, коррекции, исключение /evolve
        per_session_user = defaultdict(list)
        for r in user_rows:
            per_session_user[r["session_id"]].append(r)

        session_state = {}
        queries = []
        corrections = []
        excluded_evolve_turns = 0
        service_msgs = 0
        seen_msg = defaultdict(set)

        def msg_dedupe_key(r):
            if has_uid and r["message_uid"]:
                return ("uid", r["message_uid"])
            if has_pmid and r["platform_message_id"]:
                return ("pmid", r["platform_message_id"])
            c = r["content"] if (has_content and r["content"]) else ""
            h = hashlib.sha256((c or "").encode("utf-8", "replace")).hexdigest()[:16]
            return ("fp", r["role"], float(r["timestamp"]), h)

        # объединяем окно и предысторию владельца в хронологический порядок
        combined = defaultdict(list)
        for r in user_rows:
            combined[r["session_id"]].append(r)
        for r in window_rows:
            if r["role"] != "user":
                combined[r["session_id"]].append(r)
        for sid in combined:
            combined[sid].sort(key=lambda r: (float(r["timestamp"]), r["id"]))

        call_by_session = defaultdict(list)
        for c in calls:
            call_by_session[c["session_id"]].append(c)
        for sid in call_by_session:
            call_by_session[sid].sort(key=lambda c: (c["ts"], c["message_id"]))

        call_turn = {}
        active_sessions = set()
        for sid, rows in combined.items():
            turn = 0
            excluded_turn = False
            seen_uid = set()
            last_user_ts = None
            for r in rows:
                if not row_is_live(r):
                    continue
                role = r["role"]
                in_window = week_start <= float(r["timestamp"]) < week_end
                if role == "user":
                    dk = msg_dedupe_key(r)
                    if dk in seen_uid:
                        continue
                    seen_uid.add(dk)
                    content = (r["content"] if has_content and r["content"] else "") or ""
                    stripped = content.lstrip()
                    low = stripped.lower()
                    if any(low.startswith(p) for p in SERVICE_PREFIXES):
                        service_msgs += 1
                        continue
                    turn += 1
                    excluded_turn = bool(EVOLVE_CMD_RE.match(stripped))
                    last_user_ts = float(r["timestamp"])
                    if not in_window:
                        continue
                    if excluded_turn:
                        excluded_evolve_turns += 1
                        continue
                    # запрос владельца
                    queries.append({
                        "session_id": sid, "message_id": r["id"],
                        "ts": float(r["timestamp"]),
                        "uid": (r["message_uid"] if has_uid else None),
                    })
                    active_sessions.add(sid)
                    cat = detect_correction_category(content)
                    if cat:
                        corrections.append({
                            "session_id": sid, "message_id": r["id"],
                            "ts": float(r["timestamp"]), "category": cat,
                        })
                    session_state[(sid, turn)] = last_user_ts
                elif role == "assistant":
                    if in_window:
                        dk = msg_dedupe_key(r)
                        if dk in seen_uid:
                            continue
                        seen_uid.add(dk)
                        if not excluded_turn:
                            active_sessions.add(sid)
                # привязка вызовов к ходу по времени
            # конец цикла
            # вызовы в окне привязываем к последнему ходу до них
            user_marks = []
            for r in rows:
                if r["role"] != "user":
                    continue
                if not row_is_live(r):
                    continue
                content = (r["content"] if has_content and r["content"] else "") or ""
                stripped = content.lstrip()
                low = stripped.lower()
                if any(low.startswith(p) for p in SERVICE_PREFIXES):
                    continue
                user_marks.append((float(r["timestamp"]), r["id"],
                                   bool(EVOLVE_CMD_RE.match(stripped))))
            for c in call_by_session.get(sid, []):
                # определяем ход: последняя метка пользователя с ts <= c.ts
                mark = None
                for (uts, uid, is_ev) in user_marks:
                    if uts <= c["ts"] + 1e-6:
                        mark = (uts, uid, is_ev)
                    else:
                        break
                c["turn"] = (sid, mark[1] if mark else 0)
                c["turn_excluded"] = bool(mark[2]) if mark else False

        if excluded_evolve_turns:
            limitations.append(f"исключены ходы /evolve: {excluded_evolve_turns}")
        if service_msgs:
            limitations.append("пропущены служебные вставки в сообщениях владельца")
        if has_uid is False:
            limitations.append("поле message_uid отсутствует: дубли исключались по отпечатку")

        # 6) исходы вызовов
        outcome_counts = defaultdict(int)
        final_calls = []
        for c in calls:
            if c.get("turn_excluded"):
                continue
            tr = results.get((c["session_id"], c["call_id"]))
            if tr is None:
                outcome, err_class = "unknown", None
            else:
                outcome, err_class = classify_result(c["name"], tr["content"])
            outcome_counts[outcome] += 1
            c["outcome"] = outcome
            c["err_class"] = err_class
            c["result_message_id"] = tr["id"] if tr is not None else None
            final_calls.append(c)

        if any(c["outcome"] == "unknown" for c in final_calls):
            limitations.append("часть вызовов без результата или с неразборчивым статусом")
        if outcome_counts.get("unknown") and any(
                c["outcome"] == "unknown" and c["result_message_id"] is None for c in final_calls):
            limitations.append("для части вызовов связанный результат не найден")

        # 7) привязка навыка к ходу (наблюдаемая: skill_view в том же ходе)
        skills_by_turn = defaultdict(set)
        for c in final_calls:
            if c["name"] == "skill_view" and c.get("skill_arg"):
                skills_by_turn[c["turn"]].add(c["skill_arg"])
        for c in final_calls:
            linked = skills_by_turn.get(c["turn"], set())
            c["linked_skill"] = sorted(linked)[0] if len(linked) == 1 else None

        sessions_meta = {}
        for r in included:
            sessions_meta[r["id"]] = {
                "started_at": float(r["started_at"]),
                "source": (r["source"] if "source" in scols else None),
            }

        return {
            "sessions": sessions_meta,
            "calls": final_calls,
            "queries": queries,
            "corrections": corrections,
            "assistant_events": [(s, t) for (s, t) in assistant_events if week_start <= t < week_end],
            "active_sessions": sorted(active_sessions),
            "limitations": limitations,
            "excluded_all": False,
            "has_uid": has_uid,
        }


# --------------------------------------------------------------------------
# Классификация результатов и ошибок
# --------------------------------------------------------------------------

DENIED_STATUS = {"blocked", "denied", "rejected", "approval_blocked"}
CANCELLED_STATUS = {"cancelled", "canceled", "aborted", "interrupted"}
SUCCESS_STATUS = {"success", "ok", "completed", "done", "sent", "delivered", "queued", "started"}
TOOL_SUCCESS_KEYS = {
    "read_file": ("content", "total_entries"),
    "search_files": ("matches", "files", "total_count"),
    "tool_search": ("tools",),
    "tool_describe": ("tools",),
    "skills_list": ("skills",),
    "skill_view": ("content",),
    "computer_use": ("windows", "elements", "summary"),
    "manage_connections": ("mcp_servers",),
    "delegate_task": ("delegation_id", "subagent_ids"),
    "message_agent": ("delivery_id",),
    "session_search": ("results", "count"),
}


def classify_error_text(err) -> str:
    if isinstance(err, dict):
        parts = []
        for k in ("type", "code", "name", "message", "detail", "error"):
            v = err.get(k)
            if isinstance(v, (str, int, float)):
                parts.append(str(v))
        text = " ".join(parts)
    elif isinstance(err, (list, tuple)):
        text = " ".join(str(x) for x in err if isinstance(x, (str, int, float)))
    else:
        text = str(err)
    t = text.lower()
    rules = [
        ("timeout", ("timeout", "timed out", "time out", "таймаут", "deadline exceeded", "etimedout")),
        ("permission", ("permission denied", "access denied", "operation not permitted", "eacces", "eperm", "forbidden")),
        ("not_found", ("no such file", "not found", "enoent", "does not exist", "не найден", "404")),
        ("network", ("connection refused", "connection reset", "name or service not known",
                     "temporary failure in name resolution", "network is unreachable",
                     "econnrefused", "econnreset", "enotfound", "dns")),
        ("syntax", ("syntaxerror", "syntax error", "invalid syntax")),
        ("missing_dependency", ("modulenotfounderror", "no module named", "importerror", "cannot import")),
        ("bad_json", ("jsondecodeerror", "expecting value", "invalid json")),
        ("missing_command", ("command not found", "not installed", "no such command", "executable not found")),
    ]
    for cls, keys in rules:
        for k in keys:
            if k in t:
                return cls
    return "unclassified"


def classify_result(tool: str, content):
    """Возвращает (outcome, error_class). outcome: success|error|cancelled|denied|unknown."""
    if content is None:
        return "unknown", None
    if isinstance(content, (bytes, bytearray)):
        try:
            content = content.decode("utf-8", "replace")
        except Exception:
            return "unknown", None
    if not isinstance(content, str) or not content.strip():
        return "unknown", None
    j = _parse_json(content)
    if not isinstance(j, dict):
        return "unknown", None  # усечённые/завёрнутые результаты не разбираем

    status = j.get("status")
    if isinstance(status, str):
        low = status.lower()
        if low in DENIED_STATUS:
            return "denied", ("approval_blocked" if low in ("blocked", "approval_blocked") else "denied")
        if low in CANCELLED_STATUS:
            return "cancelled", "cancelled"

    if tool == "clarify" and "outcome" in j:
        oc = str(j.get("outcome") or "").lower()
        if oc == "answered":
            return "success", None
        if oc == "timed_out":
            return "error", "timeout"
        if oc in ("cancelled", "skipped"):
            return "cancelled", "cancelled"
        return "error", "unclassified"

    err = j.get("error")
    if err not in (None, "", False, 0, {}, []):
        return "error", classify_error_text(err)

    if isinstance(j.get("success"), bool):
        if j["success"]:
            return "success", None
        detail = j.get("message") or j.get("detail") or j.get("status")
        return "error", classify_error_text(detail) if detail else "unclassified"

    if j.get("not_found") is True:
        return "error", "not_found"
    if j.get("stale_write_blocked") is True:
        return "error", "stale_write_blocked"

    ec = j.get("exit_code")
    if isinstance(ec, int) and not isinstance(ec, bool):
        if ec == 0:
            return "success", None
        if ec == 124:
            return "error", "timeout"
        if ec < 0 or ec in (130, 137, 143):
            return "error", "killed_signal"
        return "error", f"exit_{ec}"

    if isinstance(status, str):
        low = status.lower()
        if low in ("error", "failed", "failure"):
            detail = j.get("message") or j.get("detail")
            return "error", (classify_error_text(detail) if detail else "unclassified")
        if low in SUCCESS_STATUS:
            return "success", None

    if j.get("hosted_error"):
        return "error", classify_error_text(j.get("hosted_error"))

    for key in TOOL_SUCCESS_KEYS.get(tool, ()):
        if key in j:
            return "success", None

    return "unknown", None


# --------------------------------------------------------------------------
# Коррекции
# --------------------------------------------------------------------------

def _strip_quotes_and_code(text: str) -> str:
    # блоки кода ```...```
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"`[^`]*`", " ", text)
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith(">"):
            continue
        lines.append(line)
    text = "\n".join(lines)
    for pat in (r"«[^»]*»", r"\"[^\"]*\"", r"„[^“]*“", r"“[^”]*”"):
        text = re.sub(pat, " ", text)
    return text.lower()


def detect_correction_category(text: str):
    if not text:
        return None
    clean = _strip_quotes_and_code(text)
    for cat, markers in CORRECTION_MARKERS:
        for m in markers:
            if m in clean:
                return cat
    return None


# --------------------------------------------------------------------------
# Пороги/конфиг
# --------------------------------------------------------------------------

def load_thresholds(profile_home: Path) -> dict:
    th = dict(THRESHOLDS)
    try:
        val = json.loads((profile_home / "evolve" / "thresholds.json").read_text(encoding="utf-8"))
        if isinstance(val, dict):
            for k in list(th):
                if isinstance(val.get(k), int) and val[k] > 0:
                    th[k] = val[k]
    except (OSError, ValueError):
        pass
    return th


# --------------------------------------------------------------------------
# Анализ: метрики и находки
# --------------------------------------------------------------------------

def analyze(ctx: dict, week_start: float, week_end: float,
            skills_info: dict, thresholds: dict) -> dict:
    calls = ctx["calls"]
    limitations = list(ctx.get("limitations") or [])
    for lim in skills_info.get("limitations") or []:
        if lim not in limitations:
            limitations.append(lim)

    total = len(calls)
    succ = sum(1 for c in calls if c["outcome"] == "success")
    err = sum(1 for c in calls if c["outcome"] == "error")
    canc = sum(1 for c in calls if c["outcome"] == "cancelled")
    den = sum(1 for c in calls if c["outcome"] == "denied")
    unk = sum(1 for c in calls if c["outcome"] == "unknown")
    known = succ + err
    error_rate = round(err * 100.0 / known, 1) if known else None
    coverage = round(known * 100.0 / total, 1) if total else None

    tool_stats = defaultdict(lambda: {"attempts": 0, "success": 0, "error": 0,
                                      "cancelled": 0, "denied": 0, "unknown": 0})
    class_stats = {}
    for c in calls:
        ts = tool_stats[c["name"]]
        ts["attempts"] += 1
        ts[c["outcome"]] += 1
    for c in calls:
        if c["outcome"] == "error" and c["err_class"]:
            k = f"{c['name']}|{c['err_class']}"
            if k not in class_stats:
                class_stats[k] = {
                    "attempts": tool_stats[c["name"]]["attempts"],
                    "failures": sum(1 for x in calls
                                    if x["name"] == c["name"] and x["outcome"] == "error"
                                    and x["err_class"] == c["err_class"]),
                }

    # --- находки ---
    findings = []

    # А. повторяющиеся сбои
    fail_groups = defaultdict(list)
    for c in calls:
        if c["outcome"] == "error" and c["err_class"] and c["err_class"] != "unclassified":
            fail_groups[(c["name"], c["err_class"])].append(c)
    for (tool, cls), items in fail_groups.items():
        occ = len(items)
        sessions = {c["session_id"] for c in items}
        if occ < thresholds["failure_min_occurrences"] or len(sessions) < thresholds["failure_min_sessions"]:
            continue
        linked = sorted({c.get("linked_skill") for c in items if c.get("linked_skill")})
        label = error_label(cls)
        findings.append({
            "key": f"failure|{tool}|{cls}",
            "kind": "failure",
            "obj": tool,
            "sig": cls,
            "occurrences": occ,
            "sessions": len(sessions),
            "attempts": tool_stats[tool]["attempts"],
            "failures": occ,
            "cases": _pick_cases(items),
            "facts": {
                "tool": tool, "err_class": cls,
                "error_label": label,
                "occurrences": occ, "sessions": len(sessions),
            },
            "facts_text": f"инструмент {tool}, класс «{label}» ({cls}): "
                          f"{occ} случая(ев) в {len(sessions)} сессиях",
            "hypothesis": "Причина пока неизвестна; это наблюдение по фактам вызовов, а не доказательство ошибки glupi.",
            "cause_text": "Причина пока неизвестна.",
            "next_step": _failure_next_step(cls),
            "step_short": "проверить причину по примерам",
            "criterion": "тест воспроизводит сбой до правки и проходит после неё",
            "linked_skills": linked,
            "primary_skill": linked[0] if len(linked) == 1 else None,
            "prepare_policy": "diagnostic",
            "soul_note": None,
        })

    # В. возможные коррекции
    corr_groups = defaultdict(list)
    for c in ctx["corrections"]:
        corr_groups[c["category"]].append(c)
    for cat, items in corr_groups.items():
        occ = len(items)
        sessions = {i["session_id"] for i in items}
        if occ < thresholds["correction_min_occurrences"] or len(sessions) < thresholds["correction_min_sessions"]:
            continue
        label = CORRECTION_LABELS.get(cat, cat)
        findings.append({
            "key": f"correction|corrections|{cat}",
            "kind": "correction",
            "obj": "corrections",
            "sig": cat,
            "occurrences": occ,
            "sessions": len(sessions),
            "cases": _pick_cases(items),
            "facts": {"category": cat, "label": label, "occurrences": occ, "sessions": len(sessions)},
            "facts_text": f"реплики владельца с признаком «{label}»: {occ} в {len(sessions)} сессиях",
            "hypothesis": "Предположение: признак коррекции может указывать на недопонимание; вина агента не установлена.",
            "cause_text": "Причина не установлена; это предположение по фразе владельца.",
            "next_step": "Проверить, что именно было упущено в каждом примере, и подтвердить причину вручную.",
            "step_short": "разобрать примеры (предположение)",
            "criterion": "после правки признаки коррекции этого типа не повторяются в двух и более сессиях за неделю",
            "linked_skills": [],
            "primary_skill": None,
            "prepare_policy": "diagnostic",
            "soul_note": None,
        })

    # Б. автоматизация
    turns = defaultdict(list)
    for c in calls:
        if c["outcome"] in ("success", "error"):
            turns[c["turn"]].append(c)
    triple_sessions = defaultdict(set)
    triple_turns = defaultdict(int)
    for turn_key, items in turns.items():
        items.sort(key=lambda c: (c["ts"], c["message_id"]))
        names = [c["name"] for c in items]
        seen_triples = set()
        n = thresholds["automation_min_len"]
        if len(names) < n:
            continue
        for i in range(0, len(names) - n + 1):
            tr = tuple(names[i:i + n])
            if tr in seen_triples:
                continue
            if len(set(tr)) < 2:
                continue  # три одинаковых вызова подряд — обычная итерация, не сценарий
            seen_triples.add(tr)
            triple_sessions[tr].add(turn_key[0])
            triple_turns[tr] += 1
    candidates = []
    for tr, sess in triple_sessions.items():
        if len(sess) < thresholds["automation_min_sessions"]:
            continue
        candidates.append((tr, sess, triple_turns[tr]))
    candidates.sort(key=lambda x: (-len(x[1]), -x[2], ">".join(x[0])))
    picked = []
    for tr, sess, turns_n in candidates:
        duplicate = False
        for ptr, psess, _ in picked:
            inter = len(sess & psess)
            union = len(sess | psess)
            if union and inter / union >= 0.8:
                duplicate = True
                break
        if duplicate:
            continue
        picked.append((tr, sess, turns_n))
    catalog = skills_info.get("skills") or []
    for tr, sess, turns_n in picked:
        matched = _match_skills_for_triple(tr, catalog)
        if matched:
            step = (f"Проверить, покрывает ли навык «{matched[0]}» этот сценарий; "
                    "если нет — уточнить цель и подготовить изменение навыка.")
            short = f"проверить навык {matched[0]}"
        else:
            step = ("Проверить на примере, одна ли цель у этих сценариев, прежде чем создавать навык "
                    "или менять существующий.")
            short = "уточнить цель сценария"
        seq = " → ".join(tr)
        auto_cases = []
        for s in sorted(sess):
            for turn_key, items in turns.items():
                if turn_key[0] != s:
                    continue
                names = [c["name"] for c in items]
                if any(tuple(names[i:i + len(tr)]) == tr for i in range(0, max(0, len(names) - len(tr) + 1))):
                    auto_cases.extend(items[:1])
                    break
        findings.append({
            "key": f"automation|{'>'.join(tr)}|",
            "kind": "automation",
            "obj": seq,
            "sig": ">".join(tr),
            "occurrences": turns_n,
            "sessions": len(sess),
            "cases": _pick_cases(auto_cases),
            "facts": {"triple": list(tr), "turns": turns_n, "sessions": len(sess),
                      "matched_skills": matched},
            "facts_text": f"последовательность {seq}: {turns_n} запросов в {len(sess)} сессиях",
            "hypothesis": "Совпадение инструментов — повод уточнить цель, а не доказательство одинаковых задач.",
            "cause_text": "Причина неизвестна: совпадение последовательности лишь сигнал.",
            "next_step": step,
            "step_short": short,
            "criterion": "повтор сценария подтверждён на примере: до правки шаг выполняется вручную, после — одним вызовом",
            "linked_skills": matched,
            "primary_skill": matched[0] if matched else None,
            "prepare_policy": "diagnostic",
            "soul_note": None,
        })

    # Г. дублирующиеся навыки
    findings.extend(_find_duplicate_skills(skills_info, calls))

    for _f in findings:
        _finalize_finding(_f)

    # правило SOUL.md, если один тип замечания связан с разными навыками
    _apply_soul_notes(findings)

    findings.sort(key=lambda f: (KIND_ORDER.get(f["kind"], 9), -f["sessions"],
                                 -f["occurrences"], f["key"]))

    autom_count = sum(1 for f in findings if f["kind"] == "automation")
    return {
        "metrics": {
            "sessions": len({s for s, _ in ctx["assistant_events"]} |
                            {q["session_id"] for q in ctx["queries"]} |
                            {c["session_id"] for c in calls}),
            "queries": len(ctx["queries"]),
            "calls_total": total, "success": succ, "error": err,
            "cancelled": canc, "denied": den, "unknown": unk,
            "error_rate": error_rate, "known": known,
            "coverage": coverage,
            "corrections": len(ctx["corrections"]),
            "automation": autom_count,
            "tasks_completed": None,
        },
        "tool_stats": dict(tool_stats),
        "class_stats": class_stats,
        "findings": findings,
        "limitations": limitations,
    }


def _failure_next_step(cls: str) -> str:
    if cls.startswith("exit_"):
        return ("Проверить в примерах, какая команда завершилась с ненулевым кодом "
                "и что она вывела.")
    return {
        "timeout": "Проверить, какого элемента или ответа ждал инструмент в каждом случае и появлялся ли он до истечения тайм-аута.",
        "permission": "Проверить права доступа к целевому ресурсу и необходимость подтверждения.",
        "not_found": "Проверить, существует ли ожидаемый файл или цель перед вызовом.",
        "network": "Проверить доступность сетевого ресурса и повтор после восстановления связи.",
        "syntax": "Проверить синтаксис аргументов вызова в примерах.",
        "missing_dependency": "Проверить наличие зависимости в окружении перед вызовом.",
        "missing_command": "Проверить, установлена ли команда в окружении.",
        "bad_json": "Проверить формирование JSON в источнике данных.",
        "killed_signal": "Проверить причину прерывания процесса (лимит времени или сигнал).",
    }.get(cls, "Проверить аргументы вызова и окружение в каждом примере.")


def error_label(cls: str) -> str:
    if cls.startswith("exit_"):
        return f"код выхода {cls[5:]}"
    return ERROR_LABELS.get(cls, cls)


def _finalize_finding(f):
    facts = f.setdefault("facts", {})
    facts.setdefault("hypothesis", f.get("hypothesis"))
    facts.setdefault("next_step", f.get("next_step"))
    facts.setdefault("criterion", f.get("criterion"))
    linked = f.get("linked_skills") or []
    facts.setdefault("skill_text", ", ".join(linked) if linked else "навык не определён")
    return f


def _pick_cases(items, limit=3):
    """До limit примеров; сначала по одному из разных сессий, затем остальные."""
    items = sorted(items, key=lambda c: c["ts"])
    picked, seen_sessions, rest = [], set(), []
    for it in items:
        sid = it.get("session_id")
        if sid not in seen_sessions and len(picked) < limit:
            picked.append(it)
            seen_sessions.add(sid)
        else:
            rest.append(it)
    for it in rest:
        if len(picked) >= limit:
            break
        picked.append(it)
    out = []
    for it in picked:
        out.append({
            "session_id": it.get("session_id"),
            "message_id": it.get("message_id") or it.get("result_message_id") or it.get("event_message_id"),
            "event_id": it.get("call_id") or it.get("event_id"),
            "ts": float(it.get("ts") or 0),
            "tool": it.get("tool") or it.get("name") or it.get("tool_name"),
            "err_class": it.get("err_class") or it.get("category"),
            "detail": it.get("detail") or "",
        })
    return out


GENERIC_TOOLS = {
    "terminal", "execute_code", "read_file", "write_file", "patch", "search_files",
    "skill_view", "skills_list", "skill_manage", "memory", "tool_search", "tool_describe",
    "tool_call", "browser_exec", "vision_analyze", "desktop_preview", "clarify",
}


def _match_skills_for_triple(triple, catalog):
    """Локальная проверка: есть ли навык, где все различные инструменты тройки
    упомянуты как код (`tool`). Тройка только из общих инструментов не привязывается
    к навыку (иначе совпадает любой навык, упоминающий terminal)."""
    distinct = [t for t in dict.fromkeys(triple) if t]
    if len(distinct) < 2:
        return []
    specific = [t for t in distinct if t not in GENERIC_TOOLS]
    if not specific:
        return []
    matched = []
    for sk in catalog:
        text = sk.get("text") or ""
        if all(("`" + t + "`") in text for t in distinct):
            if sk["name"] not in matched:
                matched.append(sk["name"])
        if len(matched) >= 2:
            break
    return matched


def _norm_desc(desc: str) -> str:
    return re.sub(r"\s+", " ", (desc or "").strip().lower())


def _find_duplicate_skills(skills_info: dict, calls: list) -> list:
    catalog = skills_info.get("skills") or []
    used = {c.get("skill_arg") for c in calls if c.get("skill_arg")}
    if not used:
        return []
    by_real = {}
    for sk in catalog:
        by_real.setdefault(sk["real_path"], sk)

    findings = []
    seen_groups = set()

    def add_group(members, basis, identity=None):
        # одинаковый набор файлов (имя+описание) = один сигнал, а не два
        sig = frozenset(m["real_path"] for m in members)
        if sig in seen_groups:
            return
        seen_groups.add(sig)
        if basis == "same_name":
            name = members[0]["name"]
            findings.append(_dup_finding(name, basis, "одинаковое имя", members))
        else:
            nd = _norm_desc(members[0].get("description") or "")
            ident = hashlib.sha1(nd.encode("utf-8")).hexdigest()[:8]
            names = ", ".join(sorted({m["name"] for m in members}))
            findings.append(_dup_finding(names, basis, "одинаковое описание", members, identity=ident))

    # одинаковое имя в разных файлах
    by_name = defaultdict(list)
    for sk in by_real.values():
        by_name[sk["name"]].append(sk)
    for name, members in by_name.items():
        if len(members) < 2:
            continue
        if not any(m["name"] in used for m in members):
            continue
        members = sorted(members, key=lambda m: (m["root_label"], m["rel_path"]))
        add_group(members, "same_name")
    # одинаковое непустое описание
    by_desc = defaultdict(list)
    for sk in by_real.values():
        nd = _norm_desc(sk.get("description") or "")
        if nd:
            by_desc[nd].append(sk)
    for nd, members in by_desc.items():
        if len(members) < 2:
            continue
        if not any(m["name"] in used for m in members):
            continue
        members = sorted(members, key=lambda m: (m["name"], m["root_label"], m["rel_path"]))
        add_group(members, "same_description")
    return findings


def _dup_finding(names_label, basis, basis_label, members, identity=None):
    ident = identity or ", ".join(sorted(m["name"] for m in members))
    cases = []
    for m in members[:3]:
        cases.append({
            "session_id": None, "message_id": None,
            "event_id": None, "ts": 0.0, "tool": None, "err_class": None,
            "detail": f"{m['name']} ({m['root_label']}/{m['rel_path']})",
        })
    names = sorted({m["name"] for m in members})
    paths = ", ".join(f"{m['root_label']}/{m['rel_path']}" for m in members[:4])
    return {
        "key": f"duplicate|{basis}|{ident}",
        "kind": "duplicate_skills",
        "obj": ", ".join(names),
        "sig": f"{basis}:{ident}",
        "occurrences": len(members),
        "sessions": 0,
        "cases": cases,
        "facts": {"names": names, "basis": basis, "basis_label": basis_label,
                  "paths": [f"{m['root_label']}/{m['rel_path']}" for m in members]},
        "facts_text": f"навыки {', '.join(names)}: {basis_label}; пути: {paths}",
        "hypothesis": "Возможно дублирование навыка; автоматически объединять нельзя.",
        "cause_text": "Основание — совпадение имени или описания в разных файлах.",
        "next_step": "Показать владельцу имена и основание; решение об объединении или разделении принимает владелец.",
        "step_short": "показать владельцу, решает он",
        "criterion": "остаётся одна копия навыка либо описания явно разведены",
        "linked_skills": [m["name"] for m in members],
        "primary_skill": None,
        "prepare_policy": "diagnostic",
        "soul_note": None,
    }


def _apply_soul_notes(findings: list):
    """Один тип замечания относится к разным навыкам -> проверить общее правило (SOUL.md)."""
    groups = defaultdict(set)
    for f in findings:
        for sk in f.get("linked_skills") or []:
            groups[(f["kind"], f["sig"])].add(sk)
    for f in findings:
        skills = groups.get((f["kind"], f["sig"]), set())
        if len(skills) >= 2:
            f["soul_note"] = (
                "Тот же тип замечания связан с разными навыками ("
                + ", ".join(sorted(skills))
                + "): проверить общее правило поведения glupi. Возможная правка SOUL.md — "
                  "только текст для обсуждения, в очередь навыков не ставится."
            )
            f["prepare_policy"] = "discussion"
            f.setdefault("facts", {})["soul_note"] = f["soul_note"]


# --------------------------------------------------------------------------
# Хранилище evolve.sqlite3
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS proposals (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    key TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL,
    obj TEXT NOT NULL,
    sig TEXT NOT NULL,
    cause TEXT NOT NULL DEFAULT 'unknown',
    cause_skill TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    finalized INTEGER NOT NULL DEFAULT 0,
    first_week TEXT,
    last_seen_week TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    rejected_at REAL,
    rejected_week TEXT,
    reject_reason TEXT,
    facts_json TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    install_key TEXT NOT NULL,
    profile TEXT NOT NULL,
    week_start TEXT NOT NULL,
    week_end TEXT NOT NULL,
    generated_at REAL NOT NULL,
    payload_json TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    coverage REAL,
    complete INTEGER NOT NULL DEFAULT 0,
    delivery_claimed_at REAL,
    delivery_state TEXT,
    UNIQUE(install_key, profile, week_start)
);
CREATE TABLE IF NOT EXISTS proposal_weeks (
    proposal_code TEXT NOT NULL,
    week_start TEXT NOT NULL,
    observations INTEGER NOT NULL,
    sessions INTEGER NOT NULL,
    attempts INTEGER,
    failures INTEGER,
    facts_json TEXT,
    recorded_at REAL NOT NULL,
    PRIMARY KEY (proposal_code, week_start)
);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_code TEXT UNIQUE,
    proposal_code TEXT NOT NULL,
    week_start TEXT NOT NULL,
    session_id TEXT,
    message_id INTEGER,
    event_id TEXT,
    event_time REAL,
    tool TEXT,
    err_class TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS pending_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_code TEXT NOT NULL,
    skill TEXT NOT NULL,
    hermes_id TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued',
    patch_hash TEXT,
    created_at REAL NOT NULL,
    note TEXT
);
"""


class Store:
    def __init__(self, profile_home: Path):
        self.home = Path(profile_home)
        self.dir = self.home / "evolve"
        self.path = self.dir / "evolve.sqlite3"

    def exists(self) -> bool:
        return self.path.exists()

    def connect(self, create: bool = True) -> sqlite3.Connection:
        if not create and not self.path.exists():
            raise EvolveError("база evolve ещё не создана")
        if create:
            self.dir.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.dir, 0o700)
            except (OSError, NotImplementedError):
                pass
        conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute("PRAGMA foreign_keys=ON")
            if create:
                self._init(conn)
                try:
                    os.chmod(self.path, 0o600)
                except (OSError, NotImplementedError):
                    pass
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def _init(self, conn):
        has = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='proposals'").fetchone()
        if has is None:
            conn.executescript(SCHEMA)
        conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version',?)",
                     (str(SCHEMA_VERSION),))
        conn.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('created_at',?)",
                     (str(time.time()),))


# --------------------------------------------------------------------------
# Отчёт: сохранение, рендер
# --------------------------------------------------------------------------

def _proposal_row(conn, key):
    return conn.execute("SELECT * FROM proposals WHERE key=?", (key,)).fetchone()


def _ensure_proposal(conn, finding, week_iso_str, now_ts, final: bool) -> dict:
    row = _proposal_row(conn, finding["key"])
    if row is None:
        cur = conn.execute(
            "INSERT INTO proposals(key,kind,obj,sig,status,finalized,first_week,last_seen_week,"
            "created_at,updated_at,facts_json) VALUES(?,?,?,?,'open',?,?,?,?,?,?)",
            (finding["key"], finding["kind"], finding["obj"], finding["sig"],
             1 if final else 0, week_iso_str, week_iso_str, now_ts, now_ts,
             json.dumps(finding["facts"], ensure_ascii=False)))
        seq = cur.lastrowid
        code = f"E-{seq:04d}"
        conn.execute("UPDATE proposals SET code=? WHERE seq=?", (code, seq))
    else:
        seq = row["seq"]
        code = row["code"]
        finalized = max(1 if final else 0, row["finalized"])
        conn.execute(
            "UPDATE proposals SET finalized=?, last_seen_week=?, updated_at=?, facts_json=?, "
            "obj=?, sig=?, kind=? WHERE seq=?",
            (finalized, week_iso_str, now_ts, json.dumps(finding["facts"], ensure_ascii=False),
             finding["obj"], finding["sig"], finding["kind"], seq))
    return {"seq": seq, "code": code, "key": finding["key"]}


def _is_hidden_rejected(row, ws_ts: float) -> bool:
    if row["status"] != "rejected" or not row["rejected_week"]:
        return False
    rw = iso_ts(row["rejected_week"])
    # скрыт отчёт за неделю решения и три следующих полных недели (4 недели)
    return rw <= ws_ts < rw + REJECT_HIDE_WEEKS * WEEK


def _store_cases(conn, code, week_date, cases, now_ts):
    for c in cases[:3]:
        cur = conn.execute(
            "INSERT INTO cases(proposal_code,week_start,session_id,message_id,event_id,"
            "event_time,tool,err_class,detail) VALUES(?,?,?,?,?,?,?,?,?)",
            (code, week_date, c.get("session_id"), c.get("message_id"), c.get("event_id"),
             c.get("ts"), c.get("tool"), c.get("err_class"), (c.get("detail") or "")[:200]))
        cid = cur.lastrowid
        conn.execute("UPDATE cases SET case_code=? WHERE id=?", (f"C-{cid:04d}", cid))


def _compute_effects(conn, week_date, ws_ts, res):
    """Оценка эффекта подготовленных правок: повторы на сопоставимые попытки до/после.
    Обновляет facts_json затронутых предложений."""
    rows = conn.execute(
        "SELECT p.code, p.facts_json, pe.created_at AS edit_ts FROM proposals p "
        "JOIN pending_edits pe ON pe.proposal_code = p.code AND pe.status='queued' "
        "WHERE p.kind='failure' ORDER BY p.code, pe.id").fetchall()
    seen = set()
    for r in rows:
        code = r["code"]
        if code in seen:
            continue
        seen.add(code)
        fix_ws = week_iso(float(r["edit_ts"]))
        if week_date <= fix_ws:
            continue
        facts = _parse_json(r["facts_json"]) or {}
        tool, cls = facts.get("tool"), facts.get("err_class")
        if not tool or not cls:
            continue
        attempts = res["tool_stats"].get(tool, {}).get("attempts", 0)
        if attempts == 0:
            facts["effect"] = "нет данных для оценки (сопоставимых попыток после правки нет)"
        else:
            fails = sum(1 for c in res.get("_calls", [])
                        if c["name"] == tool and c["outcome"] == "error" and c["err_class"] == cls)
            prev = conn.execute(
                "SELECT attempts, failures FROM proposal_weeks WHERE proposal_code=? AND week_start=?",
                (code, fix_ws)).fetchone()
            if prev and prev["attempts"]:
                facts["effect"] = (
                    f"повторов {fails} из {attempts} попыток {tool} "
                    f"(на неделе правки: {prev['failures']} из {prev['attempts']})")
            else:
                facts["effect"] = (
                    f"повторов {fails} из {attempts} попыток {tool}; данных до правки нет")
        conn.execute("UPDATE proposals SET facts_json=? WHERE code=?",
                     (json.dumps(facts, ensure_ascii=False), code))


def _render_summary(profile_name, device, ws, we, res, shown, hidden_rejected, limitations):
    m = res["metrics"]
    if m["calls_total"] == 0 and m["queries"] == 0 and m["sessions"] == 0:
        return "За неделю нет активности."
    lines = []
    head = f"{profile_name} · {device} · {fmt_period(ws, we)} · МСК"
    if limitations:
        head += " · данные неполные"
    lines.append(head)
    lines.append(f"Сессий {m['sessions']} · запросов {m['queries']} · завершённых задач н/д")
    canc = m["cancelled"] + m["denied"]
    canc_label = "отменён/отказ" if m["denied"] else "отменён"
    lines.append(f"Вызовов {m['calls_total']} · успешно {m['success']} · ошибок {m['error']} · "
                 f"{canc_label} {canc} · без статуса {m['unknown']}")
    err_rate = fmt_pct(m["error_rate"])
    if m["error_rate"] is not None:
        err_rate += f" ({m['error']}/{m['known']})"
    cov = fmt_pct(m["coverage"])
    if m["coverage"] is not None:
        cov += f" ({m['known']}/{m['calls_total']})"
    lines.append(f"Доля ошибок {err_rate} · покрытие {cov}")
    lines.append(f"Возможных исправлений {m['corrections']} · повторяющихся сценариев {m['automation']}")
    if shown:
        lines.append("")
        for f, code in shown:
            lines.append(f"{code} · {_summary_line(f)}")
            lines.append(f["next_step"])
    elif hidden_rejected:
        lines.append("")
        lines.append("Открытых предложений нет (отклонённые скрыты на 4 недели, доступны по ID).")
    else:
        lines.append("")
        lines.append("Оснований для предложений нет.")
    lines.append("")
    for f, code in shown[:1]:
        lines.append(f"/evolve show {code}")
    lines.append("Изменений не внесено.")
    text = "\n".join(lines)
    if len(text) > MAX_SUMMARY:
        text = text[:MAX_SUMMARY - 1].rstrip() + "…"
    return text


def _summary_line(f):
    if f["kind"] == "failure":
        return (f"{f['facts']['tool']} · {f['facts']['error_label']}: "
                f"{f['facts']['occurrences']} в {f['facts']['sessions']} сессиях")
    if f["kind"] == "correction":
        return (f"возможная коррекция ({f['facts']['label']}) · предположение: "
                f"{f['facts']['occurrences']} в {f['facts']['sessions']} сессиях")
    if f["kind"] == "automation":
        return (f"автоматизация · {' → '.join(f['facts']['triple'])} · "
                f"в {f['facts']['sessions']} сессиях")
    if f["kind"] == "duplicate_skills":
        return (f"дубль навыка · {', '.join(f['facts']['names'])} · "
                f"{f['facts']['basis_label']}")
    return f["kind"]


def _prune(conn, current_week_ts: float, now_ts: float):
    cutoff = current_week_ts - RETENTION_WEEKS * WEEK
    cutoff_date = week_iso(cutoff)
    conn.execute("DELETE FROM reports WHERE week_start < ?", (cutoff_date,))
    conn.execute("DELETE FROM cases WHERE week_start < ?", (cutoff_date,))
    conn.execute("DELETE FROM proposal_weeks WHERE week_start < ?", (cutoff_date,))


def _persist_final(conn, profile_home, res, ws, we, now_ts, thresholds_used) -> dict:
    profile = detect_profile_name(profile_home)
    ikey = install_key(profile_home)
    ws_date = week_iso(ws)
    we_date = week_iso(we)
    # существующий отчёт?
    row = conn.execute(
        "SELECT * FROM reports WHERE install_key=? AND profile=? AND week_start=?",
        (ikey, profile, ws_date)).fetchone()
    if row is not None:
        return {"existing": True, "summary": row["summary_text"], "row": row}

    findings = res["findings"]

    def record_week(f, code):
        conn.execute(
            "INSERT OR REPLACE INTO proposal_weeks(proposal_code,week_start,observations,sessions,"
            "attempts,failures,facts_json,recorded_at) VALUES(?,?,?,?,?,?,?,?)",
            (code, ws_date, f["occurrences"], f["sessions"],
             f.get("attempts"), f.get("failures"),
             json.dumps(f["facts"], ensure_ascii=False), now_ts))
        conn.execute("DELETE FROM cases WHERE proposal_code=? AND week_start=?",
                     (code, ws_date))
        _store_cases(conn, code, ws_date, f.get("cases") or [], now_ts)

    # 1) отклонённые, скрытые на этой неделе: обновляем статистику, но не показываем
    hidden_rejected = 0
    hidden_keys = set()
    for f in findings:
        prow = _proposal_row(conn, f["key"])
        if prow is not None and _is_hidden_rejected(prow, ws):
            hidden_keys.add(f["key"])
            hidden_rejected += 1
            p = _ensure_proposal(conn, f, ws_date, now_ts, final=True)
            record_week(f, p["code"])

    # 2) показываем до N предложений; новые ID получают только показанные
    max_show = thresholds_used["max_proposals_shown"]
    visible = [f for f in findings if f["key"] not in hidden_keys]
    selected = visible[:max_show]
    shown = []
    for f in selected:
        p = _ensure_proposal(conn, f, ws_date, now_ts, final=True)
        record_week(f, p["code"])
        shown.append((f, p["code"]))

    # 3) уже существующие предложения вне показа обновляют только статистику
    selected_keys = {f["key"] for f in selected}
    for f in findings:
        if f["key"] in selected_keys or f["key"] in hidden_keys:
            continue
        prow = _proposal_row(conn, f["key"])
        if prow is not None:
            record_week(f, prow["code"])

    _compute_effects(conn, ws_date, ws, res)

    device = detect_os_name()
    summary = _render_summary(profile, device, ws, we, res, shown, hidden_rejected,
                              res["limitations"])
    m = res["metrics"]
    payload = {
        "version": 1, "profile": profile, "device": device,
        "week_start": ws_date, "week_end": we_date, "generated_at": now_ts,
        "mode": "final", "metrics": m, "limitations": res["limitations"],
        "tool_stats": res["tool_stats"], "class_stats": res["class_stats"],
        "proposals": [{"code": code, "kind": f["kind"], "line": _summary_line(f),
                       "next_step": f["next_step"]} for f, code in shown],
        "shown": [code for _, code in shown],
        "hidden_rejected": hidden_rejected,
        "summary": summary,
    }
    complete = 1 if (not res["limitations"] and (m["coverage"] in (100.0, None))) else 0
    conn.execute(
        "INSERT INTO reports(install_key,profile,week_start,week_end,generated_at,payload_json,"
        "summary_text,coverage,complete) VALUES(?,?,?,?,?,?,?,?,?)",
        (ikey, profile, ws_date, we_date, now_ts, json.dumps(payload, ensure_ascii=False),
         summary, m["coverage"], complete))
    _prune(conn, ws, now_ts)
    return {"existing": False, "summary": summary, "payload": payload}


# --------------------------------------------------------------------------
# Сборка анализа
# --------------------------------------------------------------------------

def run_analysis(profile_home: Path, ws: float, we: float, now_ts: float) -> dict:
    profile_name = detect_profile_name(profile_home)
    state_db = profile_home / "state.db"
    adapter = StateAdapter(state_db, profile_name)
    ctx = adapter.load(ws, we, now_ts)
    skills_cfg = read_skills_config(profile_home)
    skills_info = discover_skills(profile_home, skills_cfg)
    thresholds = load_thresholds(profile_home)
    res = analyze(ctx, ws, we, skills_info, thresholds)
    res["thresholds"] = thresholds
    res["skills_cfg"] = skills_cfg
    res["skills_info"] = skills_info
    res["ctx"] = ctx
    res["_calls"] = ctx["calls"]
    return res


def cmd_manual_report(profile_home: Path, now_ts: float) -> int:
    ws = week_start_for(now_ts) - WEEK
    we = ws + WEEK
    res = run_analysis(profile_home, ws, we, now_ts)
    store = Store(profile_home)
    conn = store.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            out = _persist_final(conn, profile_home, res, ws, we, now_ts, res["thresholds"])
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    print(out["summary"])
    return 0


def cmd_scheduled(profile_home: Path, now_ts: float) -> int:
    """Плановая выдача: считает при отсутствии отчёта, выдаёт текст ровно один раз."""
    ws = week_start_for(now_ts) - WEEK
    we = ws + WEEK
    profile = detect_profile_name(profile_home)
    ikey = install_key(profile_home)
    ws_date = week_iso(ws)
    store = Store(profile_home)
    # Если отчёт уже есть и выдан — молчим, не читая state.db
    pre_summary = None
    if store.exists():
        conn = store.connect(create=False)
        try:
            row = conn.execute(
                "SELECT summary_text, delivery_claimed_at FROM reports "
                "WHERE install_key=? AND profile=? AND week_start=?",
                (ikey, profile, ws_date)).fetchone()
            if row is not None:
                if row["delivery_claimed_at"] is None:
                    pre_summary = row["summary_text"]
                else:
                    return 0
        finally:
            conn.close()

    res = None
    if pre_summary is None:
        res = run_analysis(profile_home, ws, we, now_ts)

    conn = store.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            out = _persist_final(conn, profile_home, res, ws, we, now_ts,
                                 res["thresholds"] if res else THRESHOLDS) if res else None
            if out and out.get("existing"):
                summary = out["summary"]
            elif out:
                summary = out["summary"]
            else:
                row = conn.execute(
                    "SELECT summary_text FROM reports WHERE install_key=? AND profile=? AND week_start=?",
                    (ikey, profile, ws_date)).fetchone()
                summary = row["summary_text"] if row else ""
            cur = conn.execute(
                "UPDATE reports SET delivery_claimed_at=?, delivery_state='claimed' "
                "WHERE install_key=? AND profile=? AND week_start=? AND delivery_claimed_at IS NULL",
                (now_ts, ikey, profile, ws_date))
            claimed = cur.rowcount == 1
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    if claimed and summary:
        print(summary)
    return 0


def cmd_now(profile_home: Path, now_ts: float) -> int:
    ws = week_start_for(now_ts)
    we = now_ts
    res = run_analysis(profile_home, ws, we, now_ts)
    store = Store(profile_home)
    conn = store.connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            visible, hidden = [], 0
            for f in res["findings"]:
                prow = _proposal_row(conn, f["key"])
                if prow is not None and _is_hidden_rejected(prow, ws):
                    hidden += 1
                    continue
                visible.append(f)
            shown = []
            for f in visible[:res["thresholds"]["max_proposals_shown"]]:
                p = _ensure_proposal(conn, f, week_iso(ws), now_ts, final=False)
                shown.append((f, p["code"]))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    text = _render_summary(detect_profile_name(profile_home), detect_os_name(), ws, we,
                           res, shown, hidden, res["limitations"])
    head = "Предварительный отчёт (не заменяет итоговый, уведомлений не отправляет):"
    print(head)
    print(text)
    return 0


def cmd_history(profile_home: Path, now_ts: float) -> int:
    store = Store(profile_home)
    profile = detect_profile_name(profile_home)
    ikey = install_key(profile_home)
    if not store.exists():
        print("Отчётов ещё нет.")
        return 0
    conn = store.connect(create=False)
    try:
        this_ws = week_start_for(now_ts)
        rows = conn.execute(
            "SELECT * FROM reports WHERE install_key=? AND profile=? ORDER BY week_start DESC LIMIT 8",
            (ikey, profile)).fetchall()
        if not rows:
            print("Отчётов ещё нет.")
            return 0
        lines = [f"История · профиль {profile} · последние завершённые недели"]
        for r in rows:
            ws = iso_ts(r["week_start"])
            we = iso_ts(r["week_start"]) + WEEK
            payload = _parse_json(r["payload_json"]) or {}
            lims = payload.get("limitations") or []
            cov = r["coverage"]
            if r["complete"] and not lims:
                data_note = "данные полные"
            else:
                data_note = "данные частичные" + (f" (покрытие {fmt_pct(cov)})" if cov is not None else "")
            open_cnt = conn.execute(
                "SELECT COUNT(DISTINCT pw.proposal_code) FROM proposal_weeks pw "
                "JOIN proposals p ON p.code = pw.proposal_code "
                "WHERE pw.week_start=? AND p.status='open'", (r["week_start"],)).fetchone()[0]
            lines.append(f"{fmt_period(ws, we)} · {data_note} · открытых предложений {open_cnt}")
        lines.append("Недостающие недели не заполняются.")
        print("\n".join(lines))
        return 0
    finally:
        conn.close()


def _find_proposal(conn, code: str):
    code = (code or "").strip().upper()
    if not re.match(r"^E-\d{4,}$", code):
        return None
    return conn.execute("SELECT * FROM proposals WHERE code=?", (code,)).fetchone()


def _source_exists(profile_home: Path, session_id, message_id) -> bool:
    if not session_id or not message_id:
        return True
    if hasattr(message_id, "row"):  # на всякий случай
        pass
    state_db = profile_home / "state.db"
    if not state_db.exists():
        return False
    try:
        conn = sqlite3.connect(state_db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return False
    try:
        conn.execute("PRAGMA query_only=ON")
        row = conn.execute(
            "SELECT 1 FROM messages WHERE id=? AND session_id=?",
            (message_id, session_id)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False
    finally:
        conn.close()


STATUS_LABELS = {"open": "открыто", "rejected": "отклонено"}


def cmd_show(profile_home: Path, code: str, now_ts: float) -> int:
    store = Store(profile_home)
    if not store.exists():
        print("Предложение не найдено. Подсказка: /evolve — список команд.")
        return 2
    conn = store.connect(create=False)
    try:
        row = _find_proposal(conn, code)
        if row is None:
            print("Чужой или неизвестный ID. Подсказка: /evolve — список команд.")
            return 2
        facts = _parse_json(row["facts_json"]) or {}
        code = row["code"]
        status = STATUS_LABELS.get(row["status"], row["status"])
        if not row["finalized"]:
            status += " (предварительно, не в итоговой статистике)"
        lines = [f"{code} · {KIND_LABELS.get(row['kind'], row['kind'])} · статус: {status}"]
        weeks = conn.execute(
            "SELECT week_start FROM proposal_weeks WHERE proposal_code=? ORDER BY week_start",
            (code,)).fetchall()
        first = weeks[0]["week_start"] if weeks else (row["first_week"] or "н/д")
        last = weeks[-1]["week_start"] if weeks else (row["last_seen_week"] or "н/д")
        if re.match(r"^\d{4}-\d{2}-\d{2}$", first or ""):
            fp = fmt_period(iso_ts(first), iso_ts(first) + WEEK)
        else:
            fp = first
        if re.match(r"^\d{4}-\d{2}-\d{2}$", last or ""):
            lp = fmt_period(iso_ts(last), iso_ts(last) + WEEK)
        else:
            lp = last
        lines.append(f"Период: впервые {fp}; последний раз {lp}")
        lines.append(f"Наблюдение: {facts.get('observations_text') or _facts_obs_from_facts(facts, row)}")
        crit = _criterion_for(row, facts)
        lines.append(f"Критерий: {crit}")
        lines.append("Факты:")
        for fl in _facts_lines(row, facts):
            lines.append(f"  - {fl}")
        lines.append(f"Динамика: {_dynamics_text(conn, code)}")
        lines.append(f"Гипотеза: {facts.get('hypothesis') or 'Причина пока неизвестна.'}")
        lines.append(f"Возможная причина: {_cause_text(row, facts)}")
        lines.append(f"Предлагаемая правка / следующий шаг: {_next_step_for(row, facts)}")
        lines.append(f"Проверка результата: {crit}")
        if facts.get("soul_note"):
            lines.append(f"Общее правило: {facts['soul_note']}")
        if facts.get("effect"):
            lines.append(f"Эффект правки: {facts['effect']}")
        edits = conn.execute(
            "SELECT hermes_id, status FROM pending_edits WHERE proposal_code=? ORDER BY id",
            (code,)).fetchall()
        for e in edits:
            lines.append(f"Правка в очереди Hermes: {e['hermes_id']} ({e['status']})")
        if row["status"] == "rejected":
            lines.append(f"Решение: отклонено {row['rejected_week'] or ''}"
                         + (f"; причина: {row['reject_reason']}" if row["reject_reason"] else ""))
        cases = conn.execute(
            "SELECT * FROM cases WHERE proposal_code=? ORDER BY id DESC LIMIT 3", (code,)).fetchall()
        if cases:
            lines.append("Случаи (локальные ссылки):")
            for c in reversed(cases):
                if c["event_time"]:
                    when = fmt_ts(c["event_time"])
                else:
                    when = "—"
                tool_part = f" · {c['tool']}" if c["tool"] else ""
                cls_part = f" · {c['err_class']}" if c["err_class"] else ""
                detail = f" · {c['detail']}" if c["detail"] else ""
                if c["session_id"] and c["message_id"]:
                    state = "первоисточник на месте" if _source_exists(
                        profile_home, c["session_id"], c["message_id"]) else "первоисточник удалён"
                else:
                    state = "файл навыка"
                lines.append(f"  {c['case_code']} · {when}{tool_part}{cls_part}{detail} · {state}")
        else:
            lines.append("Случаи: сохранённых примеров нет.")
        print("\n".join(lines))
        return 0
    finally:
        conn.close()


def _facts_obs_from_facts(facts, row):
    if row["kind"] == "failure":
        return (f"{facts.get('tool')} · {facts.get('error_label')}: "
                f"{facts.get('occurrences')} в {facts.get('sessions')} сессиях")
    if row["kind"] == "correction":
        return (f"возможная коррекция ({facts.get('label')}): "
                f"{facts.get('occurrences')} в {facts.get('sessions')} сессиях")
    if row["kind"] == "automation":
        return f"последовательность {' → '.join(facts.get('triple') or [])}: {facts.get('sessions')} сессий"
    if row["kind"] == "duplicate_skills":
        return f"навыки {', '.join(facts.get('names') or [])}: {facts.get('basis_label')}"
    return "н/д"


def _facts_lines(row, facts):
    out = []
    if row["kind"] == "failure":
        out.append(f"инструмент: {facts.get('tool')} · класс: {facts.get('error_label')} ({facts.get('err_class')})")
        out.append(f"случаев: {facts.get('occurrences')} · сессий: {facts.get('sessions')}")
    elif row["kind"] == "correction":
        out.append(f"категория: {facts.get('label')} · случаев: {facts.get('occurrences')} · сессий: {facts.get('sessions')}")
        out.append("пометка: предположение по фразе владельца, вина агента не установлена")
    elif row["kind"] == "automation":
        out.append("инструменты: " + " → ".join(facts.get("triple") or []))
        out.append(f"запросов: {facts.get('turns')} · сессий: {facts.get('sessions')}")
        if facts.get("matched_skills"):
            out.append("похожие навыки: " + ", ".join(facts["matched_skills"]))
    elif row["kind"] == "duplicate_skills":
        out.append(f"основание: {facts.get('basis_label')}")
        out.append("файлы: " + "; ".join(facts.get("paths") or []))
    if facts.get("linked_skills"):
        out.append("связанные навыки: " + ", ".join(facts["linked_skills"]))
    out.append("навык: " + (facts.get("skill_text") or "навык не определён"))
    return out


def _criterion_for(row, facts):
    return facts.get("criterion") or {
        "failure": "тест воспроизводит сбой до правки и проходит после неё",
        "correction": "после правки признаки коррекции этого типа не повторяются в двух и более сессиях за неделю",
        "automation": "повтор сценария подтверждён на примере: до правки шаг вручную, после — одним вызовом",
        "duplicate_skills": "остаётся одна копия навыка либо описания явно разведены",
    }.get(row["kind"], "критерий не определён")


def _dynamics_text(conn, code):
    rows = conn.execute(
        "SELECT week_start, observations, sessions FROM proposal_weeks "
        "WHERE proposal_code=? ORDER BY week_start", (code,)).fetchall()
    if not rows:
        return "данных за завершённые недели пока нет"
    parts = [f"{r['week_start']}: случаев {r['observations']}, сессий {r['sessions']}"
             for r in rows[-6:]]
    return "; ".join(parts)


def _cause_text(row, facts):
    if row["cause"] == "confirmed":
        return facts.get("cause_text") or "причина подтверждена"
    return "Причина пока неизвестна."


def _next_step_for(row, facts):
    return facts.get("next_step") or "Проверить примеры и подтвердить причину вручную."


# --------------------------------------------------------------------------
# prepare / reject
# --------------------------------------------------------------------------

def _skill_by_name(skills_info, name):
    for sk in skills_info.get("skills") or []:
        if sk["name"] == name:
            return sk
    return None


def _build_patch(profile_home: Path, skill: dict, f: dict):
    """Минимальная правка одного навыка + тест. Возвращает (diff_text, ops, test_name, test_content, patch_hash)."""
    skill_file = Path(skill["skill_dir"]) / "SKILL.md"
    try:
        old = skill_file.read_text(encoding="utf-8")
    except OSError:
        raise EvolveError("файл целевого навыка недоступен для чтения")
    cls = f["facts"].get("err_class") or "unknown"
    tool = f["facts"].get("tool") or "инструмент"
    marker = f"<!-- evolve-guard: {cls} -->"
    if marker in old:
        raise EvolveError("правка уже есть в навыке; требуется ручная проверка")
    section = (
        f"\n\n## Проверка перед вызовом `{tool}`\n\n"
        f"- Условие-предохранитель для класса сбоя «{error_label(cls)}» ({cls}).\n"
        f"- Перед вызовом убедиться, что причина из карточки {f['code']} исключена.\n"
        f"- Тест: `python3 scripts/test_evolve_{cls}.py` (падает до правки, проходит после).\n"
        f"{marker}\n"
    )
    new = old.rstrip("\n") + section
    diff = "".join(difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True),
        fromfile="a/SKILL.md", tofile="b/SKILL.md"))
    test_name = f"scripts/test_evolve_{cls}.py"
    test_content = (
        "#!/usr/bin/env python3\n"
        f"# Регрессионный тест для {f['code']} ({tool}, {cls}).\n"
        "from pathlib import Path\n\n"
        "SKILL = Path(__file__).resolve().parent.parent / 'SKILL.md'\n\n"
        "def test_guard_present():\n"
        f"    assert '{marker}' in SKILL.read_text(encoding='utf-8'), \\\n"
        f"        'в навыке нет предохранителя для класса {cls}'\n\n"
        "if __name__ == '__main__':\n"
        "    test_guard_present()\n"
        "    print('ok')\n"
    )
    tail = old.rstrip("\n")
    anchor = tail[-120:] if len(tail) > 120 else tail
    ops = [
        {"action": "patch", "skill": skill["name"], "file_path": "SKILL.md",
         "old_string": anchor, "new_string": anchor + section},
        {"action": "write_file", "skill": skill["name"], "file_path": test_name,
         "file_content": test_content},
    ]
    patch_hash = hashlib.sha1((diff + test_content).encode("utf-8")).hexdigest()[:12]
    return diff, ops, test_name, test_content, patch_hash


def _record_pending(conn, code, skill, hermes_id, patch_hash, now_ts):
    existing = conn.execute(
        "SELECT * FROM pending_edits WHERE proposal_code=? AND status='queued' ORDER BY id",
        (code,)).fetchall()
    if existing:
        return existing[0], True
    try:
        conn.execute(
            "INSERT INTO pending_edits(proposal_code,skill,hermes_id,status,patch_hash,created_at) "
            "VALUES(?,?,?,'queued',?,?)",
            (code, skill, hermes_id, patch_hash, now_ts))
    except sqlite3.IntegrityError:
        row = conn.execute("SELECT * FROM pending_edits WHERE hermes_id=?", (hermes_id,)).fetchone()
        return row, True
    row = conn.execute("SELECT * FROM pending_edits WHERE hermes_id=?", (hermes_id,)).fetchone()
    return row, False


def prepare_change(profile_home: Path, code: str, now_ts: float,
                   approval_enabled, adapter=None, record_pending_id=None) -> tuple:
    """Готовит изменение. adapter(ops, skill) -> hermes_id (или исключение при блокировке).
    Возвращает (exit_code, text)."""
    store = Store(profile_home)
    if not store.exists():
        return 2, "Предложение не найдено. Подсказка: /evolve — список команд."
    conn = store.connect(create=False)
    try:
        row = _find_proposal(conn, code)
        if row is None:
            return 2, "Чужой или неизвестный ID. Подсказка: /evolve — список команд."
        code = row["code"]
        facts = _parse_json(row["facts_json"]) or {}
        facts["code"] = code

        # уже подготовленная правка
        existing = conn.execute(
            "SELECT * FROM pending_edits WHERE proposal_code=? AND status='queued' ORDER BY id",
            (code,)).fetchall()
        if existing:
            hid = existing[0]["hermes_id"]
            return 0, (f"{code}: правка уже подготовлена (ID очереди Hermes {hid}).\n"
                       f"/skills diff {hid}\n/skills approve {hid}\n/skills reject {hid}\n"
                       "Постановка в очередь не означает применения.")

        policy = facts.get("prepare_policy")
        if policy in ("diagnostic", "discussion") or row["cause"] != "confirmed" or not row["cause_skill"]:
            plan = _diagnostic_plan(row, facts)
            if record_pending_id:
                return 2, "Нет подтверждённой правки для сохранения ID очереди.\n" + plan
            return 0, plan

        skill = _skill_by_name(profile_home_obj(profile_home), row["cause_skill"])
        if skill is None:
            return 0, (f"{code}: целевой навык «{row['cause_skill']}» не найден в каталоге навыков.\n"
                       "Подготовка правки невозможна; нужен ручной разбор.")
        # навык должен быть актуален (файл читается заново)
        try:
            diff, ops, test_name, test_content, patch_hash = _build_patch(profile_home, skill, _finding_for_patch(facts))
        except EvolveError as exc:
            return 0, f"{code}: {exc}"
        head = (f"{code}: минимальная правка навыка «{skill['name']}»\n"
                f"Файл: {skill['root_label']}/{skill['rel_path']}/SKILL.md\n"
                f"Тест: {test_name}\n\n--- diff ---\n{diff}\n--- тест ---\n{test_content}\n")

        if not approval_enabled:
            return 0, head + ("skills.write_approval выключено или неизвестно: "
                              "запись не выполнялась, показан только текстовый diff.")

        if record_pending_id:
            pend, dup = _record_pending(conn, code, skill["name"], record_pending_id,
                                        patch_hash, now_ts)
            conn.execute("UPDATE proposals SET cause='confirmed' WHERE code=?", (code,))
            return 0, (f"{code}: ID очереди Hermes {pend['hermes_id']} сохранён"
                       + (" (уже был записан)" if dup else "")
                       + f".\n/skills diff {pend['hermes_id']}\n/skills approve {pend['hermes_id']}\n"
                         f"/skills reject {pend['hermes_id']}\nПостановка в очередь не означает применения.")

        if adapter is not None:
            try:
                hermes_id = adapter(ops, skill)
            except Exception as exc:
                return 0, head + (f"Запись через skill_manage заблокирована: {type(exc).__name__}. "
                                  "Обход не выполняется; правка не поставлена.")
            if not hermes_id:
                return 0, head + "skill_manage не вернул ID очереди; правка не поставлена."
            pend, dup = _record_pending(conn, code, skill["name"], str(hermes_id),
                                        patch_hash, now_ts)
            return 0, head + (f"В очереди Hermes: {pend['hermes_id']}\n"
                              f"/skills diff {pend['hermes_id']}\n/skills approve {pend['hermes_id']}\n"
                              f"/skills reject {pend['hermes_id']}\nПостановка в очередь не означает применения."
                              + (" (ID уже был записан)" if dup else ""))

        # штатный путь из чата: агент вызывает skill_manage сам
        return 0, head + (
            "STAGE_VIA_SKILL_MANAGE:\n"
            + json.dumps({"skill": skill["name"], "operations": ops}, ensure_ascii=False)
            + f"\nПосле вызова skill_manage сохраните ID: /evolve prepare {code} --record-pending <pending_id>"
        )
    finally:
        conn.close()


def profile_home_obj(profile_home: Path) -> dict:
    cfg = read_skills_config(profile_home)
    return discover_skills(profile_home, cfg)


def _finding_for_patch(facts: dict) -> dict:
    return {"code": facts.get("code"), "facts": facts}


def _diagnostic_plan(row, facts) -> str:
    code = row["code"]
    lines = [f"{code} · {KIND_LABELS.get(row['kind'], row['kind'])} — правка не готовится автоматически."]
    if facts.get("soul_note"):
        lines.append(facts["soul_note"])
    if row["cause"] != "confirmed":
        lines.append(f"Возможная причина: {_cause_text(row, facts)}")
        lines.append("План диагностики:")
        if row["kind"] == "failure":
            lines.append(f"1. Открыть до трёх примеров: /evolve show {code}")
            lines.append(f"2. {facts.get('next_step') or 'Проверить примеры.'}")
            lines.append("3. Сформулировать проверяемую причину и только затем запросить правку снова.")
        elif row["kind"] == "correction":
            lines.append(f"1. Открыть примеры: /evolve show {code}")
            lines.append("2. Разобрать, что именно было упущено; по одной фразе правка не готовится.")
            lines.append("3. Подтвердить причину вручную и обсудить изменение поведения (в т.ч. SOUL.md).")
        elif row["kind"] == "automation":
            lines.append(f"1. Открыть примеры: /evolve show {code}")
            lines.append("2. Уточнить цель сценария на конкретном примере; совпадение инструментов не доказывает тождество задач.")
            lines.append("3. Проверить существующие навыки и пример теста до создания нового навыка.")
        elif row["kind"] == "duplicate_skills":
            lines.append(f"1. Сравнить файлы: /evolve show {code}")
            lines.append("2. Решение об объединении или разделении принимает владелец; автоматически не меняется.")
        else:
            lines.append("1. Проверить факты по /evolve show " + code)
    else:
        lines.append("Причина подтверждена, но подготовка правки недоступна для этого типа.")
    lines.append(f"Критерий проверки: {_criterion_for(row, facts)}")
    lines.append("Изменений не внесено.")
    return "\n".join(lines)


def cmd_reject(profile_home: Path, code: str, reason: str, now_ts: float) -> int:
    store = Store(profile_home)
    if not store.exists():
        print("Предложение не найдено. Подсказка: /evolve — список команд.")
        return 2
    conn = store.connect(create=False)
    try:
        row = _find_proposal(conn, code)
        if row is None:
            print("Чужой или неизвестный ID. Подсказка: /evolve — список команд.")
            return 2
        code = row["code"]
        reason_clean = re.sub(r"\s+", " ", (reason or "").strip())[:200]
        now_week = week_iso(now_ts)
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "UPDATE proposals SET status='rejected', rejected_at=?, rejected_week=?, "
                "reject_reason=?, updated_at=? WHERE code=?",
                (now_ts, now_week, reason_clean or None, now_ts, code))
            edits = conn.execute(
                "SELECT hermes_id FROM pending_edits WHERE proposal_code=? AND status='queued'",
                (code,)).fetchall()
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        print(f"{code} отклонено. Наблюдения сохранены.")
        if edits:
            ids = ", ".join(e["hermes_id"] for e in edits)
            print(f"В очереди Hermes есть подготовленная правка: {ids}.")
            print(f"Локальное решение не снимает её: выполните /skills reject {ids} и проверьте результат.")
            print("Пока правка в очереди, она остаётся в очереди Hermes.")
        print("Предложение скрыто из сводок на 4 полные недели и остаётся доступным по ID.")
        return 0
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Usage
# --------------------------------------------------------------------------

USAGE = """Команды /evolve:
  /evolve                       отчёт за последнюю завершённую неделю
  /evolve now                   предварительный отчёт с начала недели
  /evolve history               последние завершённые недели
  /evolve show E-0042           карточка проблемы
  /evolve prepare E-0042        подготовить правку (без применения)
  /evolve reject E-0042 прич.   отклонить предложение
  /evolve test                  самопроверка на искусственных данных"""


def _run_tests() -> int:
    import importlib.util
    here = Path(__file__).resolve().parent
    test_file = here / "evolve_tests.py"
    if not test_file.exists():
        print("evolve: тесты не найдены рядом со скриптом (evolve_tests.py).")
        return 2
    spec = importlib.util.spec_from_file_location("evolve_tests", test_file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["evolve_tests"] = mod
    spec.loader.exec_module(mod)
    return mod.run_cli_tests()


def main(argv=None, now_ts=None, profile_home=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    explicit_home = profile_home
    explicit_now = now_ts
    rest = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--profile-home" and i + 1 < len(argv):
            explicit_home = argv[i + 1]
            i += 2
        elif a.startswith("--profile-home="):
            explicit_home = a.split("=", 1)[1]
            i += 1
        elif a == "--now" and i + 1 < len(argv):
            try:
                explicit_now = float(argv[i + 1])
            except ValueError:
                print("evolve: неверное значение --now")
                return 2
            i += 2
        elif a.startswith("--now="):
            try:
                explicit_now = float(a.split("=", 1)[1])
            except ValueError:
                print("evolve: неверное значение --now")
                return 2
            i += 1
        elif a in ("--version", "-V"):
            print(f"evolve {VERSION}")
            return 0
        else:
            rest.append(a)
            i += 1

    home = resolve_profile_home(explicit_home)
    now = float(explicit_now) if explicit_now is not None else time.time()

    try:
        if not rest:
            return cmd_scheduled(home, now)
        cmd = rest[0]
        args = rest[1:]
        if cmd in ("help", "-h", "--help"):
            print(USAGE)
            return 0
        if cmd == "report":
            if args:
                print("Неизвестный аргумент.\n" + USAGE)
                return 2
            return cmd_manual_report(home, now)
        if cmd == "now":
            if args:
                print("Неизвестный аргумент.\n" + USAGE)
                return 2
            return cmd_now(home, now)
        if cmd == "history":
            if args:
                print("Неизвестный аргумент.\n" + USAGE)
                return 2
            return cmd_history(home, now)
        if cmd == "show":
            if len(args) != 1:
                print("Нужен один ID, например: /evolve show E-0042.\n" + USAGE)
                return 2
            return cmd_show(home, args[0], now)
        if cmd == "test":
            if args:
                print("Неизвестный аргумент.\n" + USAGE)
                return 2
            return _run_tests()
        if cmd == "prepare":
            if not args:
                print("Нужен ID, например: /evolve prepare E-0042.\n" + USAGE)
                return 2
            code = args[0]
            rec = None
            extra = args[1:]
            if extra and extra[0] == "--record-pending" and len(extra) >= 2:
                rec = extra[1]
                extra = extra[2:]
            if extra:
                print("Неизвестный аргумент.\n" + USAGE)
                return 2
            cfg = read_skills_config(home)
            approval = cfg.get("write_approval") is True
            rc, text = prepare_change(home, code, now, approval, adapter=None,
                                      record_pending_id=rec)
            print(text)
            return rc
        if cmd == "reject":
            if not args:
                print("Нужен ID, например: /evolve reject E-0042 причина.\n" + USAGE)
                return 2
            code = args[0]
            reason = " ".join(args[1:])
            return cmd_reject(home, code, reason, now)
        print("Неизвестная команда.\n" + USAGE)
        return 2
    except SourceError as exc:
        print(f"evolve: источник недоступен — {exc}. Отчёт не изменён.")
        return 2
    except EvolveError as exc:
        print(f"evolve: {exc}")
        return 2
    except Exception as exc:  # безопасное описание без деталей содержимого
        if os.environ.get("EVOLVE_DEBUG"):
            raise
        print(f"evolve: внутренняя ошибка анализа ({type(exc).__name__}). Отчёт не изменён.")
        return 2


if __name__ == "__main__":
    sys.exit(main())
