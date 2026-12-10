# -*- coding: utf-8 -*-
"""战斗意图 (CombatController -> ActionArbiter 的**只读**快照)

Step 1 阶段只暴露目标状态机已有的事实; wants_hold / face_ready 等在 Step 4
把 loop 的停步打与转身门控收拢进来后才会被填上(当前保持默认值, 行为不变)。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CombatIntent:
    target_status: str = "searching"   # locked/missing/acquiring/searching
    has_target: bool = False
    can_attack: bool = False           # 当前目标可否出刀 (= actionable)
    desired_face: str | None = None    # 期望朝向 (Step 4 起启用)
    face_ready: bool = False           # 转身已完成可出刀 (Step 4 起启用)
    wants_hold: bool = False           # 请求停步打 (Step 4 起启用)
    hold_reason: str = ""
    suppress_attack: bool = False      # 过渡协同/爬梯受击抑制
    unreachable: bool = False          # 目标纵向不可达
    turn_guard_active: bool = False    # 刚转身, 方向键仍要拦 (Step 3a)
    owns_movement: bool = False        # 战斗是否拥有移动权 (Step 3b)
    route_first_attack: bool = True    # 路线优先: 战斗不冻结导航
