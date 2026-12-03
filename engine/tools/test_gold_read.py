# -*- coding: utf-8 -*-
"""回归: 金币读数链路 (P3)

没有用户的金币截图，所以这里用**合成**的"暗底白字金币行"验证链路是否成立:
    slots 给出 gold_text 槽位 -> hudmask 白字归一 -> hudread 学/读 -> mesos 校验
"""
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2                                  # noqa: E402
import numpy as np                          # noqa: E402
from stats import mesos                     # noqa: E402
from vision import slots                    # noqa: E402
from vision.hudread import HudReader        # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


def render_gold(text, w=260, h=42):
    """暗色面板 + 白字金币行（模拟游戏 UI）"""
    im = np.full((h, w, 3), 42, np.uint8)
    cv2.rectangle(im, (2, 2), (w - 3, h - 3), (78, 66, 52), 1)
    cv2.putText(im, text, (14, h - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.62,
                (245, 245, 245), 2, cv2.LINE_AA)
    return im


print("=== 1) 槽位: 金币是帧级 ROI (枫记 FRAME_ROI.mesos) ===")
rois = {
    "hp_bar": {"x": 743 / 1920, "y": 1059 / 1080, "w": 165 / 1920,
               "h": 17 / 1080},
    "exp_bar": {"x": 1087 / 1920, "y": 1059 / 1080, "w": 163 / 1920,
                "h": 17 / 1080},
}
d = slots.derive(rois)
chk("gold_text" in d, "derive 里带 gold_text")
px = slots.slot_px(d, "gold_text", 1920, 1080)
chk(px is not None and px[0] > 1400 and px[1] > 400,
    f"gold 槽位在右下: {px}")

print("=== 1.5) 中性底闸门 (枫记 layout-locator 口径) ===")
fr_neutral = np.full((1080, 1920, 3), 60, np.uint8)
ratio, not_occluded = slots.occlusion(fr_neutral, rois)
chk(not_occluded is True and ratio > 0.9, f"中性面板 -> ok ({ratio})")
fr_color = fr_neutral.copy()
fr_color[1030:1080, 280:380] = (40, 120, 230)
ratio2, ok2 = slots.occlusion(fr_color, rois)
chk(ok2 is False, f"橙底铺满槽位 -> 判遮挡 ({ratio2})")

print("=== 2) 读数: 教 12345 -> 读 12345 ===")
TMP = "eval/_gold_t"
shutil.rmtree(TMP, ignore_errors=True)
os.makedirs(TMP)
r = HudReader(TMP)
img = render_gold("12345")
got, segs = r.learn(img, "12345", "gold_text", kind="auto")
chk(got >= 3, f"学到 {got} 个字形 ({segs} 段)")
v, c, info = r.read(img, "gold_text", kind="auto")
chk(v == 12345, f"读回 {v} (conf {c:.2f})")

print("=== 3) 换一个没教过的数 -> 不许瞎报 ===")
img2 = render_gold("98765")
v2, c2, info2 = r.read(img2, "gold_text", kind="auto")
chk(v2 is None, f"缺模板时不出值 (实际 {v2}, 原因 {info2.get('reason')})")

print("=== 4) 教齐数字后可读新数 ===")
for t in ("98765", "0123456789"):
    r.learn(render_gold(t), t, "gold_text", kind="auto")
v3, c3, _i3 = r.read(render_gold("9843"), "gold_text", kind="auto")
chk(v3 == 9843, f"读 9843 -> {v3}")

print("=== 5) 金币文本校验 (mesos) ===")
chk(mesos.parse_mesos_text("12,345") == 12345, "12,345 -> 12345")
chk(mesos.parse_mesos_text("12345 金币") == 12345, "带币种词 -> 12345")

print("=== 6) 落盘 + 重载 ===")
r.save()
r2 = HudReader(TMP)
chk(r2.read(render_gold("12345"), "gold_text", kind="auto")[0] == 12345,
    "重载后仍读 12345")

shutil.rmtree(TMP, ignore_errors=True)
print(f"\nGOLD READ TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)