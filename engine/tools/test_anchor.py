# -*- coding: utf-8 -*-
"""V503: 02 多部件名字牌主锚点 (已移除旧双锚 NameTagDetector+灯泡)"""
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

from combat.controller import CombatController  # noqa: E402


class FakeInj:
    def tap(self, *a, **k):
        return True

    def key_down(self, *a, **k):
        return True

    def key_up(self, *a, **k):
        return True

    def hold(self, *a, **k):
        return True


def _tag():
    th, tw = 29, 88
    tag = np.zeros((th, tw, 3), np.uint8)
    tag[:] = (96, 60, 24)
    for i in range(5):
        cv2.rectangle(tag, (6 + i * 15, 6), (16 + i * 15, 22),
                      (245, 245, 245), -1)
    cv2.rectangle(tag, (0, 0), (tw - 1, th - 1), (20, 20, 20), 1)
    tag[4:8, 4:20] = (40, 180, 220)
    tag[20:24, 60:84] = (180, 40, 40)
    return tag


def _cc(path, offx=0.0, offy=-60.0, miss_max=3):
    cfg = {
        "macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
        "features": {}, "mob": {},
        "player": {
            "enabled": True, "name_template": path, "conf": 0.75,
            "offset_x": offx, "offset_y": offy, "miss_max": miss_max,
            "multipart_enabled": True, "multipart_anchor_color_min": 0.0,
            "multipart_full_scan_interval_s": 0.1,
        },
    }
    return CombatController(cfg, FakeInj(), None, random.Random(0))


def main():
    tag = _tag()
    th, tw = tag.shape[:2]
    tmp = tempfile.mkdtemp(prefix="anchor2_test_")
    p = os.path.join(tmp, "name.png")
    cv2.imwrite(p, tag)
    try:
        frame = np.full((300, 500, 3), 40, np.uint8)
        x, y = 200, 130
        frame[y:y + th, x:x + tw] = tag

        cc = _cc(p)
        assert cc.nt2 is not None and cc.nt2.enabled, "02 名字牌检测器应启用"
        cc.track_name(frame)
        exp_x, exp_y = x + tw / 2.0, y + th - 60.0
        assert cc._player_xy is not None
        assert abs(cc._player_xy[0] - exp_x) <= 2 and abs(cc._player_xy[1] - exp_y) <= 2, \
            (cc._player_xy, (exp_x, exp_y))
        assert cc._anchor_src == "name2", cc._anchor_src
        assert cc._name_miss == 0
        assert cc._name_box and cc._name_box.get("x") == x
        print("[1] 无 prior 全图重捕 + 角色锚点映射 PASS", cc._player_xy)

        cc_x = _cc(p, offx=37.0)
        cc_x.track_name(frame)
        assert abs(cc_x._player_xy[0] - (x + tw / 2.0 + 37.0)) <= 2, cc_x._player_xy
        assert abs(cc_x._player_xy[1] - exp_y) <= 2, cc_x._player_xy
        print("[2] 非零 offset_x 参与锚点映射 PASS", cc_x._player_xy)

        frame2 = np.full((300, 500, 3), 40, np.uint8)
        x2, y2 = 245, 150
        frame2[y2:y2 + th, x2:x2 + tw] = tag
        cc.track_name(frame2)
        ex2, ey2 = x2 + tw / 2.0, y2 + th - 60.0
        assert abs(cc._player_xy[0] - ex2) <= 2 and abs(cc._player_xy[1] - ey2) <= 2, \
            (cc._player_xy, (ex2, ey2))
        print("[3] prior 局部搜索跟随移动 PASS", cc._player_xy)

        empty = np.full((300, 500, 3), 40, np.uint8)
        for _ in range(cc.miss_max):
            cc.track_name(empty)
        assert cc._player_xy is None and cc._name_score is None, \
            "连续 miss_max 次应清空参考点"
        cw, ch = cc.ref_pt(frame)
        assert abs(cw - 250) < 1 and abs(ch - 150) < 1, (cw, ch)
        print("[4] 连续丢失 -> 清空锚点/回退画面中心 PASS")

        cc._nt2_full_next = 0.0
        cc.track_name(frame2)
        assert cc._player_xy is not None and cc._name_miss == 0, cc._player_xy
        print("[5] 字牌重新出现 -> 全图重捕恢复 PASS")

        pl = {"enabled": True, "name_template": p, "offset_x": 0.0,
              "offset_y": -60.0, "multipart_enabled": True,
              "multipart_anchor_color_min": 0.0}
        assert cc.rebuild_nt2(pl) is True
        assert cc._player_xy is None
        cc.track_name(frame)
        assert cc._player_xy is not None and cc._anchor_src == "name2"
        print("[6] rebuild_nt2 热更新 + 重新全图重捕 PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("ANCHOR TEST PASS")


if __name__ == "__main__":
    main()