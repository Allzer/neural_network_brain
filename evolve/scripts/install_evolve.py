#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Установка скриптов evolve в каталог scripts профиля Hermes с проверкой версии.

Копирует evolve_core.py, evolve_weekly.py, evolve_tests.py из репозитория
(каталог рядом с этим скриптом) в <PROFILE>/scripts/. Проверяет версию
установленных файлов и не откатывает более новую версию на более старую.
"""
import argparse
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

FILES = ["evolve_core.py", "evolve_weekly.py", "evolve_tests.py"]
MANIFEST = ".evolve_manifest.json"


def read_version(path: Path):
    try:
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"',
                      (path / "evolve_core.py").read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else None
    except OSError:
        return None


def ver_tuple(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except (AttributeError, ValueError):
        return (0,)


def sha256(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Установка evolve в профиль Hermes")
    ap.add_argument("--profile-home", default=None,
                    help="каталог профиля (по умолчанию $HERMES_HOME или родитель scripts)")
    ap.add_argument("--check", action="store_true", help="только проверить, ничего не копировать")
    args = ap.parse_args(argv)

    src = Path(__file__).resolve().parent
    if args.profile_home:
        home = Path(args.profile_home).expanduser().resolve()
    elif __import__("os").environ.get("HERMES_HOME"):
        home = Path(__import__("os").environ["HERMES_HOME"]).expanduser().resolve()
    else:
        home = src.parent
    dst = home / "scripts"

    for f in FILES:
        if not (src / f).exists():
            print(f"evolve install: отсутствует исходник {f}")
            return 2
    src_version = read_version(src)
    if not src_version:
        print("evolve install: не удалось определить версию исходников")
        return 2

    dst.mkdir(parents=True, exist_ok=True)
    manifest_path = dst / MANIFEST
    installed = {}
    if manifest_path.exists():
        try:
            installed = json.loads(manifest_path.read_text(encoding="utf-8"))
        except ValueError:
            installed = {}
    installed_version = installed.get("version")
    if installed_version and ver_tuple(installed_version) > ver_tuple(src_version):
        print(f"evolve install: установлена более новая версия {installed_version} "
              f"(в репозитории {src_version}) — откат не выполняется.")
        return 1

    status = []
    need_copy = []
    for f in FILES:
        s = src / f
        d = dst / f
        if not d.exists():
            status.append(f"{f}: установка (версия {src_version})")
            need_copy.append(f)
        elif sha256(s) != sha256(d):
            status.append(f"{f}: обновление {installed_version or '?'} -> {src_version}")
            need_copy.append(f)
        else:
            status.append(f"{f}: без изменений ({src_version})")

    print(f"evolve v{src_version}; профиль: {home}")
    for line in status:
        print("  " + line)
    if args.check:
        return 0

    for f in need_copy:
        shutil.copyfile(src / f, dst / f)
    (dst / "evolve_weekly.py").chmod(0o755)
    manifest_path.write_text(json.dumps({
        "version": src_version,
        "installed_at": time.time(),
        "files": {f: sha256(dst / f) for f in FILES},
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Готово: evolve {src_version} установлен в {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
