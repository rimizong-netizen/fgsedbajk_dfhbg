# -*- coding: utf-8 -*-
"""导航意图 (Navigator -> ActionArbiter 的**只读**快照)

设计原则:
  · 只输出"物理约束 + 导航意图", 不暴露私有计时器
  · 任何模块不得反写这里; 需要外部影响时走 set_paused_hint()/set_combat_hold()
  · 纯值对象(冻结), 可以跨线程读取(攻击线程只读)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NavIntent:
    state: str = "IDLE"          # IDLE/WALK/LADDER/JUMP/DROP/PORTAL/TELEPORT
    phase: str | None = None     # TO_X/ACT/EDGE/CLIMB/WAIT
    in_transition: bool = False  # 正在做跨平台动作 (爬梯/跳/下跳)
    mid_air: bool = False        # 预期离地 (_air, 含地面边缘/起跳宽限)
    airborne: bool = False       # 真的离地 (仅 JUMP/DROP 且非地面边缘)
    on_ladder: bool = False      # 已挂上梯子
    ground_edge: bool = False    # 仍在地面上的边缘段 (= 旧 ground_edge_move)
    edge_critical: bool = False  # 下跳关键瞬间 (= 旧 drop_critical)
    desired_move: str | None = None    # 'left'/'right'/None (Step 3 起启用)
    desired_climb: str | None = None   # 'up'/'down'/None   (Step 3 起启用)
    last_dir: str | None = None  # 最后一次"真的按出去"的方向
    paused: bool = False         # 外部注入的暂停提示 (门禁/挂机暂停)
    combat_hold: bool = False    # 战斗请求的"停步打"窗口是否生效
    attack_forbidden: bool = False  # 此状态攻击会破坏动作(爬梯已挂/传送/瞬移)
    clear_before_action: bool = False  # 本步开始前是否要求先清怪(过渡保护)
