# -*- coding: utf-8 -*-
"""黄点 -> 平台归属（纯几何，无状态；Step 7 从 FarmLoop 搬出）

规则（与搬迁前逐字符等价）:
  ① 分层: 先只在"x 真落在平台内(±1px)"里挑(tier=x-in), 找不到才放宽到 snap(tier=x-out)
  ② y 容差: |平台y - 黄点y| <= max(10, snap+4)
  ③ 非对称(N5): 平台明显在黄点"头顶"(dy < -6)直接丢弃 —— 起跳时黄点会被上层小台阶吸走
  ④ 打分: |dy| + (dy < -3 时 +4) —— 优先判"脚下那条"
  ⑤ 滞后(N1): 同档且旧平台分数与最优差 <= 4.5px 时保持旧平台 (防 x 重叠+y 差 11px 时互翻)
  ⑥ 空中冻结(N4): mid_air/airborne 时沿用上次平台, 不重新吸附
"""

SNAP_DEFAULT = 10.0
TOL_MIN = 10.0
TOL_PAD = 4.0
TOL_X_MIN = 3.0
ABOVE_DOT_MAX = -6.0      # N5: 平台最多允许在黄点上方 6px
PENALTY_BAND = 3.0        # dy < -3 加罚分
PENALTY = 4.0
TIER_X_IN = 1.0
HYSTERESIS_PX = 4.5       # N1
HYST_X_SLACK = 3.0


def assign_platform(rm, x, y, prev_plat=None, prev_tier=None,
                    mid_air=False, airborne=False):
    """-> (plat | None, tier | None)"""
    if rm is None or x is None or y is None:
        return None, None
    # ⑥ 空中冻结: 跳弧上的黄点不可信
    if (mid_air or airborne) and prev_plat is not None:
        return prev_plat, prev_tier
    try:
        x = float(x)
        y = float(y)
    except (TypeError, ValueError):
        return None, None
    snap = float(getattr(rm, "snap", SNAP_DEFAULT))
    tol = max(TOL_MIN, snap + TOL_PAD)
    tol_x = max(TOL_X_MIN, snap)

    def _collect(_tx):
        out = []
        for p in rm.platforms:
            if not (float(p.x0) - _tx <= x <= float(p.x1) + _tx):
                continue
            dy = float(p.y) - y          # >0: 平台在黄点下方
            if abs(dy) > tol:
                continue
            if dy < ABOVE_DOT_MAX:       # ③ N5 非对称容差
                continue
            out.append((abs(dy) + (PENALTY if dy < -PENALTY_BAND else 0.0), abs(dy), p))
        return out

    cands = _collect(TIER_X_IN)           # ① 分层
    tier = "x-in"
    if not cands:
        cands = _collect(tol_x)
        tier = "x-out"
    if not cands:
        return None, None
    cands.sort(key=lambda t: (t[0], t[1]))
    plat = cands[0][2]
    # ⑤ 滞后: 同档 + 几乎并列 + 旧平台仍在脚下附近
    if (prev_plat is not None and plat.id != prev_plat.id
            and tier == (prev_tier or tier)
            and float(prev_plat.x0) - HYST_X_SLACK <= x <= float(prev_plat.x1) + HYST_X_SLACK):
        old_sc = None
        for sc, _a, p in cands:
            if p.id == prev_plat.id:
                old_sc = sc
                break
        if old_sc is not None and old_sc - cands[0][0] <= HYSTERESIS_PX:
            plat = prev_plat
    return plat, tier
