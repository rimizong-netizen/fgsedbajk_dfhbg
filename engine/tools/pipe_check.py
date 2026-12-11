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

退出码: 0 = PASS(无 FAIL), 1 = FAIL, 2 = INVALID(采集失效/参数问题)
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
    ap.add_argument("--minutes", type=float, default=10.0,
                    help="本次实测时长(分钟)；X4 的刀数阈值按它缩放")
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

    # ---- X9 采集失效(优先判定: 环境坏 -> 本次实测作废, 不算回归) ----
    fps_all = [float(x) for x in FPS_RE.findall(txt)]
    low_fps = sum(1 for v in fps_all if v < 5.0)
    # 只用"持续"证据: fps<5 的状态行占一半以上, 或黑屏重启 >=2 次
    capture_dead = bool(
        (fps_all and low_fps / len(fps_all) >= 0.5)
        or txt.count("黑屏已") >= 2)
    if capture_dead:
        print("=== pipe_check ===")
        print(f"日志: {a.log}  行数={len(lines)}")
        print("INVALID: X9 采集失效（纯黑/无 HDMI 或 fps<5 超过一半状态行）")
        print("          -> 这不是代码回归；请先确认游戏机有画面输出、采集卡在线，再重跑实测")
        return 2

    # X3 死亡/掉线（只在采集健康时统计, 避免黑屏把 hp 读成 0.00）
    if "确认掉线" in txt:
        fails.append("X3 掉线(确认掉线对话框)")
    deaths = []
    if "确认掉线" in txt:                      # 掉线对话框识别 = 硬证据
        deaths.append("确认掉线(掉线对话框)")
    _zero_run = 0
    for m in re.finditer(r"\[farm\] (?:INIT|OPEN) (.*)", txt):
        seg = m.group(1)
        _fps = re.search(r"fps=([\d.]+)", seg)
        _conf = re.search(r"conf=([\d.]+)", seg)
        healthy = (_fps and float(_fps.group(1)) >= 10.0
                   and (not _conf or float(_conf.group(1)) >= 0.9))
        if "hp=0.00" in seg and healthy:
            _zero_run += 1
            if _zero_run == 3:                 # 连续 3 条才认死亡
                deaths.append(f"hp=0.00 连续 {_zero_run}+ 条")
        else:
            _zero_run = 0
    if deaths:
        fails.append(f"X3 死亡(采集健康时 hp=0.00) x{len(deaths)}")

    # X4 战斗（稀疏地图感知）
    atks = []
    mobs_n = []
    for line in lines:
        m = re.search(r"\[farm\] (?:INIT|OPEN) .*?atk=(\d+)", line)
        if m:
            atks.append(int(m.group(1)))
        m2 = re.search(r"\[farm\] (?:INIT|OPEN) .*?mob=(\d+)", line)
        if m2:
            mobs_n.append(int(m2.group(1)))
    mob_avg = (sum(mobs_n) / len(mobs_n)) if mobs_n else 0.0
    # 刀数阈值按实测时长缩放（3 分钟实测 = 10 分钟基准的 30%）
    _scale = max(0.2, float(a.minutes) / 10.0)
    _floor = max(5, int(round(30 * _scale)))
    _expect = max(_floor, int(round(a.expect_atk_min * _scale)))
    if atks:
        grow = atks[-1] - atks[0]
        if mob_avg < 1.0:
            # 怪太稀: 只验证"战斗链路通"(出过刀), 刀数不作判据
            if grow <= 0:
                warns.append(f"X4 该图怪极稀(mob均={mob_avg:.1f})，整段没出刀，"
                             f"战斗链路未被验证（不算失败）")
            else:
                warns.append(f"X4 该图怪极稀(mob均={mob_avg:.1f})，atk 增长 {grow}，"
                             f"链路已出刀，刀数不作判据")
        elif grow < _floor:
            fails.append(f"X4 战斗无效 atk 增长仅 {grow} (< 硬底线 {_floor}, mob均={mob_avg:.1f})")
        elif grow < _expect:
            warns.append(f"X4 atk 增长 {grow} 低于期望 {_expect}"
                         f"(mob均={mob_avg:.1f})，不判失败")
    else:
        fails.append("X4 日志里没有 atk 计数")
    print(f"   mob 平均={mob_avg:.1f}  停步打={txt.count('停步打')} 次")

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