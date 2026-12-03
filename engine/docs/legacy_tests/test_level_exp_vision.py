# -*- coding: utf-8 -*-
"""端到端: 视觉读等级/经验 -> 统计按**真实经验点数**算

不碰采集卡: 用合成帧 + 临时数字库
  1) 学 0-9 (模拟"你标定过一次")
  2) 在合成帧上画出 LV 数字与 EXP 数字, decision 的 _read_level_exp 能读出来
  3) StatsTracker 用 exp_value 累计 -> 经验点数/h 正确
"""
import os
import shutil
import sys

os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                          # noqa: E402
import numpy as np                  # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


TMP = os.path.join(ROOT, "eval", "_digits_e2e")
shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP)


def render(text, scale=0.6):
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), base = cv2.getTextSize(text, font, scale, 2)
    img = np.full((th + base + 10, tw + 10, 3), 26, np.uint8)
    cv2.putText(img, text, (5, 5 + th), font, scale, (240, 240, 240), 2,
                cv2.LINE_AA)
    return img


from vision import digits            # noqa: E402

ocr = digits.DigitOCR(TMP)
got, segs = ocr.learn(render("0123456789"), "0123456789")
chk(got == 10, f"学到 {got} 个字形")
digits._OCR = ocr                    # 让 decision 用这份

print("=== 1) decision: 按 ROI 读等级/经验 ===")
from farm.decision import Decision   # noqa: E402

# 造一块 1920x1080 的帧, 把数字画在 roi 位置上
frame = np.full((1080, 1920, 3), 30, np.uint8)
rois = {"level_text": {"x": 0.004, "y": 0.9580, "w": 0.048, "h": 0.026},
        "exp_text": {"x": 0.555, "y": 0.9570, "w": 0.145, "h": 0.026}}


def draw(roi, text):
    """把数字画进 ROI 里 (尺寸对齐, 别越界)"""
    x0 = int(roi["x"] * 1920)
    y0 = int(roi["y"] * 1080)
    rw = max(20, int(roi["w"] * 1920))
    rh = max(12, int(roi["h"] * 1080))
    im = render(text)
    # 只在放不下时裁一点, 不缩放 (缩放会把数字糊成一团)
    im = im[:max(6, rh - 4), :max(6, rw - 4)] if (im.shape[0] > rh - 4 or
                                                  im.shape[1] > rw - 4) else im
    h, w = im.shape[:2]
    frame[y0 + 2:y0 + 2 + h, x0 + 2:x0 + 2 + w] = im


draw(rois["level_text"], "101")
draw(rois["exp_text"], "1234567")

# 直接测 decision 的读数函数 (绕过锚点定位)
import types
d = Decision.__new__(Decision)
d._ocr = ocr
d._ocr_t = 0.0
d.ext = types.SimpleNamespace(rois=rois,
                              roi_px=lambda n, wx, wy: (
                                  int(rois[n]["x"] * 1920),
                                  int(rois[n]["y"] * 1080),
                                  max(4, int(rois[n]["w"] * 1920)),
                                  max(4, int(rois[n]["h"] * 1080))))
d.level = None
d.exp_value = None
lv, ev = d._read_level_exp(frame, 0, 0)
chk(lv == 101, f"读到等级 {lv}")
chk(ev == 1234567, f"读到经验值 {ev}")

print("=== 2) 统计用真实点数 ===")
from stats.tracker import StatsTracker   # noqa: E402

tr = StatsTracker({"stats": {"level": 100, "meso_per_pickup": 100}})
t = 1.0
tr.tick({"exp": 0.2, "exp_value": 1000000, "level": 101, "gate": True},
        "图A", now=t)
for i in range(300):                        # 5 分钟, 经验 +600/秒
    t += 1.0
    tr.tick({"exp": 0.2 + i * 0.0001, "exp_value": 1000000 + i * 600,
             "level": 101, "gate": True}, "图A", now=t)
sn = tr.snapshot()
chk(sn["level"] == 101, f"等级来自视觉: {sn['level']}")
chk(sn["exp_points_total"] > 0,
    f"累计经验点数 {sn['exp_points_total']:.0f}")
_ph = sn["exp_points_per_hour"]
chk(_ph and _ph > 0, f"经验点数/h = {_ph:,.0f}")

print("=== 3) 读不到时不瞎算 ===")
tr2 = StatsTracker({"stats": {"level": 50}})
t2 = 1.0
tr2.tick({"exp": 0.1, "exp_value": None, "gate": True}, "图B", now=t2)
for i in range(120):
    t2 += 1.0
    tr2.tick({"exp": 0.1 + i * 0.001, "exp_value": None, "gate": True},
             "图B", now=t2)
s2 = tr2.snapshot()
chk(s2["exp_points_per_hour"] is None, "没读到数字 -> 不给出点数/h")
chk(s2["exp_per_hour"] is not None, "退回百分比口径")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\nLEVEL&EXP VISION TEST {'PASS' if all(ok) else 'FAIL'} "
      f"({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)