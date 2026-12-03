# -*- coding: utf-8 -*-
"""色彩空间 / 选优 回归测试 (V093)

用户提示: "注意色彩空间的坑 (BGR vs RGB)"。

[1] BGR 帧能检出黄点; 同一数组按 RGB 解释 (R/B 互换) 必须检不出
[2] 小地图地形(棕黄, H≈25)面积远大于黄点 -> 仍必须选中黄点 (亮黄核心优先)
[3] 血条通道顺序自检: 正常 BGR 无警告; R/B 互换报警告
[4] 血条掩膜开运算不影响填充率
[5] 生产代码无 cv2.imshow / waitKey / namedWindow

注: 不用固定坐标断言真实截图 (frames/test_last.png 会被运行期覆盖), 全部用合成图,
结论稳定且可读。
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.marker import PlayerPoint  # noqa: E402

# 角色标记: 亮黄核心 #ffff88 (BGR) —— H 落在黄域外, 靠"核心"并入掩膜
DOT = (136, 255, 255)
# 小地图地形: 棕黄, H≈25 正好落在黄域内, 面积很大 -> 老代码会选中它
TERRAIN = (60, 98, 150)


def _scene(h=100, w=170, dot_bgr=DOT):
    crop = np.full((h, w, 3), 20, np.uint8)
    crop[8:72, 8:152] = TERRAIN            # 大片地形 (会污染 HSV 黄域)
    crop[48:53, 60:65] = dot_bgr           # 角色黄点 (5x5)
    return crop


def main():
    pp = PlayerPoint(cfg={})

    # [1] BGR 正确 / RGB 反序必须失败
    hit = pp.detect(_scene())
    assert hit is not None, "BGR 黄点没检出"
    assert abs(hit["x"] - 62) < 3 and abs(hit["y"] - 50) < 3, hit
    print(f"[1a] BGR 黄点检出 PASS (x={hit['x']:.1f} y={hit['y']:.1f})")

    rgb = _scene(dot_bgr=DOT[::-1])        # R/B 互换 -> 蓝色
    assert pp.detect(rgb) is None, "通道顺序反了还能检出 -> 说明混用了 RGB"
    print("[1b] 通道顺序反了 -> 检不出 PASS")

    # [2] 地形抢面积: 老代码按面积最大会选中地形; 有核心 -> 精确命中黄点
    hit2 = pp.detect(_scene())
    assert abs(hit2["x"] - 62) < 3 and abs(hit2["y"] - 50) < 3, hit2
    print(f"[2] 地形面积远大于黄点仍选中黄点 PASS "
          f"(x={hit2['x']:.1f} y={hit2['y']:.1f} area={hit2['area']})")

    # [3] 血条通道顺序体检
    from vision.extractor import _probe_extractor, check_bgr_order
    frame = np.zeros((1080, 1920, 3), np.uint8)
    ex = _probe_extractor()
    x, y, w, h = ex.roi_px("hp_bar", 0, 0)
    frame[y:y + h, x:x + w] = (30, 40, 220)
    assert check_bgr_order(frame, 0, 0) == "", check_bgr_order(frame, 0, 0)
    frame2 = np.zeros_like(frame)
    frame2[y:y + h, x:x + w] = (220, 40, 30)
    warn = check_bgr_order(frame2, 0, 0)
    assert warn and "RGB" in warn, warn
    print(f"[3] 血条通道顺序自检 PASS ({warn[:22]}…)")

    # [4] 开运算不改填充率
    from vision.extractor import _color_mask, _mask_open
    bar = np.zeros((14, 300, 3), np.uint8)
    bar[:, :150] = (30, 40, 220)
    bar[3, 160] = (30, 40, 220)
    raw = _color_mask(bar, "red").mean()
    opn = _mask_open(_color_mask(bar, "red")).mean()
    assert abs(raw - opn) < 0.02, (raw, opn)
    print(f"[4] 血条开运算不影响填充率 PASS (raw={raw:.3f} open={opn:.3f})")

    # [5] 生产代码无 GUI 调用
    bad = []
    _prod = ("vision", "combat", "farm", "ui", "core", "route")
    for dirpath, _dirnames, filenames in os.walk("."):
        _rel = os.path.relpath(dirpath, ".")
        if _rel.split(os.sep)[0] not in _prod:
            continue
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            p = os.path.join(dirpath, fn)
            try:
                src = open(p, encoding="utf-8").read()
            except OSError:
                continue
            for pat in ("cv2.imshow", "cv2.waitKey", "cv2.namedWindow"):
                if pat in src:
                    bad.append(f"{p}:{pat}")
    assert not bad, f"生产代码里有 GUI 调用: {bad}"
    print("[5] 无 cv2.imshow/waitKey/namedWindow PASS")

    print("COLOR SPACE TEST PASS")


if __name__ == "__main__":
    main()
