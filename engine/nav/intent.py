# -*- coding: utf-8 -*-
"""NavIntent —— Navigator 对外的**只读**快照（Step 1：只定义契约）

原则：只输出"物理约束 + 导航意图"，不暴露私有计时器；任何模块不得反写。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NavIntent:
    state: str = "IDLE"          # IDLE/WALK/LADDER/JUMP/DROP/PORTAL/TELEPORT
    phase: str | None = None     # TO_X/ACT/EDGE/CLIMB/WAIT
    in_transition: bool = False  # 正在跨平台动作(爬梯/跳/下跳)
    mid_air: bool = False        # 预期离地(_air, 含地面边缘/起跳宽限)
    airborne: bool = False       # 真的离地(仅 JUMP/DROP 且非地面边缘)
    on_ladder: bool = False      # 已挂上梯子
    ground_edge: bool = False    # 仍在地面的边缘段
    edge_critical: bool = False  # 下跳关键瞬间
    desired_move: str | None = None   # 'left'/'right'/None（后续步骤启用）
    desired_climb: str | None = None  # 'up'/'down'/None
    last_dir: str | None = None  # 最后一次真的按出去的方向
    paused: bool = False         # 外部注入的暂停提示
    combat_hold: bool = False    # 战斗请求的停步打窗口是否生效
    attack_forbidden: bool = False  # 此状态攻击会破坏动作(爬梯已挂/传送/瞬移)
    clear_before_action: bool = False  # 本步开始前是否要求先清怪
