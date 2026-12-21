# -*- coding: utf-8 -*-
"""角色参考点 双锚点 (名牌 + 头顶灯泡) 离线测试

用一个合成帧把两个模板贴到已知位置, 验证:
  [1] 两个都在 -> 自动标定灯泡偏移, 参考点取名牌(标定过的)推算值
  [2] 名牌被遮住 (模拟宠物压住) -> 改用灯泡, 参考点仍然对
  [3] 灯泡被遮住 -> 改用名牌
  [4] 两个都被遮 -> 保持上次位置 (不跳到画面中心)
  [5] 灯泡被误配到很远处 -> 一致性校验取离上次更近的名牌
"""
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from combat.controller import CombatController  # noqa: E402


class FakeInj:
    def tap(self, name, ms=95.0):
        return True

    def key_down(self, name):
        return True

    def key_up(self, name):
        return True

    def hold(self, name, ms):
        return True


def _pattern(w, h, seed):
    """固定种子的噪声块: 自相关峰值高 -> 适合当模板 (比文字还好匹配)"""
    rng = np.random.RandomState(seed)
    return rng.randint(0, 255, (h, w), dtype=np.uint8)


def _frame_with(name_pos=None, bulb_pos=None, name_t=None, bulb_t=None):
    f = np.full((300, 600, 3), 30, np.uint8)
    if name_pos is not None:
        x, y = name_pos
        h, w = name_t.shape
        f[y:y + h, x:x + w] = name_t[..., None]
    if bulb_pos is not None:
        x, y = bulb_pos
        h, w = bulb_t.shape
        f[y:y + h, x:x + w] = bulb_t[..., None]
    return f


def _cc(tmp, name_t, bulb_t, p_offx=0, p_offy=-60):
    name_p = os.path.join(tmp, "name.png")
    bulb_p = os.path.join(tmp, "bulb.png")
    cv2.imwrite(name_p, name_t)
    cv2.imwrite(bulb_p, bulb_t)
    cfg = {"macro": {"attack_interval_ms": 450, "attack_jitter": 0.18},
           "features": {}, "mob": {},
             "player": {"enabled": True, "name_template": name_p, "conf": 0.8,
                        "offset_x": p_offx, "offset_y": p_offy,
                        "bulb_template": bulb_p, "bulb_conf": 0.8,
                        "bulb_offset_x": 0, "bulb_offset_y": 0,
                        "multipart_enabled": False}}   # 本文件专测双锚兜底路径
    cc = CombatController(cfg, FakeInj(), None, random.Random(0))
    cc.p_offx = float(p_offx)
    cc.p_offy = float(p_offy)
    return cc


def main():
    name_t = _pattern(80, 16, 1)
    bulb_t = _pattern(12, 12, 2)
    NAME = (200, 100)      # 名牌左上角
    BULB = (240, 40)       # 灯泡左上角 (在名牌上方)
    tmp = tempfile.mkdtemp()
    cc = _cc(tmp, name_t, bulb_t)
    assert cc.namedet and cc.bulbdet, "两个模板都应加载"

    # [1] 两个都在 -> 自动标定 + 参考点 = 名牌推算值
    fr = _frame_with(NAME, BULB, name_t, bulb_t)
    cc.track_name(fr)
    want = (NAME[0] + 40.0, NAME[1] + 16.0 - 60.0)    # 名牌底部中心 + offset
    assert cc._player_xy is not None, "应定位到角色"
    assert abs(cc._player_xy[0] - want[0]) <= 2 and abs(cc._player_xy[1] - want[1]) <= 2, \
        (cc._player_xy, want)
    assert cc._anchor_src == "name", f"双锚点一致时应优先名牌: {cc._anchor_src}"
    assert cc.bulb_off is not None, "同帧命中应自动标定灯泡偏移"
    off = cc.bulb_off
    assert abs(off[0] - (want[0] - (BULB[0] + 6))) <= 2, off
    assert abs(off[1] - (want[1] - (BULB[1] + 6))) <= 2, off
    print(f"[1] 双锚点命中+自动标定 PASS  偏移=({off[0]:+.0f},{off[1]:+.0f})")

    # [1b] 非零 X 偏移也必须作用在底部中心锚点
    cc_x = _cc(tmp, name_t, bulb_t, p_offx=37, p_offy=-60)
    cc_x.track_name(fr)
    assert cc_x._player_xy is not None, "非零 X 偏移应定位到角色"
    assert abs(cc_x._player_xy[0] - (NAME[0] + 40.0 + 37)) <= 2, cc_x._player_xy
    assert abs(cc_x._player_xy[1] - want[1]) <= 2, cc_x._player_xy
    print(f"[1b] 非零X偏移 PASS  参考点={cc_x._player_xy}")

    # [2] 名牌被遮 (宠物压住) -> 改用灯泡, 参考点仍然对
    fr2 = _frame_with(None, BULB, name_t, bulb_t)
    cc.track_name(fr2)
    assert cc._anchor_src == "bulb", cc._anchor_src
    assert abs(cc._player_xy[0] - want[0]) <= 2 and abs(cc._player_xy[1] - want[1]) <= 2, \
        cc._player_xy
    print(f"[2] 名牌被遮 -> 用灯泡 参考点=({cc._player_xy[0]:.0f},{cc._player_xy[1]:.0f}) PASS")

    # [3] 灯泡被遮 -> 改用名牌
    fr3 = _frame_with(NAME, None, name_t, bulb_t)
    cc.track_name(fr3)
    assert cc._anchor_src == "name", cc._anchor_src
    print("[3] 灯泡被遮 -> 用名牌 PASS")

    # [4] 两个都被遮 -> 保持上次位置 (不跳画面中心)
    last = cc._player_xy
    for _ in range(3):
        cc.track_name(_frame_with(None, None, name_t, bulb_t))
    assert cc._player_xy == last, (cc._player_xy, last)
    assert cc._name_miss >= 3
    print("[4] 两个都被遮 -> 保持上次位置 PASS")

    # [5] 灯泡被误配到很远处 -> 一致性校验取离上次更近的名牌
    fr5 = _frame_with(NAME, (520, 250), name_t, bulb_t)
    cc.track_name(fr5)
    assert cc._anchor_src == "name", cc._anchor_src
    assert abs(cc._player_xy[0] - want[0]) <= 2, cc._player_xy
    print("[5] 灯泡误配 -> 校验取名牌 PASS")
    print("ANCHOR TEST PASS")


if __name__ == "__main__":
    main()
