# -*- coding: utf-8 -*-
"""路线编辑器「微调」离线测试 (对齐麦嘟嘟 btn_map_nudge_*)

[1] 绳梯: 左右/上下微调 (1px)
[2] 平台: 移动后挂在它上面的梯子端点自动同步 (y0/y1 = 上下平台 y)
[3] 平台端点伸缩 (左端/右端, 且不会缩到 <3px)
[4] 撤销: 微调可回滚
"""
import os
import queue
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from route.model import RouteMap  # noqa: E402
from ui.app import KingsmanUI      # noqa: E402


def main():
    app = KingsmanUI(queue.Queue())
    # 页面改成懒构建: 路线页要显示过才有 v_rt_* 等控件
    app._goto_page("地图路径规划")
    app.root.update()
    rm = RouteMap("nudge_test")
    p0 = rm.add_platform(10, 60, 50)     # 下平台
    p1 = rm.add_platform(10, 60, 30)     # 上平台
    ld = rm.add_ladder(30, 30, 30, 50)   # 连接 p1(上) / p0(下)
    app.rt_map = rm
    app._rt_sel = ("ladder", ld.id)

    app._rt_nudge(1, 0)
    assert ld.x == 31, ld.x
    app._rt_nudge(0, -1)
    assert (ld.y0, ld.y1) == (29, 49), (ld.y0, ld.y1)
    print(f"[1] 绳梯微调 PASS  x={ld.x} y=[{ld.y0},{ld.y1}]")

    app._rt_sel = ("platform", p1.id)
    app._rt_nudge(0, 2)
    assert p1.y == 32, p1.y
    assert ld.y0 == 32, f"梯子上端没跟着平台走: {ld.y0}"
    print(f"[2] 平台移动 + 梯子同步 PASS  p1.y={p1.y} ld.y0={ld.y0}")

    app._rt_sel = ("platform", p0.id)
    app._rt_resize("left", -2)
    app._rt_resize("right", 1)
    assert (p0.x0, p0.x1) == (8, 61), (p0.x0, p0.x1)
    app._rt_resize("left", 999)          # 不能缩到 <=3px
    assert p0.x1 - p0.x0 >= 3, (p0.x0, p0.x1)
    print(f"[3] 端点伸缩 PASS  [{p0.x0},{p0.x1}]")

    before = p0.x1
    app._rt_resize("right", -1)
    app._rt_undo_fn()
    assert app.rt_map.platform(p0.id).x1 == before, "撤销没回滚"
    print(f"[4] 撤销 PASS  x1={app.rt_map.platform(p0.id).x1}")

    app.root.destroy()
    print("NUDGE TEST PASS")


if __name__ == "__main__":
    main()
