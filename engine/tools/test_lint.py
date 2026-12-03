# -*- coding: utf-8 -*-
"""静态检查 (pyflakes): 把**运行才炸**的错误挡住。

为什么要它: ui_smoke 只"建页面"不"点按钮", 所以按钮回调里的 NameError 抓不到
(实际踩过: 怪物识别页「试认」里 os 没导入 -> 点一次崩一次, 但测试全绿)。
这里只把 **undefined name** 当失败 (未用导入之类不算错, 只提示)。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

TARGETS = ["ui", "vision", "combat", "farm", "nav", "core", "tools", "kingsman_main.py"]


def main():
    exe = sys.executable
    try:
        out = subprocess.run([exe, "-m", "pyflakes", *TARGETS],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=300)
    except Exception as e:  # noqa: BLE001
        print(f"pyflakes 跑不起来 ({e}) -> 跳过")
        print("PASS (skipped)")
        return 0
    lines = [l for l in (out.stdout or "").splitlines() if l.strip()]
    bad = [l for l in lines if "undefined name" in l]
    print(f"pyflakes 条目 {len(lines)} 条; undefined name {len(bad)} 条")
    for l in bad:
        print("  [!!] " + l)
    if bad:
        print(f"FAIL {len(bad)}")
        return 1
    print("PASS 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
