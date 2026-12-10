# -*- coding: utf-8 -*-
"""黄点定位滤波 (从 FarmLoop 抽出, 重构 Step 2c)

目前只搬"平台归属"这一纯几何判定(确定性、无 EMA 滞后), 后续把
抗丢帧/抗跳变/运动反馈也迁进来后, DotTracker 会成为完整组件
(对外只暴露 tick()/snapshot())。
"""
from __future__ import annotations


def assign_platform(platforms, snap, x, y, prev_plat=None, prev_tier=None):
    """-> (平台 or None, 档位字符串)。

    规则(与旧实现逐条等价):
      ① x 落在平台 ±max(3,snap) 内才考虑
      ② |dy| <= max(10, snap+4)
      ③ 打分 = |dy| + (黄点在平台上方超过 3px 时 +4)   —— 优先判"脚下那条"
      ④ 分层: 先只挑 x 真落在平台内(±1px)的; 没有才放宽到 snap
      ⑤ 滞后: 同一档且分数差 <=2px 时保持旧平台(防 ±1px 抖动翻平台)
    """
    tol = max(10.0, float(snap or 10) + 4.0)
    # x 方向容差用 route_map.snap(默认 10), 不能写死 3: 实测黄点(55,69) 与
    # 平台 p1 x[62,119] 差 7px 会被 3px 容差判"不在平台上" -> 连续 OFF_ROUTE。
    tol_x = max(3.0, float(snap or 10))

    def _collect(_tx):
        out = []
        for p in platforms:
            if not (float(p.x0) - _tx <= x <= float(p.x1) + _tx):
                continue
            _dy = float(p.y) - y          # >0: 平台在黄点下方
            if abs(_dy) > tol:
                continue
            out.append((abs(_dy) + (4.0 if _dy < -3.0 else 0.0), abs(_dy), p))
        return out

    cands = _collect(1.0)
    tier = "x-in"
    if not cands:
        cands = _collect(tol_x)
        tier = "x-out"
    if not cands:
        return (None, tier)
    cands.sort(key=lambda t: (t[0], t[1]))
    plat = cands[0][2]
    if (prev_plat is not None and plat.id != prev_plat.id
            and tier == (prev_tier or tier)
            and float(prev_plat.x0) - 3.0 <= x <= float(prev_plat.x1) + 3.0):
        _old_sc = None
        for _sc, _a, _p in cands:
            if _p.id == prev_plat.id:
                _old_sc = _sc
                break
        if _old_sc is not None and _old_sc - cands[0][0] <= 2.0:
            plat = prev_plat
    return (plat, tier)
