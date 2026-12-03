# -*- coding: utf-8 -*-
"""把 mob/_frames 里的 **die 帧** 移出去 (默认移到 mob/_removed_die/, 可还原)。

die 帧 = 文件名以 die 开头的动作 (die1 / die2 / dief ...)。
这些帧是"怪死了"的动画, 用于识别会误报 (地上尸体/淡出特效), 而且识别用不到。
"""
from __future__ import annotations

import os
import shutil
import sys

SRC = ""      # 运行时用 moblib.lib_dir(cfg) 解析 (库路径会变)
DST = ""      # 默认 = <库的上一级>/_removed_die


def _resolve_lib():
    """库路径不写死: 以 config/farm.yaml 的 mob.lib_dir 为准"""
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from farm.runner import load_config
    from vision import moblib
    return moblib.lib_dir(load_config("config/farm.yaml"))


def main(delete=False):
    if not os.path.isdir(SRC):
        print("没有目录:", SRC)
        return 1
    moved = 0
    dirs = 0
    for d in sorted(os.listdir(SRC)):
        dp = os.path.join(SRC, d)
        if not os.path.isdir(dp):
            continue
        hits = [f for f in os.listdir(dp)
                if f.lower().startswith("die") and f.lower().endswith(".png")]
        if not hits:
            continue
        dirs += 1
        for f in hits:
            src = os.path.join(dp, f)
            if delete:
                try:
                    os.remove(src)
                except Exception:  # noqa: BLE001
                    continue
            else:
                out = os.path.join(DST, d)
                os.makedirs(out, exist_ok=True)
                try:
                    shutil.move(src, os.path.join(out, f))
                except Exception:  # noqa: BLE001
                    continue
            moved += 1
    print(f"{'删除' if delete else '移出'} die 帧 {moved} 张, 涉及 {dirs} 只怪"
          + ("" if delete else f" -> {DST}"))
    # 统计剩下
    tot = 0
    acts = {}
    for d in os.listdir(SRC):
        dp = os.path.join(SRC, d)
        if not os.path.isdir(dp):
            continue
        for f in os.listdir(dp):
            if not f.lower().endswith(".png"):
                continue
            tot += 1
            a = f.split("__")[0].rstrip("0123456789").lower()
            acts[a] = acts.get(a, 0) + 1
    print(f"剩余 {tot} 张; 动作分布前12: "
          + str(sorted(acts.items(), key=lambda z: -z[1])[:12]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main("--delete" in sys.argv))
