#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Точка входа evolve для Hermes Cron (--no-agent) и ручных команд /evolve.

Без аргументов — плановый режим: считать отчёт за последнюю завершённую неделю
и выдать сводку ровно один раз (повторный запуск молчит). С аргументами —
команда интерфейса /evolve. Реализация целиком в evolve_core.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:  # UTF-8 в stdout на Windows/Linux
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import evolve_core  # noqa: E402


def main():
    rc = evolve_core.main()
    return rc


if __name__ == "__main__":
    sys.exit(main())
