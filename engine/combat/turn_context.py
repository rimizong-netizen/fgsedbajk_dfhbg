# -*- coding: utf-8 -*-
"""TurnContext: 转身门控的注入依赖 (Step 4b 从 FarmLoop 抽出)

把"要怎么转身"需要的外部依赖一次性注入, 这样 face_gate() 不再读 loop 私有字段。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TurnContext:
    prim: object                       # Primitives (walk_tap(..., force=True))
    set_facing: object                 # callable(dir)
    guard_turn: object                 # callable(seconds)
    face_first: bool = True
    face_first_dead_zone: float = 10.0
    face_turn_ms: float = 110.0
    face_settle_s: float = 0.08
    target_facing_dead_zone: float = 6.0
    target_turn_tap_ms: float = 90.0
    target_turn_guard_s: float = 0.0
