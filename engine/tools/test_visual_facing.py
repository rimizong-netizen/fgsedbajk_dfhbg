# -*- coding: utf-8 -*-
"""V4/02 视觉朝向 + 攻击动作锁自检（不碰采集卡/KMBOX）"""
import os
import sys
import tempfile
import threading
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.facing import FacingEngine                       # noqa: E402

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


def _make_tpls(tmp):
    rng = np.random.RandomState(3)
    left = rng.randint(10, 240, (24, 24)).astype(np.uint8)
    right = left[:, ::-1].copy()
    p_l = os.path.join(tmp, "left.png")
    p_r = os.path.join(tmp, "right.png")
    cv2.imwrite(p_l, left)
    cv2.imwrite(p_r, right)
    return p_l, p_r, left, right


def _frame(tpl, size=200, pad=40, center=(100, 100)):
    g = np.full((size, size), 128, np.uint8)
    x0 = center[0] - pad + 10
    y0 = center[1] - pad + 10
    g[y0:y0 + tpl.shape[0], x0:x0 + tpl.shape[1]] = tpl
    return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)


def _cfg(p_l, p_r, **kw):
    c = {"facing_templates_gray": {"left": [p_l], "right": [p_r]},
         "facing_roi_pad_px": [40, 40], "facing_roi_offset_px": [0, 0],
         "facing_switch_immediate_score": 0.75,
         "facing_switch_immediate_margin": 0.10,
         "facing_switch_min_score": 0.60,
         "facing_switch_min_margin": 0.025,
         "facing_hysteresis_frames": 2,
         "facing_lock_ms": 50}
    c.update(kw)
    return c


def main():
    print("① 无模板 -> 引擎 disabled，回退注入意图")
    eng0 = FacingEngine({})
    chk(eng0.enabled is False and eng0.observe(np.zeros((50, 50, 3), np.uint8),
                                              (25, 25)) is None,
        "无模板时 enabled=False、observe 不产出朝向")
    eng0.lock("left", seconds=1.0, now=1.0)
    chk(eng0.snapshot().get("valid") is False,
        "无模板时 lock 不把 valid 置 True（不盖掉意图回退）")
    eng0.note_intent("left", now=1.1)
    chk(eng0.snapshot().get("valid") is False,
        "无模板时 note_intent 也不伪造视觉 valid")

    tmp = tempfile.mkdtemp(prefix="facing_test_")
    try:
        p_l, p_r, tl, tr = _make_tpls(tmp)
        fl = _frame(tl)
        fr = _frame(tr)
        ctr = (100, 100)

        print("② 高置信左右翻转（立即翻转）")
        eng = FacingEngine(_cfg(p_l, p_r))
        chk(eng.enabled, "模板加载 enabled=True")
        s1 = eng.observe(fl, ctr, now=10.0)
        chk(s1 and s1["facing"] == "left" and s1["valid"], f"左模板命中 -> {s1}")
        s2 = eng.observe(fr, ctr, now=11.0)
        chk(s2 and s2["facing"] == "right" and s2["valid"],
            f"右模板命中 -> 立即翻右 ({s2})")

        print("③ 常规门限：需连续 2 帧确认")
        eng2 = FacingEngine(_cfg(p_l, p_r, facing_switch_immediate_score=1.1))
        a = eng2.observe(fl, ctr, now=1.0)
        chk(a and a["pending"] == "left" and a["facing"] is None,
            f"第1帧只挂 pending，不改朝向 ({a})")
        b = eng2.observe(fl, ctr, now=1.1)
        chk(b and b["facing"] == "left" and b["valid"],
            f"第2帧确认后切左 ({b})")

        print("④ 攻击动作保护锁：锁内不翻转，锁外恢复视觉")
        eng3 = FacingEngine(_cfg(p_l, p_r))
        eng3.observe(fl, ctr, now=20.0)
        eng3.lock("left", seconds=0.05, now=20.01)
        s = eng3.observe(fr, ctr, now=20.02)
        chk(s and s["facing"] == "left" and s["locked"] is True,
            f"锁内视觉右模板不翻 ({s})")
        s = eng3.observe(fr, ctr, now=20.10)
        chk(s and s["facing"] == "right" and s["locked"] is False,
            f"锁过期后恢复视觉翻转 ({s})")

        print("④b 注入意图(硬件按键等价)：短窗内优先于旧视觉帧")
        eng4 = FacingEngine(_cfg(p_l, p_r))
        eng4.observe(fl, ctr, now=30.0)
        eng4.note_intent("right", now=30.01)
        s = eng4.observe(fl, ctr, now=30.02)
        chk(s and s["facing"] == "right" and s["valid"],
            f"新按 direction 后旧左模板不把朝向翻回 ({s})")
        s = eng4.observe(fl, ctr, now=30.30)
        chk(s and s["facing"] == "left",
            f"意图短窗过后视觉恢复修正 ({s})")

        print("⑤ FarmLoop._get_facing：视觉有效优先，否则回退注入意图")
        from farm.loop import FarmLoop
        lp = FarmLoop.__new__(FarmLoop)
        lp._facing_lock = threading.RLock()
        lp._facing = "right"
        lp.combat = SimpleNamespace(
            facing_snapshot=lambda: {"valid": True, "facing": "left"})
        chk(FarmLoop._get_facing(lp) == "left", "视觉 valid -> 用视觉 left")
        lp.combat.facing_snapshot = lambda: {"valid": False, "facing": None}
        chk(FarmLoop._get_facing(lp) == "right", "视觉 invalid -> 用意图 right")

        print("⑥ 攻击锁委托")
        calls = []
        lp.facing_lock_s = 0.45
        lp.combat = SimpleNamespace(
            facing_snapshot=lambda: {"valid": True, "facing": "left"},
            lock_facing=lambda f, s: calls.append((f, s)))
        FarmLoop._lock_facing_during_attack(lp)
        chk(calls == [("left", 0.45)], f"锁定当前朝向 450ms ({calls})")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    if FAIL:
        print(f"\n视觉朝向+动作锁 FAIL ({len(FAIL)} 项)")
        return 1
    print("\n视觉朝向+动作锁 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
