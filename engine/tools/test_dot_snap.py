# -*- coding: utf-8 -*-
"""黄点 -> 平台归属 回归测试 (V077 吸附重写)

实机故障: 黄点 (199,49) 正对着平台 p0 (x[31,233] y=49), 日志却报
`不在路线平台上 [最近平台 0 ... Δy=-0 Δx=0]` -> 门禁反复暂停, 用户看到
"本来在 P0 吸附到其他平台"。

根因: 旧实现先对 y 做 EMA 平滑再 +2 去 snap, 容差只有 snap(10px)。
下跳/走台阶那一帧 y 跳 10~14px, EMA 只走 35% -> 平滑值滞后 6~9px,
+2 之后超出容差 -> snap 返回 None。
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from farm.loop import FarmLoop                      # noqa: E402
from route.model import Platform, RouteMap          # noqa: E402


class _Stub:
    def __init__(self, rm):
        self.route_map = rm
        self._dot_plat = None


def _mk():
    rm = RouteMap(name="t")
    rm.snap = 10
    # 地铁一号线1区 的真实形状 (简): p0 底层长平台, p1 上层窄平台
    rm.platforms = [Platform(id=0, x0=31, x1=233, y=49),
                    Platform(id=1, x0=150, x1=210, y=41),
                    Platform(id=2, x0=60, x1=110, y=34)]
    st = _Stub(rm)
    return st, types.MethodType(FarmLoop._dot_plat_of, st)


def main():
    st, f = _mk()

    # [1] 实机故障点: 正对平台却判 None (旧实现)
    p = f(199, 49)
    assert p is not None and p.id == 0, f"[1] (199,49) 应吸附 p0, 实得 {p}"
    print("[1] 正对平台 (199,49) -> p0 PASS")

    # [2] 黄点比地面低 6px (标记画在脚下) 仍应吸附 p0
    p = f(199, 55)
    assert p is not None and p.id == 0, f"[2] 实得 {p}"
    print("[2] 低 6px (199,55) -> p0 PASS")

    # [3] 站在上层 p1 的线上 -> p1 (不能因为 p0 更近就串层)
    st._dot_plat = None                                 # 独立场景: 没有历史平台
    p = f(190, 41)
    assert p is not None and p.id == 1, f"[3] 实得 {p}"
    print("[3] 站在 p1 线上 (190,41) -> p1 PASS")

    # [4] y 大幅跳变后立刻回来: 不能有 EMA 滞后 (旧实现会滞后 6~9px)
    st._dot_plat = None
    for y in (49, 62, 49, 63, 49):
        p = f(199, y)
        assert p is not None and p.id == 0, f"[4] y={y} 实得 {p}"
    print("[4] y 跳变 49<->62 无滞后 PASS")

    # [5] 真离线 (x 超出平台范围 39px) -> None
    st._dot_plat = None
    p = f(272, 56)
    assert p is None, f"[5] 实得 {p}"
    print("[5] x 超范围 (272,56) -> None PASS")

    # [6] 近并列(分数差 <=2px)保持旧平台; 差距大就必须切 (短梯子 6~8px 靠这个)
    st._dot_plat = st.route_map.platforms[1]            # 上次 p1 (y=41)
    p = f(190, 39)                                      # 贴着 p1 的线 -> 仍是 p1
    assert p is not None and p.id == 1, f"[6a] 实得 {p}"
    st._dot_plat = st.route_map.platforms[1]            # 上次 p1
    p = f(190, 48)                                      # 落到 p0 上 -> 必须切过去
    assert p is not None and p.id == 0, f"[6b] 实得 {p}"
    st._dot_plat = st.route_map.platforms[2]            # 上次 p2 (y=34)
    p = f(80, 49)                                       # 换到 p0
    assert p is not None and p.id == 0, f"[6c] 实得 {p}"
    print("[6] 近并列保持 / 差距大切换 PASS")

    print("DOT SNAP TEST PASS")


if __name__ == "__main__":
    main()
