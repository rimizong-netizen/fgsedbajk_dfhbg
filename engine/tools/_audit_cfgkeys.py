# -*- coding: utf-8 -*-
"""配置键一致性审计: 代码里读的 mob.* / route.* 等键, 配置文件里到底有没有。

这类 bug 最阴: 键名对不上 -> get() 返回默认值 -> 功能静默失效(不报错, 只是不生效)。
"""
from __future__ import annotations

import collections
import os
import re
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

SKIP = {".venv", ".git", "__pycache__", "dist", "build", "frames",
        ".venv-build", "node_modules"}


def load_cfg(name):
    p = os.path.join(ROOT, "config", name)
    if not os.path.isfile(p):
        return None
    try:
        return yaml.safe_load(open(p, encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        print(f"  !! {name} 解析失败: {e}")
        return None


def scan(pattern):
    """扫出 'xxx.get("key"' 形式的键 -> {key: [文件]}"""
    used = collections.defaultdict(set)
    rx = re.compile(pattern)
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP]
        for f in fn:
            if not f.endswith(".py"):
                continue
            p = os.path.join(dp, f)
            try:
                s = open(p, encoding="utf-8").read()
            except Exception:  # noqa: BLE001
                continue
            for k in rx.findall(s):
                used[k].add(os.path.relpath(p, ROOT))
    return used


def main():
    cfg = load_cfg("farm.yaml") or {}
    mob = cfg.get("mob") or {}
    print("farm.yaml 的 mob 段现有键:", sorted(mob.keys()))
    print()

    # 1) mo.get("xxx")  /  (cfg.get("mob") or {}).get("xxx")
    used = collections.defaultdict(set)
    for rx in (r'\bmo\.get\(\s*["\']([a-zA-Z0-9_]+)["\']',
               r'\bmob_cfg\.get\(\s*["\']([a-zA-Z0-9_]+)["\']',
               r'\bmobconf\.get\(\s*["\']([a-zA-Z0-9_]+)["\']',
               r'\bmoboptions\.get\(\s*["\']([a-zA-Z0-9_]+)["\']'):
        for k, fs in scan(rx).items():
            used[k] |= fs
    # 2) 通用: cfg["mob"]["xxx"] 形式
    for k, fs in scan(r'get\(["\']mob["\']\s*,\s*\{\}\s*\)').items():
        pass

    missing = sorted(k for k in used if k not in mob)
    print("== 代码读了但 farm.yaml 的 mob 段没有的键 (%d) ==" % len(missing))
    for k in missing:
        print("   %-28s <- %s" % (k, ", ".join(sorted(used[k]))[:90]))
    print()

    # 3) 配置里有但没人读的键 (死配置)
    unused = sorted(k for k in mob if k not in used)
    print("== farm.yaml 有但代码没读到的键 (%d, 可能是死配置) ==" % len(unused))
    for k in unused:
        print("   %s" % k)
    print()

    # 4) 其它配置段
    for name in ("rois.yaml", "device.yaml"):
        c = load_cfg(name)
        if not c:
            continue
        print("== %s 顶层段: %s ==" % (name, sorted(c.keys())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
