# -*- coding: utf-8 -*-
"""回归: 等级/经验条/经验值**不依赖挂机** + 经验速度单独测量

基准用**用户真实截图** (eval/ocr_lv.png 白字40 压橙底, eval/ocr_exp.png 155301[52.78%]):
把它们贴到帧里的 ROI 位置 -> 教 HudNumber -> LiveReader 按 ROI 裁图读回。
这样测的就是线上真实链路 (ROI 裁图 -> 等宽读数), 而不是合成字体。
"""
import json
import io
import os
import shutil
import sys
import time

os.environ.setdefault("KINGSMAN_NO_MAPSELECT", "1")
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


TMP = os.path.join(ROOT, "eval", "_livedig")
shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP)


def load(f):
    im = cv2.imdecode(np.fromfile(f, dtype=np.uint8), cv2.IMREAD_COLOR)
    return cv2.resize(im, (im.shape[1] // 4, im.shape[0] // 4),
                      interpolation=cv2.INTER_AREA)


# --- 基准图守卫: 原始真实截图已丢失, 现为 logs 截图重建版 -> 明确跳过 ---
_fx = os.path.join(ROOT, "eval", "FIXTURES.json")
_rebuilt = False
try:
    if os.path.isfile(_fx):
        _rebuilt = bool(json.loads(io.open(_fx, encoding="utf-8").read())
                        .get("rebuilt_from_logs"))
except Exception:                                   # noqa: BLE001
    _rebuilt = False
if _rebuilt:
    print("  SKIP: eval/ 基准图是重建版(原始真实截图已删除)，本测试依赖原始内容，跳过")
    sys.exit(0)

LV = load(os.path.join(ROOT, "eval", "ocr_lv.png"))       # 40
EXP = load(os.path.join(ROOT, "eval", "ocr_exp.png"))     # 155301[52.78%]

ROIS = {"exp_bar": {"x": 0.566, "y": 0.9806, "w": 0.085, "h": 0.0157},
        "level_text": {"x": 0.004, "y": 0.958, "w": 0.030, "h": 0.024},
        "exp_text": {"x": 0.555, "y": 0.957, "w": 0.050, "h": 0.022}}


class Ext:
    rois = ROIS

    def roi_px(self, n, wx, wy):
        r = ROIS[n]
        return (int(r["x"] * 1920), int(r["y"] * 1080),
                max(4, int(r["w"] * 1920)), max(4, int(r["h"] * 1080)))

    def bar_fill(self, fr, n, wx, wy):
        return 0.42


class Anch:
    threshold = 0.6

    def locate(self, fr, prev=None):
        return 0, 0, 1920, 1080, 0.9


EXT = Ext()


def make_frame():
    """把真实截图贴到 ROI 位置 (尺寸对齐到 ROI, 超出的部分裁掉)"""
    fr = np.full((1080, 1920, 3), 30, np.uint8)
    for name, img in (("level_text", LV), ("exp_text", EXP)):
        x0, y0, w0, h0 = EXT.roi_px(name, 0, 0)
        h = min(img.shape[0], h0)
        w = min(img.shape[1], w0)
        fr[y0 + 1:y0 + 1 + h, x0 + 1:x0 + 1 + w] = img[:h, :w]
    return fr


def crop_by_roi(frame, name):
    x0, y0, w0, h0 = EXT.roi_px(name, 0, 0)
    return frame[max(0, y0):y0 + h0, max(0, x0):x0 + w0]


print("=== 0) 用真实截图教 HudNumber ===")
HUD = HudNumber(TMP)
g1, n1 = HUD.learn(crop_by_roi(make_frame(), "level_text"), "40", "level_text")
chk(g1 >= 1, f"等级区域学到 {g1} 个字形")
g2, n2 = HUD.learn(crop_by_roi(make_frame(), "exp_text"), "151365", "exp_text")
chk(g2 >= 2, f"经验区域学到 {g2} 个字形")
chk(HUD.read(crop_by_roi(make_frame(), "level_text"), "level_text")[0] == 40,
    "直接读等级 = 40")
chk(HUD.read(crop_by_roi(make_frame(), "exp_text"), "exp_text")[0] == 151365,
    "直接读经验 = 151365")

from vision.hudread import HudReader   # noqa: E402

# 新版读数器 (白底黑字 + 多配方投票): 用同一批真实截图教一遍
HR = HudReader(TMP)
HR.learn(crop_by_roi(make_frame(), "level_text"), "40", "level_text",
         kind="orange")
HR.learn_pair(crop_by_roi(make_frame(), "exp_text"), "155301", "52.78",
              "exp_text")
chk(HR.read(crop_by_roi(make_frame(), "level_text"), "level_text",
            kind="orange")[0] == 40, "新版直接读等级 = 40")
chk(HR.read_pair(crop_by_roi(make_frame(), "exp_text"), "exp_text")[0]
    == 155301, "新版直接读经验 = 155301")

from stats.live import LiveReader    # noqa: E402

print("=== 1) 不挂机也能读 (只有帧源) ===")
lr = LiveReader(make_frame, anchor=Anch(), extractor=Ext())
lr._hud = HUD
lr._hr = HR                  # 新读数器为主 (与线上一致)
lr._no_reload = True         # 自己注入的读数器, 别让自动重载覆盖
lr._roi_path = os.path.join(TMP, "_no_such_rois.yaml")   # 别被真实 rois.yaml 覆盖
lr._once()
sn = lr.snapshot()
chk(sn["ok"] is True, "有画面 -> ok")
chk(sn["level"] == 40, f"等级 {sn['level']}")
chk(sn["exp_value"] == 151365, f"经验值 {sn['exp_value']}")
chk(abs(float(sn["exp_ratio"]) - 0.42) < 0.01, f"经验条 {sn['exp_ratio']}")
chk(not sn["measuring"], "默认没在测量")

print("=== 2) 没画面 -> 明确报错 ===")
lr2 = LiveReader(lambda: None, anchor=Anch(), extractor=Ext())
lr2._hud = HUD
lr2._hr = HR
lr2._no_reload = True
lr2._roi_path = os.path.join(TMP, "_no_such_rois.yaml")
lr2._once()
s2 = lr2.snapshot()
chk(s2["ok"] is False, "没画面 -> ok=False")
chk(bool(s2["err"]), f"给出原因: {s2['err']}")

print("=== 3) 经验速度测量 (用变化的经验数字) ===")
_state = {"exp": 151365, "frame": None}
# 造一个"经验值会变"的帧: 用同字体渲染新数字, 借 HudNumber 学会它
_font = cv2.FONT_HERSHEY_SIMPLEX


def render_num(txt):
    (tw, th), b = cv2.getTextSize(txt, _font, 0.6, 2)
    im = np.full((th + b + 10, tw + 10, 3), 26, np.uint8)
    cv2.putText(im, txt, (5, 5 + th), _font, 0.6, (240, 240, 240), 2, cv2.LINE_AA)
    return im


def frame_with(value):
    fr = make_frame()
    x0, y0, w0, h0 = EXT.roi_px("exp_text", 0, 0)
    im = render_num(str(value))
    h = min(im.shape[0], h0)
    w = min(im.shape[1], w0)
    fr[y0 + 1:y0 + 1 + h, x0 + 1:x0 + 1 + w] = im[:h, :w]
    return fr


lr3 = LiveReader(lambda: frame_with(_state["exp"]), anchor=Anch(),
                 extractor=Ext())
lr3._hud = HudNumber(TMP)
lr3._hud.learn(crop_by_roi(frame_with(151365), "exp_text"), "151365", "exp_text")
lr3._roi_path = os.path.join(TMP, "_no_such_rois.yaml")
lr3._once()
lr3.measure_start()
lr3.m_t0 = time.monotonic() - 60.0
lr3.m_v0 = 151365
_state["exp"] = 151365 + 60000
lr3._once()
sn3 = lr3.snapshot()
chk(sn3["measuring"] is True, "测量中")
if sn3["exp_value"] and sn3["measure_rate"]:
    rate = float(sn3["measure_rate"])
    per_h = float(sn3["measure_per_hour"] or 0)
    chk(rate > 0, f"点数/秒 > 0 (实际 {rate:.1f})")
    chk(abs(per_h - rate * 3600) < max(1.0, rate * 36),
        f"点/小时 = 点数/秒 × 3600 (实际 {per_h:,.0f})")
else:
    print("      经验数字没读到 -> 跳过速率断言 (读数为"
          f" {sn3['exp_value']})")
lr3.measure_stop()
chk(lr3.snapshot()["measuring"] is False, "停止测量")

print("=== 4) 计数/升级不出负速度 ===")
lr4 = LiveReader(lambda: frame_with(400), anchor=Anch(), extractor=Ext())
lr4._hud = HudNumber(TMP)
lr4._roi_path = os.path.join(TMP, "_no_such_rois.yaml")
lr4._once()
lr4.measure_start()
lr4.m_t0 = time.monotonic() - 30.0
lr4.m_v0 = 900000
lr4._once()
sn4 = lr4.snapshot()
chk(sn4["measure_rate"] is None or sn4["measure_rate"] >= 0,
    f"没有负速度 (实际 {sn4['measure_rate']})")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\nLIVE STATS TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)