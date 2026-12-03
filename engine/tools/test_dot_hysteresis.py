# -*- coding: utf-8 -*-
"""黄点平台归属 滞后规则测试 (V077 重写)

历史: 旧实现先做 y 的 EMA 平滑, 再按"高度差 <=6px 保持旧平台"做滞后 —— 结果
两条都出问题:
  · EMA 滞后 6~9px -> 下跳/走台阶后判不到平台 ("本来在P0吸附到其他平台");
  · 按高度差锁旧平台 -> 地铁图 6~8px 的真梯子爬上去还判在下面那条 -> 永远判不到达。
现在的规则: **纯几何就近 + 只在"几乎并列"(分数差 <=2px)时保持旧平台**。

[1] ±1px 抖动不翻平台
[2] 两个平台只差 4px 时, 分数差 <=2px 保持旧平台
[3] 分数差 >2px 时必须切过去 (该切就切, 不锁死)
[4] 真换层 (39px) 必须能切
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
os.chdir(ROOT)

from route.model import Platform, RouteMap  # noqa: E402
from test_loop_pause import _loop          # noqa: E402


def _loop_with(plats):
    rm = RouteMap("t")
    rm.snap = 10
    rm.platforms = plats
    lp = _loop()
    lp.route_map = rm
    lp._dot_plat = None
    return lp


def test_jitter_stable():
    lp = _loop_with([Platform(0, 0, 100, 41), Platform(1, 0, 100, 34),
                     Platform(2, 0, 100, 80)])
    ids = []
    for y in (40, 41, 41.5, 42, 40.5, 41):
        p = lp._dot_plat_of(50.0, float(y))
        ids.append(None if p is None else p.id)
    assert set(ids) == {0}, f"±1px 抖动翻平台: {ids}"
    print(f"[1] ±1px 抖动稳定 PASS {ids}")


def test_near_tie_hold():
    # 两条只差 4px: y=38.5 时上/下各差 1.5/2.5px, 分数差 1.0 -> 保持旧平台 p0
    lp = _loop_with([Platform(0, 0, 100, 41), Platform(1, 0, 100, 37)])
    assert lp._dot_plat_of(50.0, 41.0).id == 0
    p = lp._dot_plat_of(50.0, 38.5)
    assert p is not None and p.id == 0, f"近并列应保持 p0, 实得 {p}"
    print("[2] 近并列保持旧平台 PASS")


def test_clear_switch():
    # 差 4px 但分数差 4 > 2 -> 该切就切 (短梯子 6~8px 就靠这个)
    lp = _loop_with([Platform(0, 0, 100, 41), Platform(1, 0, 100, 37)])
    lp._dot_plat_of(50.0, 41.0)
    p = lp._dot_plat_of(50.0, 37.0)
    assert p is not None and p.id == 1, f"分数差大应切到 p1, 实得 {p}"
    print("[3] 分数差大 -> 切换 PASS")


def test_real_layer_switch():
    lp = _loop_with([Platform(0, 0, 100, 41), Platform(1, 0, 100, 34),
                     Platform(2, 0, 100, 80)])
    lp._dot_plat_of(50.0, 41.0)
    low = lp._dot_plat_of(50.0, 80.0)
    assert low is not None and low.id == 2, f"换层应切换, 实得 {low}"
    print("[4] 真换层可切换 PASS")


if __name__ == "__main__":
    test_jitter_stable()
    test_near_tie_hold()
    test_clear_switch()
    test_real_layer_switch()
    print("DOT HYSTERESIS TEST PASS")
