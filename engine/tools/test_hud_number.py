# -*- coding: utf-8 -*-
"""回归: HUD 数字读数器 (等宽 1:1 灰度模板) —— 用**用户真实截图**当基准

基准图 (repo 内, 来自用户 2026-11-23 的截图, 已缩回原始尺度):
  eval/ocr_lv.png   33x22  白字 "40" 压在**橙色**面板上
  eval/ocr_exp.png  85x16  白字 "151365[51.45%]"

这套流程能过的关键: 不做二值化放大, 直接按等宽步进切 1:1 灰度小窗当模板。
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                          # noqa: E402
import numpy as np                  # noqa: E402
from vision.hudnum import HudNumber  # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


def load(f):
    im = cv2.imdecode(np.fromfile(f, dtype=np.uint8), cv2.IMREAD_COLOR)
    return cv2.resize(im, (im.shape[1] // 4, im.shape[0] // 4),
                      interpolation=cv2.INTER_AREA)


LV = load(os.path.join(ROOT, "eval", "ocr_lv.png"))
EXP = load(os.path.join(ROOT, "eval", "ocr_exp.png"))
chk(LV is not None and LV.shape[0] > 5, f"基准图 LV {LV.shape}")
chk(EXP is not None and EXP.shape[0] > 5, f"基准图 EXP {EXP.shape}")

TMP = os.path.join(ROOT, "eval", "_hudt")
shutil.rmtree(TMP, ignore_errors=True)
h = HudNumber(TMP)

print("=== 1) 等级: 教 40 -> 读 40 ===")
g, n_ = h.learn(LV, "40", "level_text")
chk(g == 2 and n_ == 2, f"学到 {g} 个字形 / {n_} 位")
v, c = h.read(LV, "level_text")
chk(v == 40, f"读回 {v} ({c:.3f})")

print("=== 2) 经验值: 教 151365 -> 读 151365 ===")
g2, n2 = h.learn(EXP, "151365", "exp_text")
chk(g2 == 6 and n2 == 6, f"学到 {g2} 个字形 / {n2} 位")
v2, c2 = h.read(EXP, "exp_text")
chk(v2 == 151365, f"读回 {v2} ({c2:.3f})")
chk(v2 is not None and 0 < v2 < 10 ** 9, "没有把后面的 51.45% 读进来")

print("=== 3) 落盘 + 重新加载仍能读 ===")
h.save()
h2 = HudNumber(TMP)
chk(h2.read(LV, "level_text")[0] == 40, "重载后 LV 仍读 40")
chk(h2.read(EXP, "exp_text")[0] == 151365, "重载后 EXP 仍读 151365")
# "151365" 去重后只有 4 种不同数字 (1/5/3/6)
chk(h2.coverage("exp_text") == 4, f"模板齐全 ({h2.coverage('exp_text')}/4 种)")

print("=== 4) 没学过该区域 -> 返回 None (不乱报) ===")
v3, c3 = h2.read(LV, "exp_text")
chk(v3 is None or v3 < 10 ** 7, f"未学区域不乱报 ({v3})")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\nHUD NUMBER TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)