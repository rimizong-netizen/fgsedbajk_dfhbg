# -*- coding: utf-8 -*-
"""V4/02 名字牌多部件 + 颜色指纹检测器自检（离线，不碰采集卡）"""
import os
import random
import shutil
import sys
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.nametag2 import PlayerTagLocator                 # noqa: E402

FAIL = []


def chk(cond, msg):
    print(("  [OK] " if cond else "  [!!] ") + msg)
    if not cond:
        FAIL.append(msg)


def make_tag():
    th, tw = 29, 88
    tag = np.zeros((th, tw, 3), np.uint8)
    tag[:] = (96, 60, 24)                    # BGR 深蓝底
    for i in range(5):
        x = 6 + i * 15
        cv2.rectangle(tag, (x, 6), (x + 10, 22), (245, 245, 245), -1)
    cv2.rectangle(tag, (0, 0), (tw - 1, th - 1), (20, 20, 20), 1)
    tag[4:8, 4:20] = (40, 180, 220)
    tag[20:24, 60:84] = (180, 40, 40)
    return tag


def make_cfg(path):
    return {"name_template": path, "conf": 0.75,
            "multipart_part_conf": 0.55, "multipart_full_lo_conf": 0.50,
            "multipart_vote_radius_px": 6, "multipart_min_votes": 2,
            "multipart_search_pad_px": 120, "multipart_topk": 3,
            "multipart_w_score": 1.0, "multipart_w_color": 0.7,
            "multipart_w_center": 0.35}


def main():
    tag = make_tag()
    tmp = tempfile.mkdtemp(prefix="tag2_test_")
    try:
        p = os.path.join(tmp, "name.png")
        cv2.imwrite(p, tag)
        loc = PlayerTagLocator(make_cfg(p))
        chk(loc.enabled and len(loc.parts) == 6,
            f"enabled={loc.enabled} 部件数={len(loc.parts)} (6 个重叠分区)")
        chk(loc.color_enabled, "HSV 颜色指纹提取成功")
        H, W = 300, 500
        x, y = 200, 130
        frame = np.full((H, W, 3), 40, np.uint8)
        frame[y:y + 29, x:x + 88] = tag

        h = loc.locate(frame)
        chk(h.found and h.bbox == (x, y, 88, 29) and h.score > 0.95,
            f"整牌全图定位: {h.as_dict()}")
        chk(h.color_score > 0.8, f"颜色指纹匹配 {h.color_score:.2f}")

        h2 = loc.locate(frame, prev=(x, y))
        chk(h2.found and h2.bbox == (x, y, 88, 29) and h2.votes >= 2,
            f"局部窗口子部件投票: votes={h2.votes} src={h2.source}")

        frame_occ = frame.copy()
        frame_occ[y:y + 29, x + 44:x + 88] = (30, 30, 30)   # 遮掉右半
        h3 = loc.locate(frame_occ, prev=(x, y))
        chk(h3.found and abs(h3.center[0] - (x + 44)) <= 2
            and abs(h3.center[1] - (y + 14.5)) <= 2,
            f"右半遮挡后子部件投票仍定位: {h3.as_dict()}")
        chk(h3.votes >= 2 and h3.votes < 6,
            f"遮挡后只剩部分部件投票（votes={h3.votes}）")

        # 两个同样的名牌：选离画面中心近的那个
        frame2 = np.full((H, W, 3), 40, np.uint8)
        frame2[130:159, 60:148] = tag
        cx, cy = 250, 150
        frame2[cy:cy + 29, cx:cx + 88] = tag
        h4 = loc.locate(frame2)
        chk(h4.found and h4.bbox == (cx, cy, 88, 29),
            f"多人候选按中心先验选自己: {h4.bbox}")

        # 近中心但颜色不对（另一个玩家/不同名牌色）-> 选颜色匹配的远一点候选
        hsv = cv2.cvtColor(tag, cv2.COLOR_BGR2HSV)
        hsv[:, :, 0] = (hsv[:, :, 0].astype(int) + 60) % 180
        decoy = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        frame3 = np.full((H, W, 3), 40, np.uint8)
        frame3[130:159, 60:148] = tag                     # 正确但略远
        frame3[cy:cy + 29, cx:cx + 88] = decoy             # 居中但颜色不同
        h5 = loc.locate(frame3)
        chk(h5.found and h5.bbox == (60, 130, 88, 29),
            f"颜色指纹排除居中异色名牌: {h5.bbox} color={h5.color_score}")

        # CombatController 并行接线：只观测，不改旧锚点
        from combat.controller import CombatController

        class FakeInj:
            def tap(self, *a, **k):
                return True

        cfg = {"macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
               "features": {}, "mob": {}, "player": make_cfg(p)}
        cfg["player"].update({"multipart_enabled": True, "enabled": True,
                              "name_template": p, "conf": 0.75})
        cc = CombatController(cfg, FakeInj(), None, random.Random(0))
        seen = []
        _orig = cc.nt2.locate

        def _spy(fr, prev=None):
            seen.append(fr is frame)
            return _orig(fr, prev)

        cc.nt2.locate = _spy
        cc.track_name(frame)
        s1 = cc.nametag2_snapshot()
        chk(seen == [False], "track_name 先拷贝采集帧，检测器读的是同一帧副本")
        chk(s1["enabled"] and s1["scans"] == 1 and s1["hits"] == 1
            and s1["last"] and s1["last"]["found"]
            and cc._anchor_src == "name2",
            f"首拍无 prior 全图重捕并接管锚点: {s1} src={cc._anchor_src}")
        cc.track_name(frame)
        s2 = cc.nametag2_snapshot()
        chk(s2["scans"] == 2 and s2["hits"] == 2 and cc._anchor_src == "name2",
            f"第二拍局部 prior 继续命中: {s2}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAIL:
        print(f"\n名字牌多部件检测 FAIL ({len(FAIL)} 项)")
        return 1
    print("\n名字牌多部件+颜色指纹 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
