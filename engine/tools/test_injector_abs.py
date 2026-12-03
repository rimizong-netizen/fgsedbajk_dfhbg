# -*- coding: utf-8 -*-
"""绝对鼠标坐标回归: kmbox 的"从角落挪到 (x,y)"必须按**真实桌面分辨率**算。

踩过的坑: kmbox_universal 的 AbsoluteMouseConfig 默认 2560x1440, 而本机是
1920x1080 -> corner_random 的 4 个角里 3 个偏移量算错(挪过头被屏幕边缘裁掉) ->
点【连接】/点频道格子这类鼠标点击**落在别处**。键盘注入不受影响, 所以特别难查。

本测试不连盒子 (auto_connect=False + 假 socket), 只验数学与配置。
用法: python tools/test_injector_abs.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

import yaml  # noqa: E402
from kmbox_universal import KMBoxClient  # noqa: E402

from core.injector import _MOUSE_CORNERS, absolute_mouse_cfg  # noqa: E402


class _NoSock:
    """假 socket: 只满足 KMBoxClient 构造 (不真发网络包)"""

    def settimeout(self, *_a):
        pass

    def sendto(self, *_a, **_k):
        return 0

    def recvfrom(self, *_a, **_k):
        raise OSError("no network in test")

    def close(self):
        pass


def _client(cfg):
    return KMBoxClient("127.0.0.1", 1, "CA5B5C53", auto_connect=False,
                       absolute_mouse=cfg, socket_factory=_NoSock)


def _land(cfg, x, y, corner, real_w=1920, real_h=1080):
    """模拟"砸到角落 -> 按库算出的偏移量挪" -> 落点。

    关键: 角落位置由**真实屏幕**决定 (物理鼠标撞到屏幕边就停), 偏移量由 **cfg** 算。
    挪过头会被屏幕边缘裁掉 (clamp), 这正是"点歪"的成因。
    """
    c = _client(cfg)
    dx, dy = c._target_delta_from_corner(x, y, corner)
    fx, fy = _MOUSE_CORNERS[corner]
    cx = 0 if fx == 0 else real_w - 1
    cy = 0 if fy == 0 else real_h - 1
    return (max(0, min(real_w - 1, cx + dx)),
            max(0, min(real_h - 1, cy + dy)))


def main():
    dev = yaml.safe_load(open(os.path.join("config", "device.yaml"), encoding="utf-8"))
    cfg = absolute_mouse_cfg(dev)
    print(f"device.yaml -> 绝对鼠标 {cfg.screen_width}x{cfg.screen_height} "
          f"(库默认 2560x1440)")
    assert (cfg.screen_width, cfg.screen_height) == (1920, 1080), \
        f"必须按真实桌面分辨率: {cfg.screen_width}x{cfg.screen_height}"

    # 每个角落都要能精确落到目标 (±1px)
    for corner in _MOUSE_CORNERS:
        lx, ly = _land(cfg, 1138, 558, corner)
        assert abs(lx - 1138) <= 1 and abs(ly - 558) <= 1, \
            f"{corner} 落点错: ({lx},{ly}) 应为 (1138,558)"
    print("[1] 4 个角都能精确落到 (1138,558) PASS")

    # 用库默认分辨率 -> 3 个角会歪 (证明这个坑真实存在, 防回归)
    from kmbox_universal import AbsoluteMouseConfig
    wrong = [c for c in _MOUSE_CORNERS
             if abs(_land(AbsoluteMouseConfig(), 1138, 558, c)[0] - 1138) > 1
             or abs(_land(AbsoluteMouseConfig(), 1138, 558, c)[1] - 558) > 1]
    assert len(wrong) == 3, f"库默认 2560x1440 应有 3 个角算错, 实际 {wrong}"
    print(f"[2] 库默认 2560x1440 时 {wrong} 会点歪 (已避开) PASS")

    # device.yaml 没写 screen_w/h 时 -> 退回采集尺寸
    d2 = {"capture": {"size": [1600, 900]}, "kmbox": {}}
    c2 = absolute_mouse_cfg(d2)
    assert (c2.screen_width, c2.screen_height) == (1600, 900), c2
    print("[3] 未配 screen_w/h -> 退回 capture.size PASS")

    # 注入器实际用的是同一份配置
    print("INJECTOR ABS PASS")


if __name__ == "__main__":
    main()
