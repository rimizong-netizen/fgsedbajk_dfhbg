# -*- coding: utf-8 -*-
"""M6c 小地图角色点 离线自测 (合成帧, 不碰硬件/不碰 UI)

覆盖:
  [1] detect 黄点候选: 单点命中/双点取优(面积优先,2026-10-08 实机标定)/无黄 None/面积越界过滤
  [2] feed 两帧确认: 首帧不确认 -> 二帧确认; 断档重计; 位移超限重计
  [3] align_base 底图对齐: 等尺直映 / 底图⊂裁剪 / 裁剪⊂底图 / 互斥 -1
  [4] crop ROI 变换 (锚点原点 + 窗口相对矩形, 与 Extractor.roi_px 同约定)
  [5] 平台门禁: 确认黄点 -> RouteMap.snap_point 归属平台
"""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from route import RouteMap  # noqa: E402
from vision.marker import PlayerPoint, align_base  # noqa: E402


def _crop(w=120, h=60):
    return np.full((h, w, 3), (40, 40, 40), np.uint8)


def _dot(img, x, y, r=3, color=(0, 220, 255)):
    cv2.circle(img, (x, y), r, color, -1)


def t1_detect():
    pp = PlayerPoint({})
    # 单点
    c = _crop()
    _dot(c, 60, 30)
    hit = pp.detect(c)
    assert hit is not None, "黄点应命中"
    assert abs(hit["x"] - 60) <= 2 and abs(hit["y"] - 30) <= 2, hit
    assert hit["area"] >= 4 and 0.55 <= hit["score"] <= 1.0, hit
    assert hit["candidates"] == 1, hit
    # 双点: 面积优先 (实机标定: 怀旧服标记=十字形+地面黏连 circ≈0.05,
    # 圆度优先会输给 15px 灯光/高光圆点 -> 大者胜, score 仅并列打破)
    c2 = _crop()
    _dot(c2, 20, 45, r=3)
    cv2.rectangle(c2, (80, 10), (115, 13), (0, 220, 255), -1)   # 36x4 面积大
    hit2 = pp.detect(c2)
    assert hit2 is not None and hit2["candidates"] == 2, hit2
    assert abs(hit2["x"] - 97.5) <= 3 and abs(hit2["y"] - 11.5) <= 3, hit2
    assert hit2["area"] > 50 and hit2["score"] < 0.5, hit2
    # 无黄
    assert pp.detect(_crop()) is None, "无黄应 None"
    # 面积越界: 过大色块 (装饰) 不算候选
    c3 = _crop(160, 80)
    cv2.rectangle(c3, (10, 10), (150, 70), (0, 220, 255), -1)
    assert pp.detect(c3) is None, "超大黄块应被 max_area 过滤"
    # 空/过小
    assert pp.detect(None) is None
    assert pp.detect(np.zeros((4, 4, 3), np.uint8)) is None
    print("[1] detect PASS  单点/双点取优/无黄/面积过滤")


def t2_two_frame():
    pp = PlayerPoint({"confirm_frames": 2, "tol_px": 6})
    hit = lambda x, y: {"x": float(x), "y": float(y)}
    pos, ok = pp.feed(None)
    assert pos is None and not ok
    pos, ok = pp.feed(hit(50, 20))
    assert pos == (50.0, 20.0) and not ok, "首帧不确认"
    pos, ok = pp.feed(hit(51, 21))       # 位移 sqrt(2) <= 6
    assert ok and pos == (51.0, 21.0), "二帧确认"
    assert pp.confirmed == (51.0, 21.0)
    # 断档 (miss) -> 重计
    pos, ok = pp.feed(None)
    assert pos is None and not ok and pp.confirmed is None
    pp.feed(hit(50, 20))
    pos, ok = pp.feed(hit(50, 20))
    assert ok
    # 位移超限 -> 重计 (新位置需再攒两帧)
    pos, ok = pp.feed(hit(80, 20))       # 30px > 6px
    assert not ok, "位移超限不应确认"
    pos, ok = pp.feed(hit(80, 21))
    assert ok, "新位置二帧后应确认"
    pp.reset()
    assert pp.confirmed is None
    print("[2] two-frame PASS  首帧不确认/断档重计/位移超限重计")


def t3_align():
    # 等尺 -> 直接映射
    a = np.zeros((40, 60, 3), np.uint8)
    dx, dy, s = align_base(a, a.copy())
    assert (dx, dy) == (0, 0) and s == 1.0, (dx, dy, s)
    # 底图 ⊂ 裁剪: 底图贴在 (25, 12)
    big = np.random.RandomState(0).randint(0, 255, (80, 120, 3), np.uint8)
    base = big[12:12 + 40, 25:25 + 60].copy()
    dx, dy, s = align_base(big, base)
    assert (dx, dy) == (25, 12) and s > 0.99, (dx, dy, s)
    # 裁剪 ⊂ 底图 -> 负偏移
    dx2, dy2, s2 = align_base(base, big)
    assert (dx2, dy2) == (-25, -12) and s2 > 0.99, (dx2, dy2, s2)
    # 互斥 (一维超一维欠)
    dx3, dy3, s3 = align_base(np.zeros((50, 60, 3), np.uint8),
                              np.zeros((40, 90, 3), np.uint8))
    assert s3 == -1.0, (dx3, dy3, s3)
    # 空输入
    assert align_base(None, a)[2] == -1.0
    print("[3] align PASS  等尺/正偏移/负偏移/互斥")


def t4_crop():
    # 独立 rois (不依赖仓库 config 状态): 窗口 1366x795, minimap 相对矩形
    import tempfile
    p = os.path.join(tempfile.mkdtemp(), "rois.yaml")
    with open(p, "w", encoding="utf-8") as f:
        f.write("window: {size: [1366, 795]}\n"
                "rois: {minimap: {x: 0.1, y: 0.2, w: 0.05, h: 0.1}}\n")
    pp = PlayerPoint({}, rois_path=p)
    assert pp._roi is not None and pp._win == (1366, 795)

    class Dec:
        box = (100, 50, 1366, 795)

    frame = np.full((1080, 1920, 3), (10, 10, 10), np.uint8)
    wx = int(100 + 0.1 * 1366)      # 236
    wy = int(50 + 0.2 * 795)        # 209
    ww = int(0.05 * 1366)           # 68
    wh = int(0.1 * 795)             # 79
    _dot(frame, wx + ww // 2, wy + wh // 2)   # ROI 内小黄点 (面积在阈内)
    c = pp.crop(frame, Dec())
    assert c is not None and c.shape[:2] == (wh, ww), None if c is None else c.shape
    hit = pp.detect(c)
    assert hit is not None, "ROI 内黄块应检出"
    # 无锚点 -> None
    class Dec2:
        box = None
    assert pp.crop(frame, Dec2()) is None
    print(f"[4] crop PASS  ROI={ww}x{wh}@({wx},{wy}) 与 roi_px 同约定")


def t5_platform_gate():
    """确认黄点 -> snap_point 归属平台 (麦嘟嘟: '黄点不在路线的平台上')"""
    rm = RouteMap("gate")
    rm.add_platform(10, 200, 90)
    rm.add_platform(20, 120, 60)
    rm.add_ladder(50, 60, 50, 90)
    pp = PlayerPoint({"confirm_frames": 2})
    hit = lambda x, y: {"x": float(x), "y": float(y)}
    pp.feed(hit(60, 91))
    pos, ok = pp.feed(hit(61, 91))
    assert ok
    p = rm.snap_point(*pos)
    assert p is not None and p.y == 90, p
    # 空中 (不在任何平台 snap 距离内) -> None (启动拒绝依据)
    assert rm.snap_point(60, 45) is None
    # 平台范围外
    assert rm.snap_point(300, 91) is None
    print(f"[5] platform gate PASS  黄点(61,91)->平台{p.id}")


if __name__ == "__main__":
    t1_detect()
    t2_two_frame()
    t3_align()
    t4_crop()
    t5_platform_gate()
    print("PLAYER POINT PASS")
