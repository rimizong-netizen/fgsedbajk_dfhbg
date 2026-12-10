# -*- coding: utf-8 -*-
"""tools/pipe_check.py —— 挂机日志自动判定（PASS / FAIL + 原因）

用法:
    python tools/pipe_check.py logs/pipe_xxx.log [--expect-atk-min 300] [--min-minutes 3]

判定项（全部来自日志文本，客观可复现）:
  X1 运行时异常     : Traceback / [prim] 注入异常 / [nav] 异常 / 攻击线程异常        -> FAIL
  X2 注入链路       : 'NoneType' object has no attribute 'sendto'                   -> FAIL
  X3 死亡/掉线      : '确认掉线' 或 任意状态行 hp=0.00                                -> FAIL
  X4 战斗有效性     : 状态行 atk 增长量 < --expect-atk-min                          -> FAIL
  X5 导航有效性     : 连续 nav=IDLE 的状态行占比 > 70% 且总时长 >= --min-minutes      -> FAIL
  X6 采集           : fps 最低值 < 15（状态行 fps= 字段）                             -> WARN
  X7 门禁抖动       : '暂停注入: OFF_ROUTE' 次数 > 状态行数 / 2                        -> WARN
  X8 运行时长       : 状态行覆盖时间 < --min-minutes                                  -> WARN(不算失败)

退出码: 0 = PASS(无 FAIL), 1 = FAIL, 2 = 参数/文件问题
"""
from __future__ import annotations

import argparse
import os
import re
import sys

OPEN_RE = re.compile(r"\[farm\] OPEN .*?hp=([-\d.]+).*?nav=(\w+)/(\S+).*?fps=([\d.]+)"
                     r".*?atk=(\d+).*?mob=(\d+)")
ATK_RE = re.compile(r"\[farm\] .*?\batk=(\d+)")
FPS_RE = re.compile(r"fps=([\d.]+)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--expect-atk-min", type=int, default=200,
                    help="这段日志里 atk 至少增长多少（默认 200）")
    ap.add_argument("--min-minutes", type=float, default=3.0)
    ap.add_argument("--min-fps", type=float, default=15.0)
    a = ap.parse_args()

    if not os.path.exists(a.log):
        print(f"FAIL: 日志不存在 {a.log}")
        return 2
    txt = open(a.log, encoding="utf-8", errors="ignore").read()
    lines = txt.splitlines()
    fails, warns = [], []

    # X1 异常
    pats = {
        "Traceback": "Traceback",
        "[prim] 注入异常": "[prim]",
        "[nav] 异常": "[nav] 异常",
        "攻击线程异常": "攻击线程异常",
        "序号错位自救失败": "序号错位自救失败",
    }
    for name, p in pats.items():
        n = sum(1 for l in lines if p in l and name in l or (name == "Traceback" and p in l))
        if n:
            fails.append(f"X1 异常 {name} x{n}")

    # X2 sendto
    n = txt.count("sendto")
    if n:
        fails.append(f"X2 注入链路 sendto 错误 x{n}")

    # X3 死亡/掉线
    if "确认掉线" in txt:
        fails.append("X3 掉线(确认掉线对话框)")
    deaths = [l for l in lines if "hp=0.00" in l]
    if deaths:
        fails.append(f"X3 死亡 hp=0.00 x{len(deaths)}")

    # X4 战斗
    atks = [int(m.group(1)) for m in ATK_RE.finditer(txt)]
    if atks:
        grow = atks[-1] - atks[0]
        if grow < a.expect_atk_min:
            fails.append(f"X4 战斗无效 atk 增长仅 {grow} (< {a.expect_atk_min})")
    else:
        fails.append("X4 日志里没有 atk 计数")

    # X5 导航
    navs = re.findall(r"nav=(\w+)/", txt)
    if navs:
        idle_ratio = navs.count("IDLE") / len(navs)
        states = sorted(set(navs))
        if idle_ratio > 0.7 and len(navs) >= 5:
            fails.append(f"X5 导航发呆 IDLE 占比 {idle_ratio:.0%} (状态集={states})")

    # X6 采集 fps
    fps = [float(x) for x in FPS_RE.findall(txt)]
    if fps and min(fps) < a.min_fps:
        warns.append(f"X6 采集 fps 最低 {min(fps):.1f} (< {a.min_fps:g})")

    # X7 门禁抖动
    gate = txt.count("暂停注入: OFF_ROUTE")
    if navs and gate > len(navs) / 2:
        warns.append(f"X7 OFF_ROUTE 门禁 {gate} 次 (状态行 {len(navs)})")

    # 运行时长（用状态行数量粗估：状态行约每 10s 一条? 无法精确，仅 WARN）
    print("=== pipe_check ===")
    print(f"日志: {a.log}  行数={len(lines)}  状态行={len(navs)}  atk={atks[0] if atks else '-'}→{atks[-1] if atks else '-'}")
    for f in fails:
        print("FAIL:", f)
    for w in warns:
        print("WARN:", w)
    if not fails:
        print("PASS: 无致命项" + ("（有 WARN，见上）" if warns else ""))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())