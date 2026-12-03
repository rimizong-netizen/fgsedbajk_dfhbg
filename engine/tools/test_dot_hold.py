# -*- coding: utf-8 -*-
"""黄点抗丢失 / 抗跳变 回归测试 (V078)

实机故障:
  · 角色标记被怪物/特效挡住一两帧 -> feed 返回 None -> [dot] 黄点丢失 -> 门禁暂停;
  · 小地图右边缘的装饰黄块被选中 -> 坐标跳到 x≈273 (平台外) -> "不在路线平台上"。
规则:
  · 丢失 <=0.8s -> 沿用上次位置 (死算), 不报丢;
  · 一帧跳 >26px -> 先当噪声, 连续 3 帧都跳才认 (真传送/被击飞)。
"""
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop  # noqa: E402


class _FakePP:
    """按队列返回 feed() 结果"""

    def __init__(self, seq):
        self.seq = list(seq)
        self.i = 0

    def feed(self, hit):
        pos, ok = self.seq[min(self.i, len(self.seq) - 1)]
        self.i += 1
        return pos, ok


def _loop(seq):
    lp = FarmLoop.__new__(FarmLoop)
    lp._dot_lock = threading.RLock()
    lp._dot_hold = None
    lp._dot_last_ok_t = 0.0
    lp._dot_jump_n = 0
    lp._dot_n = 0
    lp.dot_hz = 0.0
    lp._dot_t0 = 0.0
    lp._dot = None
    lp._dot_hit = None
    lp._dot_rx = None
    lp._dot_ry = None
    lp._dot_asc = -1.0
    lp._dot_plat = None
    lp._dot_route = None
    lp.route_map = None            # 非路线模式: 只测 hold/jump 逻辑
    lp.patrol_on = False
    lp.ppoint = _FakePP(seq)
    return lp


def main():
    # [1] 正常一帧 -> 有位置
    lp = _loop([((100, 50), True)])
    lp._update_dot(None, {"x": 100, "y": 50})
    assert lp._dot == (100, 50), lp._dot
    print("[1] 正常帧 PASS", lp._dot)

    # [2] 短暂丢失 (<0.8s) -> 沿用上次位置, 不报丢
    lp = _loop([((100, 50), True), (None, False)])
    lp._update_dot(None, {"x": 100, "y": 50})
    lp._update_dot(None, None)
    assert lp._dot == (100, 50), f"短丢失应沿用上次位置, 实得 {lp._dot}"
    print("[2] 短丢失沿用 PASS", lp._dot)

    # [3] 长时间丢失 (>0.8s) -> 必须报丢 (不能一直骗自己)
    lp = _loop([((100, 50), True), (None, False)])
    lp._update_dot(None, {"x": 100, "y": 50})
    lp._dot_last_ok_t -= 1.2                     # 模拟已经过去 1.2s
    lp._update_dot(None, None)
    assert lp._dot is None, f"长丢失应报 None, 实得 {lp._dot}"
    print("[3] 长丢失报丢 PASS")

    # [4] 单帧跳到图外 -> 当噪声忽略
    lp = _loop([((100, 50), True), ((273, 66), True)])
    lp._update_dot(None, {"x": 100, "y": 50})
    lp._update_dot(None, {"x": 273, "y": 66})
    assert lp._dot == (100, 50), f"单帧跳变应忽略, 实得 {lp._dot}"
    print("[4] 单帧跳变忽略 PASS", lp._dot)

    # [5] 连续 3 帧都跳 -> 认 (真传送/被击飞)
    lp = _loop([((100, 50), True)] + [((273, 66), True)] * 3)
    lp._update_dot(None, {"x": 100, "y": 50})
    for _ in range(3):
        lp._update_dot(None, {"x": 273, "y": 66})
    assert lp._dot == (273, 66), f"连续跳变应接受, 实得 {lp._dot}"
    print("[5] 连续跳变接受 PASS", lp._dot)

    # [6] 小步移动不受影响 (每帧 5px)
    lp = _loop([((100 + 5 * i, 50), True) for i in range(6)])
    seen = []
    for i in range(6):
        lp._update_dot(None, {"x": 100 + 5 * i, "y": 50})
        seen.append(lp._dot)
    assert seen[-1] == (125, 50), f"正常移动被拦: {seen}"
    print("[6] 正常移动不受影响 PASS", seen[-1])

    print("DOT HOLD TEST PASS")


if __name__ == "__main__":
    main()
