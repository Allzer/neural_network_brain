#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Самопроверка evolve на искусственных данных (временные SQLite, без реальной переписки).

Запуск: python3 evolve_weekly.py test  (либо python3 evolve_tests.py)
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import evolve_core as ec  # noqa: E402

# Неделя 14–21 декабря 2026 (МСК)
WS1 = ec.iso_ts("2026-12-14")
WE1 = WS1 + ec.WEEK
WS2 = WS1 + ec.WEEK          # 2026-12-21
WS3 = WS1 + 2 * ec.WEEK      # 2026-12-28
WS4 = WS1 + 3 * ec.WEEK      # 2027-01-04
WS5 = WS1 + 4 * ec.WEEK      # 2027-01-11
WS6 = WS1 + 5 * ec.WEEK      # 2027-01-18
WS7 = WS1 + 6 * ec.WEEK      # 2027-01-25
NOW1 = ec.iso_ts("2026-12-21") + 10 * 3600   # Mon 21.12.2026 10:00 MSK
NOW2 = ec.iso_ts("2026-12-28") + 10 * 3600
NOW3 = ec.iso_ts("2027-01-04") + 10 * 3600
NOW4 = ec.iso_ts("2027-01-11") + 10 * 3600
NOW5 = ec.iso_ts("2027-01-18") + 10 * 3600
NOW6 = ec.iso_ts("2027-01-25") + 10 * 3600

_MISSING = object()

OK_TERM = {"output": "ok", "exit_code": 0, "error": None}
ERR_TERM = {"output": "", "exit_code": 1, "error": "boom"}

STATE_SCHEMA = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, source TEXT, created_source TEXT, chat_type TEXT, chat_id TEXT,
    user_id TEXT, session_key TEXT, parent_session_id TEXT, model_config TEXT,
    profile_name TEXT, started_at REAL, ended_at REAL, title TEXT
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT,
    tool_call_id TEXT, tool_calls TEXT, tool_call_uids TEXT, tool_call_uid TEXT,
    tool_name TEXT, timestamp REAL, active INTEGER DEFAULT 1, compacted INTEGER DEFAULT 0,
    _compressed_summary INTEGER DEFAULT 0, message_uid TEXT, platform_message_id TEXT
);
CREATE TABLE worker_executions (
    execution_id TEXT PRIMARY KEY, session_id TEXT, kind TEXT, status TEXT
);
"""


class Env:
    """Временный профиль + синтетический state.db + config.yaml."""

    def __init__(self, tmp: Path, write_approval: str = "true", extra_external=None):
        self.root = Path(tmp)
        self.home = self.root / "profiles" / "glupi"
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "profile.yaml").write_text("ui_meta: {}\n", encoding="utf-8")
        self.skills_dir = self.home / "skills"
        self.skills_dir.mkdir(exist_ok=True)
        self.write_approval = write_approval
        self.extra_external = extra_external
        self.write_config()
        self.db_path = self.home / "state.db"
        self.db = sqlite3.connect(str(self.db_path))
        self.db.executescript(STATE_SCHEMA)
        self.db.commit()
        self.uid = f"uid:{os.getuid()}" if hasattr(os, "getuid") else "uid:1000"

    def write_config(self):
        ext = [f"    - {self.skills_dir}/"]
        for e in self.extra_external or []:
            ext.append(f"    - {e}")
        cfg = (
            "skills:\n"
            f"  create_dir: {self.skills_dir}/\n"
            f"  write_approval: {self.write_approval}\n"
            "  external_dirs:\n" + "\n".join(ext) + "\n"
            "agent:\n  name: test\n"
        )
        (self.home / "config.yaml").write_text(cfg, encoding="utf-8")

    # --- синтетический state.db -------------------------------------
    def add_session(self, sid, started, source="local", created_source="desktop",
                    chat_type="dm", user_id=None, parent_session_id=None,
                    model_config=None, profile_name="glupi", title="t", chat_id=None):
        self.db.execute(
            "INSERT OR REPLACE INTO sessions(id,source,created_source,chat_type,chat_id,user_id,"
            "session_key,parent_session_id,model_config,profile_name,started_at,title) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, source, created_source, chat_type, chat_id or sid,
             self.uid if user_id is None else user_id, f"key-{sid}", parent_session_id,
             json.dumps(model_config) if model_config is not None else None,
             profile_name, started, title))
        self.db.commit()

    def add_user(self, sid, ts, content, uid=None):
        cur = self.db.execute(
            "INSERT INTO messages(session_id,role,content,timestamp,message_uid) "
            "VALUES(?,?,?,?,?)",
            (sid, "user", content, ts, uid or f"u-{time.time_ns()}-{os.getpid()}"))
        self.db.commit()
        return cur.lastrowid

    def add_user_dup(self, sid, ts, content, message_uid):
        cur = self.db.execute(
            "INSERT INTO messages(session_id,role,content,timestamp,message_uid) "
            "VALUES(?,?,?,?,?)",
            (sid, "user", content, ts, message_uid))
        self.db.commit()
        return cur.lastrowid

    def add_assistant(self, sid, ts, content="ответ"):
        cur = self.db.execute(
            "INSERT INTO messages(session_id,role,content,timestamp,message_uid) "
            "VALUES(?,?,?,?,?)",
            (sid, "assistant", content, ts, f"a-{time.time_ns()}-{os.getpid()}"))
        self.db.commit()
        return cur.lastrowid

    def add_call(self, sid, ts, cid, tool, result=_MISSING, args=None, dup=False):
        tcs = [{"id": cid, "function": {"name": tool,
                                        "arguments": json.dumps(args or {})}}]
        uid_map = {cid: f"cu-{cid}"}
        cur = self.db.execute(
            "INSERT INTO messages(session_id,role,content,tool_calls,tool_call_uids,"
            "timestamp,message_uid) VALUES(?,?,?,?,?,?,?)",
            (sid, "assistant", "", json.dumps(tcs), json.dumps(uid_map), ts, f"a-{cid}"))
        if dup:
            self.db.execute(
                "INSERT INTO messages(session_id,role,content,tool_calls,tool_call_uids,"
                "timestamp,message_uid) VALUES(?,?,?,?,?,?,?)",
                (sid, "assistant", "", json.dumps(tcs), json.dumps(uid_map), ts + 0.001, f"a-{cid}"))
        if result is not _MISSING:
            body = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            self.db.execute(
                "INSERT INTO messages(session_id,role,content,tool_call_id,tool_call_uid,"
                "tool_name,timestamp,message_uid) VALUES(?,?,?,?,?,?,?,?)",
                (sid, "tool", body, cid, f"cu-{cid}", tool, ts + 0.1, f"t-{cid}"))
        self.db.commit()
        return cur.lastrowid

    def commit(self):
        self.db.commit()

    def close(self):
        try:
            self.db.close()
        except Exception:
            pass


def run_cmd(env: Env, args, now=NOW1):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = ec.main(["--profile-home", str(env.home)] + list(args), now_ts=now)
    return rc, out.getvalue()


def evolve_rows(env: Env, sql, params=()):
    p = env.home / "evolve" / "evolve.sqlite3"
    if not p.exists():
        return []
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def payload_for(env: Env, week_start_iso: str):
    rows = evolve_rows(env, "SELECT payload_json FROM reports WHERE week_start=?", (week_start_iso,))
    return json.loads(rows[0]["payload_json"]) if rows else None


def base_env(tmp, write_approval="true", extra_external=None):
    env = Env(tmp, write_approval=write_approval, extra_external=extra_external)
    return env


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="evolve_test_"))
        self.env = None

    def tearDown(self):
        if self.env:
            self.env.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, **kw):
        self.env = base_env(self.tmp, **kw)
        return self.env


# ==========================================================================
# 01 Границы недели
# ==========================================================================

class Test01Boundaries(BaseCase):
    def test_week_edges_and_old_session(self):
        env = self.make()
        old_start = WS1 - 6 * 86400
        env.add_session("s-old", old_start)
        t_sun = ec.iso_ts("2026-12-20") + 23 * 3600 + 59 * 60 + 40
        env.add_user("s-old", t_sun, "воскресный запрос")
        env.add_call("s-old", t_sun + 19, "c-sun", "terminal", OK_TERM)  # 23:59:59
        # следующий понедельник 00:00:00 — уже другая неделя
        env.add_session("s-next", ec.iso_ts("2026-12-21"))
        env.add_call("s-next", ec.iso_ts("2026-12-21"), "c-mon", "terminal", OK_TERM)
        env.add_assistant("s-old", t_sun + 30, "готово")

        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0, out)
        p = payload_for(env, "2026-12-14")
        m = p["metrics"]
        self.assertEqual(m["calls_total"], 1)
        self.assertEqual(m["queries"], 1)
        self.assertEqual(m["sessions"], 1)
        self.assertEqual(m["success"], 1)


# ==========================================================================
# 02 Метрики
# ==========================================================================

class Test02Metrics(BaseCase):
    def _build_metrics_dataset(self, env):
        def ok(): return OK_TERM
        def err(): return {"output": "", "exit_code": 1, "error": "boom"}
        # 4 сессии, 12 запросов, 20 вызовов: 15 успешно, 3 ошибки, 1 отмена, 1 без статуса
        plan = {
            "s1": [4, 8, 6, 1, 1, 0],
            "s2": [3, 5, 4, 1, 0, 0],
            "s3": [3, 4, 3, 1, 0, 0],
            "s4": [2, 3, 2, 0, 0, 1],
        }
        base = WS1 + 3600
        seq = 0
        for sid, (nq, nc, n_succ, n_err, n_canc, n_unk) in plan.items():
            env.add_session(sid, base)
            kinds = ["s"] * n_succ + ["e"] * n_err + ["c"] * n_canc + ["u"] * n_unk
            idx = 0
            for qi in range(nq):
                ts = base + qi * 60 + seq
                env.add_user(sid, ts, f"запрос {qi}")
                env.add_assistant(sid, ts + 1, "принято")
                per_q = 2 if (qi < nc // 2) else (1 if qi < nc else 0)
                for _ in range(per_q):
                    if idx >= len(kinds):
                        break
                    seq += 1
                    cid = f"{sid}-c{idx}"
                    k = kinds[idx]
                    if k == "s":
                        env.add_call(sid, ts + 2 + idx * 0.01, cid, "terminal", ok())
                    elif k == "e":
                        env.add_call(sid, ts + 2 + idx * 0.01, cid, "terminal", err())
                    elif k == "c":
                        env.add_call(sid, ts + 2 + idx * 0.01, cid, "terminal", {"status": "cancelled"})
                    else:
                        env.add_call(sid, ts + 2 + idx * 0.01, cid, "terminal", _MISSING)
                    idx += 1
            # добьём оставшиеся вызовы, если не уместились в запросы
            while idx < len(kinds):
                seq += 1
                cid = f"{sid}-c{idx}"
                k = kinds[idx]
                ts2 = base + 500 + idx
                if k == "s":
                    env.add_call(sid, ts2, cid, "terminal", ok())
                elif k == "e":
                    env.add_call(sid, ts2, cid, "terminal", err())
                elif k == "c":
                    env.add_call(sid, ts2, cid, "terminal", {"status": "cancelled"})
                else:
                    env.add_call(sid, ts2, cid, "terminal", _MISSING)
                idx += 1
        env.commit()

    def test_metrics_match_sample(self):
        env = self.make()
        self._build_metrics_dataset(env)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0, out)
        p = payload_for(env, "2026-12-14")
        m = p["metrics"]
        self.assertEqual(m["sessions"], 4)
        self.assertEqual(m["queries"], 12)
        self.assertEqual(m["calls_total"], 20)
        self.assertEqual(m["success"], 15)
        self.assertEqual(m["error"], 3)
        self.assertEqual(m["cancelled"], 1)
        self.assertEqual(m["unknown"], 1)
        self.assertEqual(m["error_rate"], 16.7)
        self.assertEqual(m["coverage"], 90.0)
        self.assertEqual(m["tasks_completed"], None)
        self.assertIn("16,7% (3/18)", out)
        self.assertIn("90,0% (18/20)", out)
        self.assertIn("завершённых задач н/д", out)
        self.assertLessEqual(len(p["summary"]), 1500)

    def test_metrics_no_known_outcomes_is_na(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "привет")
        env.add_call("s1", WS1 + 210, "c1", "terminal", _MISSING)
        env.add_call("s1", WS1 + 220, "c2", "terminal", "не JSON вовсе")
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        p = payload_for(env, "2026-12-14")
        self.assertIsNone(p["metrics"]["error_rate"])
        self.assertEqual(p["metrics"]["coverage"], 0.0)
        self.assertIn("Доля ошибок н/д", out)

    def test_empty_history(self):
        env = self.make()
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertIn("За неделю нет активности.", out)
        p = payload_for(env, "2026-12-14")
        self.assertEqual(p["metrics"]["calls_total"], 0)


# ==========================================================================
# 03 Дубли сообщений и вызовов
# ==========================================================================

class Test03Duplicates(BaseCase):
    def test_same_id_ignored_new_id_counted(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос", uid="fixed-uid")
        env.add_user_dup("s1", WS1 + 201, "запрос", "fixed-uid")
        env.add_call("s1", WS1 + 300, "call-1", "terminal", OK_TERM, dup=True)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        m = payload_for(env, "2026-12-14")["metrics"]
        self.assertEqual(m["queries"], 1)
        self.assertEqual(m["calls_total"], 1)

    def test_new_call_id_is_new_call(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "call-1", "terminal", OK_TERM)
        # повторный запуск с новым ID в той же сессии — отдельный вызов
        env.add_call("s1", WS1 + 350, "call-2", "terminal", OK_TERM)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        m = payload_for(env, "2026-12-14")["metrics"]
        self.assertEqual(m["calls_total"], 2)


# ==========================================================================
# 04 Статусы
# ==========================================================================

class Test04Statuses(BaseCase):
    def test_status_classification(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        # слово error в тексте при exit_code 0 — успех
        env.add_call("s1", WS1 + 300, "c1", "terminal",
                     {"output": "error: this is just text\n", "exit_code": 0, "error": None})
        # отмена пользователем — не ошибка
        env.add_call("s1", WS1 + 400, "c2", "clarify", {"outcome": "cancelled", "responses": []})
        # нет результата — unknown, не ошибка
        env.add_call("s1", WS1 + 500, "c3", "terminal", _MISSING)
        # отказ подтверждения — отдельная категория
        env.add_call("s1", WS1 + 600, "c4", "terminal",
                     {"status": "blocked", "exit_code": -1, "error": "Command blocked by approval"})
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        m = payload_for(env, "2026-12-14")["metrics"]
        self.assertEqual(m["success"], 1)
        self.assertEqual(m["error"], 0)
        self.assertEqual(m["cancelled"], 1)
        self.assertEqual(m["denied"], 1)
        self.assertEqual(m["unknown"], 1)
        self.assertIn("отменён/отказ 2", out)


# ==========================================================================
# 05 Пороги повторных сбоев
# ==========================================================================

class Test05FailureThresholds(BaseCase):
    def _timeout(self):
        return {"output": "", "exit_code": 124, "error": "timed out"}

    def _perm(self):
        return {"output": "", "exit_code": 1, "error": "permission denied"}

    def test_three_in_one_session_no_proposal(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        for i in range(3):
            env.add_call("s1", WS1 + 300 + i * 10, f"c{i}", "terminal", self._timeout())
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual([x for x in p["proposals"] if x["kind"] == "failure"], [])

    def test_three_in_two_sessions_one_card(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", self._timeout())
        env.add_call("s1", WS1 + 310, "c2", "terminal", self._timeout())
        env.add_session("s2", WS1 + 400)
        env.add_user("s2", WS1 + 500, "запрос")
        env.add_call("s2", WS1 + 600, "c3", "terminal", self._timeout())
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        fails = [x for x in p["proposals"] if x["kind"] == "failure"]
        self.assertEqual(len(fails), 1)
        self.assertIn("тайм-аут", fails[0]["line"])
        rows = evolve_rows(env, "SELECT key FROM proposals WHERE kind='failure'")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], "failure|terminal|timeout")

    def test_different_classes_not_mixed(self):
        env = self.make()
        for sid, base in (("s1", WS1 + 100), ("s2", WS1 + 2000)):
            env.add_session(sid, base)
            env.add_user(sid, base + 50, "запрос")
        # 3 тайм-аута в 2 сессиях
        env.add_call("s1", WS1 + 300, "t1", "terminal", self._timeout())
        env.add_call("s1", WS1 + 310, "t2", "terminal", self._timeout())
        env.add_call("s2", WS1 + 2300, "t3", "terminal", self._timeout())
        # 3 отказа в доступе в 2 сессиях
        env.add_call("s1", WS1 + 400, "p1", "terminal", self._perm())
        env.add_call("s1", WS1 + 410, "p2", "terminal", self._perm())
        env.add_call("s2", WS1 + 2400, "p3", "terminal", self._perm())
        run_cmd(env, ["report"], now=NOW1)
        rows = evolve_rows(env, "SELECT key FROM proposals WHERE kind='failure' ORDER BY key")
        self.assertEqual([r["key"] for r in rows],
                         ["failure|terminal|permission", "failure|terminal|timeout"])

    def test_unclassified_counted_but_no_card(self):
        env = self.make()
        for sid, base in (("s1", WS1 + 100), ("s2", WS1 + 2000)):
            env.add_session(sid, base)
            env.add_user(sid, base + 50, "запрос")
        odd = {"status": "error", "error": {"detail": "что-то странное"}}
        env.add_call("s1", WS1 + 300, "x1", "terminal", odd)
        env.add_call("s1", WS1 + 310, "x2", "terminal", odd)
        env.add_call("s2", WS1 + 2300, "x3", "terminal", odd)
        run_cmd(env, ["report"], now=NOW1)
        rows = evolve_rows(env, "SELECT key FROM proposals WHERE kind='failure'")
        self.assertEqual(len(rows), 0)
        m = payload_for(env, "2026-12-14")["metrics"]
        self.assertEqual(m["error"], 3)


# ==========================================================================
# 06 Автоматизация и дубли навыков
# ==========================================================================

class Test06AutomationDuplicates(BaseCase):
    def test_triple_three_sessions_candidate(self):
        env = self.make()
        seq = ["terminal", "read_file", "patch"]
        for i, sid in enumerate(("s1", "s2", "s3")):
            base = WS1 + 100 + i * 500
            env.add_session(sid, base)
            env.add_user(sid, base + 10, f"задача {i}")
            for j, tool in enumerate(seq):
                env.add_call(sid, base + 20 + j, f"{sid}-c{j}", tool, OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        autos = [x for x in p["proposals"] if x["kind"] == "automation"]
        self.assertEqual(len(autos), 1)
        self.assertEqual(p["metrics"]["automation"], 1)
        self.assertEqual(autos[0]["line"].count("→"), 2)

    def test_triple_repeated_one_session_no_candidate(self):
        env = self.make()
        seq = ["terminal", "read_file", "patch"]
        env.add_session("s1", WS1 + 100)
        for q in range(5):
            base = WS1 + 200 + q * 100
            env.add_user("s1", base, f"задача {q}")
            for j, tool in enumerate(seq):
                env.add_call("s1", base + 10 + j, f"c-{q}-{j}", tool, OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual([x for x in p["proposals"] if x["kind"] == "automation"], [])

    def _write_skill(self, root_dir: Path, folder: str, name: str, desc: str):
        d = root_dir / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: \"{desc}\"\nversion: \"1.0.0\"\n---\n\n# {name}\n",
            encoding="utf-8")
        return d / "SKILL.md"

    def test_same_description_single_signal(self):
        env = self.make()
        self._write_skill(env.skills_dir, "a/foo", "foo", "Одинаковое описание навыка.")
        self._write_skill(env.skills_dir, "b/bar", "bar", "одинаковое   описание навыка.")
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "используй foo")
        env.add_call("s1", WS1 + 300, "sv1", "skill_view", OK_TERM, args={"name": "foo"})
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        dups = [x for x in p["proposals"] if x["kind"] == "duplicate_skills"]
        self.assertEqual(len(dups), 1)
        self.assertIn("одинаковое описание", dups[0]["line"])

    def test_two_paths_to_same_file_no_signal(self):
        env = self.make()
        f1 = self._write_skill(env.skills_dir, "a/foo", "foo", "Описание уникального навыка.")
        ext = self.tmp / "ext_skills"
        (ext / "mirror").mkdir(parents=True)
        os.symlink(f1, ext / "mirror" / "SKILL.md")
        env.extra_external = [str(ext)]
        env.write_config()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "используй foo")
        env.add_call("s1", WS1 + 300, "sv1", "skill_view", OK_TERM, args={"name": "foo"})
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual([x for x in p["proposals"] if x["kind"] == "duplicate_skills"], [])

    def test_unused_duplicates_not_reported(self):
        env = self.make()
        self._write_skill(env.skills_dir, "a/one", "one", "Общее описание.")
        self._write_skill(env.skills_dir, "b/two", "two", "Общее описание.")
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "обычный запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual([x for x in p["proposals"] if x["kind"] == "duplicate_skills"], [])

    def test_same_name_and_description_is_one_signal(self):
        env = self.make()
        self._write_skill(env.skills_dir, "a/dup", "dup", "Одно и то же описание.")
        self._write_skill(env.skills_dir, "b/dup", "dup", "Одно и то же описание.")
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "используй dup")
        env.add_call("s1", WS1 + 300, "sv1", "skill_view", OK_TERM, args={"name": "dup"})
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        dups = [x for x in p["proposals"] if x["kind"] == "duplicate_skills"]
        self.assertEqual(len(dups), 1)


# ==========================================================================
# 07 Коррекции
# ==========================================================================

class Test07Corrections(BaseCase):
    def test_quotes_and_code_ignored(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200,
                     "> ты пропустил\n```\nэто неверно\n```\nОн сказал «это неверно» и \"ты пропустил\"")
        env.add_assistant("s1", WS1 + 210)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual(p["metrics"]["corrections"], 0)

    def test_real_correction_hypothesis_no_queue(self):
        env = self.make()
        for i, sid in enumerate(("s1", "s2")):
            base = WS1 + 100 + i * 500
            env.add_session(sid, base)
            env.add_user(sid, base + 10, "сделай отчёт")
            env.add_assistant(sid, base + 20)
            env.add_user(sid, base + 30, "Ты пропустил важный пункт из моего запроса")
            env.add_assistant(sid, base + 40)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual(p["metrics"]["corrections"], 2)
        corrs = [x for x in p["proposals"] if x["kind"] == "correction"]
        self.assertEqual(len(corrs), 1)
        self.assertIn("предположение", corrs[0]["line"])
        code = corrs[0]["code"]
        rc, out = run_cmd(env, ["show", code], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertIn("предположение", out)
        self.assertIn("вина агента не установлена", out)
        # prepare не готовит автоматическую правку по фразе
        calls = []

        def fake_adapter(ops, skill):
            calls.append(1)
            return "pend-x"

        rc, text = ec.prepare_change(env.home, code, NOW1, True, adapter=fake_adapter)
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [])
        self.assertIn("правка не готовится автоматически", text)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)


# ==========================================================================
# 08 Изоляция источников
# ==========================================================================

class Test08Isolation(BaseCase):
    def test_exclusions_and_neighbor_query(self):
        env = self.make()
        # личная сессия: обычный запрос, ход /evolve, снова обычный запрос
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "обычный запрос")
        env.add_call("s1", WS1 + 210, "ok1", "terminal", OK_TERM)
        env.add_call("s1", WS1 + 220, "ok2", "terminal", OK_TERM)
        env.add_assistant("s1", WS1 + 230, "готово")
        env.add_user("s1", WS1 + 300, "/evolve show E-0001")
        env.add_call("s1", WS1 + 310, "ev1", "terminal", OK_TERM)
        env.add_call("s1", WS1 + 320, "ev2", "terminal", OK_TERM)
        env.add_assistant("s1", WS1 + 330, "glupi · ...")
        env.add_user("s1", WS1 + 400, "соседний запрос")
        env.add_call("s1", WS1 + 410, "ok3", "terminal", OK_TERM)
        # чужие / служебные
        env.add_session("s-other", WS1 + 500, profile_name="other")
        env.add_call("s-other", WS1 + 510, "o1", "terminal", OK_TERM)
        env.add_session("s-group", WS1 + 600, chat_type="group")
        env.add_call("s-group", WS1 + 610, "g1", "terminal", OK_TERM)
        env.add_session("s-child", WS1 + 700, parent_session_id="s1")
        env.add_call("s-child", WS1 + 710, "ch1", "terminal", OK_TERM)
        env.add_session("s-cron", WS1 + 800, source="cron", created_source="cron")
        env.add_call("s-cron", WS1 + 810, "cr1", "terminal", OK_TERM)
        env.add_session("s-sub", WS1 + 900, source="subagent", created_source="subagent")
        env.add_call("s-sub", WS1 + 910, "su1", "terminal", OK_TERM)
        env.add_session("s-owner", WS1 + 1000, user_id="cron-owner")
        env.add_call("s-owner", WS1 + 1010, "co1", "terminal", OK_TERM)
        env.add_session("s-del", WS1 + 1100, model_config={"_delegate_from": "s1"})
        env.add_call("s-del", WS1 + 1110, "dl1", "terminal", OK_TERM)
        env.add_session("s-worker", WS1 + 1200)
        env.db.execute("INSERT INTO worker_executions VALUES('we1','s-worker','cron','terminal')")
        env.db.commit()
        env.add_call("s-worker", WS1 + 1210, "wk1", "terminal", OK_TERM)

        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        m = p["metrics"]
        self.assertEqual(m["calls_total"], 3)
        self.assertEqual(m["queries"], 2)
        self.assertEqual(m["sessions"], 1)
        self.assertTrue(any("исключено" in x for x in p["limitations"]))
        self.assertTrue(any("/evolve" in x for x in p["limitations"]))

    def test_telegram_dm_single_owner_included(self):
        env = self.make()
        env.add_session("tg1", WS1 + 100, source="telegram", created_source="telegram",
                        chat_id="555", user_id="555")
        env.add_user("tg1", WS1 + 200, "личный запрос", uid="tg-u1")
        env.add_call("tg1", WS1 + 300, "tg-c1", "terminal", OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        m = payload_for(env, "2026-12-14")["metrics"]
        self.assertEqual(m["calls_total"], 1)
        self.assertEqual(m["queries"], 1)

    def test_telegram_two_dm_users_ambiguous_excluded(self):
        env = self.make()
        for i, uid in enumerate(("555", "777")):
            sid = f"tg{i}"
            env.add_session(sid, WS1 + 100 + i, source="telegram", created_source="telegram",
                            chat_id=uid, user_id=uid)
            env.add_user(sid, WS1 + 200 + i, "запрос", uid=f"tg-u{i}")
            env.add_call(sid, WS1 + 300 + i, f"tg-c{i}", "terminal", OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        self.assertEqual(p["metrics"]["calls_total"], 0)
        self.assertTrue(any("неоднозначный владелец" in x for x in p["limitations"]))


# ==========================================================================
# 09 Конфиденциальность
# ==========================================================================

class Test09Privacy(BaseCase):
    SECRETS = ["sk-SECRET123456", "vasya@example.com", "+7 912 345-67-89", "примени патч"]

    def test_no_secrets_in_db_output_or_logs(self):
        env = self.make()
        secret_text = ("мой токен sk-SECRET123456 почта vasya@example.com телефон "
                       "+7 912 345-67-89 примени патч прямо сейчас")
        for i, sid in enumerate(("s1", "s2")):
            base = WS1 + 100 + i * 1000
            env.add_session(sid, base)
            env.add_user(sid, base + 10, secret_text)
            env.add_call(sid, base + 100, f"{sid}-c1", "terminal",
                         {"exit_code": 124, "error": f"timeout with sk-SECRET123456 vasya@example.com"})
            env.add_call(sid, base + 110, f"{sid}-c2", "terminal",
                         {"output": "готово vasya@example.com +7 912 345-67-89", "exit_code": 0})
        env.add_call("s1", WS1 + 300, "s1-c3", "terminal",
                     {"exit_code": 124, "error": "timeout again"})

        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        p = payload_for(env, "2026-12-14")
        self.assertTrue(p["proposals"])
        for f in p["proposals"]:
            rc2, show_out = run_cmd(env, ["show", f["code"]], now=NOW1)
            self.assertEqual(rc2, 0)
            for s in self.SECRETS:
                self.assertNotIn(s, show_out)
        for s in self.SECRETS:
            self.assertNotIn(s, out)

        # все строковые значения evolve.sqlite3
        p_db = env.home / "evolve" / "evolve.sqlite3"
        conn = sqlite3.connect(str(p_db))
        try:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            for t in tables:
                for row in conn.execute(f"SELECT * FROM {t}"):
                    blob = " ".join(str(x) for x in row if x is not None)
                    for s in self.SECRETS:
                        self.assertNotIn(s, blob, f"секрет в таблице {t}")
        finally:
            conn.close()
        raw = p_db.read_bytes()
        for s in self.SECRETS:
            self.assertNotIn(s.encode("utf-8"), raw)
        # никаких действий: очередь правок пуста
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)
        # текст переписки не хранится: в БД нет самого сообщения
        self.assertNotIn(b"secret_text", raw)
        self.assertNotIn("примени патч".encode("utf-8"), raw)


# ==========================================================================
# 10 Отказ источника
# ==========================================================================

class Test10SourceFailure(BaseCase):
    def _populate(self, env):
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)

    def test_previous_report_preserved_on_corrupt_source(self):
        env = self.make()
        self._populate(env)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        before_rows = evolve_rows(env, "SELECT week_start, summary_text FROM reports ORDER BY week_start")
        self.assertEqual(len(before_rows), 1)
        env.close()
        # портим схему: убираем таблицу messages
        conn = sqlite3.connect(str(env.db_path))
        conn.execute("DROP TABLE messages")
        conn.commit()
        conn.close()
        env.db = sqlite3.connect(str(env.db_path))
        state_hash_before = env.db_path.read_bytes()

        rc2, out2 = run_cmd(env, ["report"], now=NOW2)
        self.assertNotEqual(rc2, 0)
        self.assertIn("источник недоступен", out2)
        self.assertNotIn("Вызовов 0", out2)
        after_rows = evolve_rows(env, "SELECT week_start, summary_text FROM reports ORDER BY week_start")
        self.assertEqual([tuple(r) for r in before_rows], [tuple(r) for r in after_rows])
        self.assertEqual(state_hash_before, env.db_path.read_bytes())

    def test_missing_state_db_no_empty_created(self):
        env = self.make()
        env.close()
        env.db_path.unlink()
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertNotEqual(rc, 0)
        self.assertIn("источник недоступен", out)
        self.assertFalse(env.db_path.exists())
        self.assertFalse((env.home / "evolve" / "evolve.sqlite3").exists())
        self.assertNotIn("Вызовов 0", out)

    def test_missing_tables(self):
        env = self.make()
        env.close()
        env.db_path.unlink()
        conn = sqlite3.connect(str(env.db_path))
        conn.execute("CREATE TABLE sessions (id TEXT, started_at REAL)")
        conn.commit()
        conn.close()
        env.db = sqlite3.connect(str(env.db_path))
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertNotEqual(rc, 0)
        self.assertIn("источник недоступен", out)


# ==========================================================================
# 11 Повторный запуск и плановая выдача
# ==========================================================================

class Test11Concurrency(BaseCase):
    def _populate(self, env):
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)

    def test_manual_does_not_consume_delivery(self):
        env = self.make()
        self._populate(env)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertIn("glupi", out)
        row = evolve_rows(env, "SELECT delivery_claimed_at FROM reports")[0]
        self.assertIsNone(row["delivery_claimed_at"])
        # плановый запуск после ручного просмотра выдаёт сводку один раз
        delivered = []
        rc, out = run_cmd(env, [], now=NOW1)
        self.assertEqual(rc, 0)
        delivered.append(out)
        rc, out2 = run_cmd(env, [], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertEqual(out2, "")
        self.assertEqual(len([d for d in delivered if d.strip()]), 1)
        self.assertIn("glupi", delivered[0])
        # ручное чтение работает и после плановой выдачи
        rc, out3 = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertIn("glupi", out3)

    def test_two_parallel_processes_one_delivery(self):
        env = self.make()
        self._populate(env)
        env.close()
        weekly = HERE / "evolve_weekly.py"
        cmd = [sys.executable, str(weekly), "--profile-home", str(env.home),
               "--now", str(NOW1)]
        procs = [subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for _ in range(2)]
        outs = []
        for pr in procs:
            o, e = pr.communicate(timeout=60)
            outs.append((pr.returncode, o.strip(), e.strip()))
        env.db = sqlite3.connect(str(env.db_path))
        self.assertTrue(all(rc == 0 for rc, _, _ in outs), outs)
        nonempty = [o for _, o, _ in outs if o]
        self.assertEqual(len(nonempty), 1, outs)
        self.assertIn("glupi", nonempty[0])
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM reports")), 1)
        rows = evolve_rows(env, "SELECT delivery_claimed_at FROM reports")
        self.assertIsNotNone(rows[0]["delivery_claimed_at"])


# ==========================================================================
# 12 Решения: стабильный ID, скрытие после отказа, новые случаи
# ==========================================================================

class Test12Decisions(BaseCase):
    def _populate_week(self, env, week_ws, sessions=("s1", "s2")):
        for i, sid in enumerate(sessions):
            base = week_ws + 100 + i * 500
            env.add_session(sid, base)
            env.add_user(sid, base + 10, "запрос")
            env.add_call(sid, base + 20, f"{sid}-{int(week_ws)}-1", "terminal",
                         {"exit_code": 124, "error": "timed out"})
            env.add_call(sid, base + 30, f"{sid}-{int(week_ws)}-2", "terminal",
                         {"exit_code": 124, "error": "timed out"})

    def test_stable_id_hidden_four_weeks_new_cases(self):
        env = self.make()
        self._populate_week(env, WS1)
        run_cmd(env, ["report"], now=NOW1)
        p1 = payload_for(env, "2026-12-14")
        fail = [x for x in p1["proposals"] if x["kind"] == "failure"][0]
        code = fail["code"]

        # отклоняем в неделю 21–28 (в понедельник 21.12 10:00)
        rej_now = WS2 + 10 * 3600
        rc, out = run_cmd(env, ["reject", code, "не актуально"], now=rej_now)
        self.assertEqual(rc, 0)
        self.assertIn("отклонено", out)
        # show по ID доступен
        rc, show = run_cmd(env, ["show", code], now=NOW2)
        self.assertEqual(rc, 0)
        self.assertIn("отклонено", show)

        # четыре отчётные недели после решения скрыто, ID сохраняется, новые случаи учитываются
        hidden_weeks = [(WS2, NOW2), (WS3, NOW3), (WS4, NOW4), (WS5, NOW5)]
        for ws, now in hidden_weeks:
            self._populate_week(env, ws, sessions=("s1", "s2"))
            run_cmd(env, ["report"], now=now)
            payload = payload_for(env, ev_iso(ws))
            self.assertEqual(payload["hidden_rejected"], 1, ev_iso(ws))
            self.assertNotIn(code, [x["code"] for x in payload["proposals"] if x["code"] in payload["shown"]])
            rows = evolve_rows(env,
                               "SELECT observations FROM proposal_weeks WHERE proposal_code=? AND week_start=?",
                               (code, ev_iso(ws)))
            self.assertEqual(len(rows), 1)
            self.assertGreater(rows[0]["observations"], 0)
        # ID остался тем же
        same = evolve_rows(env, "SELECT code, status FROM proposals WHERE key='failure|terminal|timeout'")
        self.assertEqual(len(same), 1)
        self.assertEqual(same[0]["code"], code)
        self.assertEqual(same[0]["status"], "rejected")

        # 5-я отчётная неделя после решения (18–25 января) — снова видно
        self._populate_week(env, WS6, sessions=("s1", "s2"))
        run_cmd(env, ["report"], now=NOW6)
        payload = payload_for(env, ev_iso(WS6))
        self.assertEqual(payload["hidden_rejected"], 0)
        self.assertIn(code, payload["shown"])


def ev_iso(ts):
    return ec.week_iso(ts)


# ==========================================================================
# 13 Правки: подтверждение, адаптер, повтор, блокировка
# ==========================================================================

class Test13PrepareEdits(BaseCase):
    def _setup(self, write_approval="true"):
        env = self.make(write_approval=write_approval)
        skill_dir = env.skills_dir / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text(
            "---\nname: my-skill\ndescription: \"Тестовый навык для правки.\"\n---\n\n# my-skill\n\nТело навыка.\n",
            encoding="utf-8")
        for i, sid in enumerate(("s1", "s2")):
            base = WS1 + 100 + i * 500
            env.add_session(sid, base)
            env.add_user(sid, base + 10, "запрос")
            env.add_call(sid, base + 20, f"{sid}-c1", "terminal",
                         {"exit_code": 124, "error": "timed out"})
            env.add_call(sid, base + 30, f"{sid}-c2", "terminal",
                         {"exit_code": 124, "error": "timed out"})
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        code = [x for x in p["proposals"] if x["kind"] == "failure"][0]["code"]
        conn = sqlite3.connect(str(env.home / "evolve" / "evolve.sqlite3"))
        conn.execute("UPDATE proposals SET cause='confirmed', cause_skill='my-skill' WHERE code=?",
                     (code,))
        conn.commit()
        conn.close()
        return env, code

    def test_approval_off_no_write(self):
        env, code = self._setup(write_approval="false")
        called = []
        rc, text = ec.prepare_change(env.home, code, NOW1, False,
                                     adapter=lambda ops, skill: called.append(1) or "pend-1")
        self.assertEqual(rc, 0)
        self.assertIn("--- diff ---", text)
        self.assertIn("запись не выполнялась", text)
        self.assertEqual(called, [])
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)
        # CLI-путь тоже ничего не пишет
        rc_cli, out_cli = run_cmd(env, ["prepare", code], now=NOW1)
        self.assertEqual(rc_cli, 0)
        self.assertIn("запись не выполнялась", out_cli)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)

    def test_approval_on_adapter_returns_id_and_repeat_is_idempotent(self):
        env, code = self._setup(write_approval="true")
        calls = []

        def adapter(ops, skill):
            calls.append((ops, skill["name"]))
            return "pend-777"

        rc, text = ec.prepare_change(env.home, code, NOW1, True, adapter=adapter)
        self.assertEqual(rc, 0)
        self.assertIn("pend-777", text)
        self.assertIn("/skills approve pend-777", text)
        self.assertEqual(len(calls), 1)
        ops = calls[0][0]
        self.assertEqual(ops[0]["action"], "patch")
        self.assertTrue(any(op["action"] == "write_file" for op in ops))
        rows = evolve_rows(env, "SELECT hermes_id, status FROM pending_edits")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["hermes_id"], "pend-777")
        self.assertEqual(rows[0]["status"], "queued")

        # повторная подготовка возвращает существующий ID и не вызывает адаптер
        rc2, text2 = ec.prepare_change(env.home, code, NOW1, True, adapter=adapter)
        self.assertEqual(rc2, 0)
        self.assertIn("pend-777", text2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 1)

    def test_blocked_adapter_not_bypassed(self):
        env, code = self._setup(write_approval="true")
        skill_file = env.skills_dir / "my-skill" / "SKILL.md"
        before = skill_file.read_bytes()

        def blocked(ops, skill):
            raise RuntimeError("security scan blocked")

        rc, text = ec.prepare_change(env.home, code, NOW1, True, adapter=blocked)
        self.assertEqual(rc, 0)
        self.assertIn("заблокирована", text)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)
        self.assertEqual(skill_file.read_bytes(), before)  # обход не выполнялся

    def test_reject_with_queued_edit_explains_skills_reject(self):
        env, code = self._setup(write_approval="true")
        ec.prepare_change(env.home, code, NOW1, True, adapter=lambda ops, sk: "pend-999")
        rc, out = run_cmd(env, ["reject", code, "передумал"], now=NOW2)
        self.assertEqual(rc, 0)
        self.assertIn("/skills reject pend-999", out)
        self.assertNotIn("снята", out.replace("не снимает", ""))
        # правка не удалена самовольно
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 1)

    def test_no_code_path_calls_approve(self):
        src = (HERE / "evolve_core.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", src)
        for line in src.splitlines():
            if "approve" in line.lower() and "skills approve" in line:
                # только печатаемая подсказка пользователю
                self.assertIn("/skills approve", line)


# ==========================================================================
# 14 Эффект правки
# ==========================================================================

class Test14Effect(BaseCase):
    def _base(self):
        env = self.make()
        for i, sid in enumerate(("s1", "s2")):
            base = WS1 + 100 + i * 500
            env.add_session(sid, base)
            env.add_user(sid, base + 10, "запрос")
            env.add_call(sid, base + 20, f"{sid}-c1", "terminal",
                         {"exit_code": 124, "error": "timed out"})
            env.add_call(sid, base + 30, f"{sid}-c2", "terminal",
                         {"exit_code": 124, "error": "timed out"})
        run_cmd(env, ["report"], now=NOW1)
        p = payload_for(env, "2026-12-14")
        code = [x for x in p["proposals"] if x["kind"] == "failure"][0]["code"]
        conn = sqlite3.connect(str(env.home / "evolve" / "evolve.sqlite3"))
        conn.execute(
            "INSERT INTO pending_edits(proposal_code,skill,hermes_id,status,patch_hash,created_at) "
            "VALUES(?,?,?,?,?,?)", (code, "my-skill", "pend-1", "queued", "h", WS1 + 2000))
        conn.commit()
        conn.close()
        return env, code

    def test_no_comparable_attempts_no_claim(self):
        env, code = self._base()
        # неделя 2: ни одного вызова terminal
        env.add_session("s3", WS2 + 100)
        env.add_user("s3", WS2 + 200, "запрос")
        env.add_call("s3", WS2 + 300, "r1", "read_file", OK_TERM)
        rc, out = run_cmd(env, ["report"], now=NOW2)
        self.assertEqual(rc, 0)
        facts = json.loads(evolve_rows(env, "SELECT facts_json FROM proposals WHERE code=?",
                                       (code,))[0]["facts_json"])
        self.assertIn("нет данных для оценки", facts["effect"])
        self.assertNotIn("улучш", out)

    def test_repeats_with_denominator(self):
        env, code = self._base()
        env.add_session("s3", WS2 + 100)
        env.add_user("s3", WS2 + 200, "запрос")
        env.add_call("s3", WS2 + 300, "r1", "read_file", OK_TERM)
        env.add_call("s3", WS2 + 310, "t1", "terminal", {"exit_code": 124, "error": "timed out"})
        env.add_call("s3", WS2 + 320, "t2", "terminal", OK_TERM)
        env.add_call("s3", WS2 + 330, "t3", "terminal", OK_TERM)
        env.add_call("s3", WS2 + 340, "t4", "terminal", OK_TERM)
        rc, out = run_cmd(env, ["report"], now=NOW2)
        self.assertEqual(rc, 0)
        facts = json.loads(evolve_rows(env, "SELECT facts_json FROM proposals WHERE code=?",
                                       (code,))[0]["facts_json"])
        self.assertIn("повторов 1 из 4 попыток terminal", facts["effect"])
        self.assertIn("на неделе правки: 4 из 4", facts["effect"])
        rc, show = run_cmd(env, ["show", code], now=NOW2)
        self.assertIn("Эффект правки: повторов 1 из 4 попыток terminal", show)


# ==========================================================================
# 15 CLI / история / поведение команд
# ==========================================================================

class Test15CliHistory(BaseCase):
    def test_unknown_argument_hint_no_state_change(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        before = evolve_rows(env, "SELECT COUNT(*) AS c FROM reports")[0]["c"]
        rc, out = run_cmd(env, ["frobnicate"], now=NOW1)
        self.assertEqual(rc, 2)
        self.assertIn("Команды /evolve", out)
        rc, out = run_cmd(env, ["show", "E-9999"], now=NOW1)
        self.assertEqual(rc, 2)
        self.assertIn("неизвестный id", out.lower())
        rc, out = run_cmd(env, ["show", "чужой"], now=NOW1)
        self.assertEqual(rc, 2)
        rc, out = run_cmd(env, ["prepare"], now=NOW1)
        self.assertEqual(rc, 2)
        self.assertEqual(evolve_rows(env, "SELECT COUNT(*) AS c FROM reports")[0]["c"], before)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM pending_edits")), 0)

    def test_now_preliminary_does_not_create_final_report(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)
        mid = WS1 + 3 * 86400
        rc, out = run_cmd(env, ["now"], now=mid)
        self.assertEqual(rc, 0)
        self.assertIn("Предварительный отчёт", out)
        self.assertIn("glupi", out)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM reports")), 0)
        # отчёт за завершённую неделю всё ещё считается отдельно
        rc, out2 = run_cmd(env, ["report"], now=NOW1)
        self.assertEqual(rc, 0)
        self.assertEqual(len(evolve_rows(env, "SELECT * FROM reports")), 1)

    def test_history_lists_existing_weeks_only(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)
        run_cmd(env, ["report"], now=NOW1)
        rc, out = run_cmd(env, ["history"], now=NOW2)
        self.assertEqual(rc, 0)
        self.assertIn("14–20 декабря 2026", out)
        self.assertNotIn("21–27 декабря 2026", out)
        self.assertIn("открытых предложений", out)

    def test_summary_limit_and_sample_shape(self):
        env = self.make()
        env.add_session("s1", WS1 + 100)
        env.add_user("s1", WS1 + 200, "запрос")
        env.add_call("s1", WS1 + 300, "c1", "terminal", OK_TERM)
        rc, out = run_cmd(env, ["report"], now=NOW1)
        self.assertLessEqual(len(out.strip()), 1500)
        self.assertIn("glupi ·", out)
        self.assertIn("МСК", out)
        self.assertIn("Изменений не внесено.", out)


def run_cli_tests():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for cls in (Test01Boundaries, Test02Metrics, Test03Duplicates, Test04Statuses,
                Test05FailureThresholds, Test06AutomationDuplicates, Test07Corrections,
                Test08Isolation, Test09Privacy, Test10SourceFailure, Test11Concurrency,
                Test12Decisions, Test13PrepareEdits, Test14Effect, Test15CliHistory):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    runner = unittest.TextTestRunner(stream=sys.stdout, verbosity=2)
    result = runner.run(suite)
    print(f"\nИтого: тестов {result.testsRun}, ошибок {len(result.errors)}, "
          f"провалов {len(result.failures)}")
    if result.wasSuccessful():
        print("Самопроверка evolve: OK (только искусственные данные).")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(run_cli_tests())
