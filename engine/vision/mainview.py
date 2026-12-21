# -*- coding: utf-8 -*-
"""V4/02 主视口结果与方向性攻击盒（几何基础）

MainViewResult 是不可变数据载体：视觉/锚点线程一组字段打包，战斗与 UI 消费副本。
攻击盒按 02 公式：
  朝右 attack = (Px-behind_x, Py-reach_y_up, reach_x+behind_x, reach_y_up+reach_y_down)
  朝左 attack = (Px-reach_x, Py-reach_y_up, reach_x+behind_x, reach_y_up+reach_y_down)
rear_attack_box 是反方向镜像盒（用于“身后怪只需转身就能打”的判定）；
skirmish 盒是贴身近侧的前/后窄盒（远程拉扯决策）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class AttackBoxes:
    attack: Optional[tuple] = None
    rear_attack: Optional[tuple] = None
    front_skirmish: Optional[tuple] = None
    rear_skirmish: Optional[tuple] = None


def make_attack_boxes(px, py, facing, reach_x, reach_y_up, reach_y_down,
                      behind_x=40.0, skirmish_near=60.0) -> AttackBoxes:
    if facing not in ("left", "right"):
        facing = "right"
    px, py = float(px), float(py)
    rx = max(0.0, float(reach_x))
    up = max(0.0, float(reach_y_up))
    dn = max(0.0, float(reach_y_down))
    bh = max(0.0, float(behind_x))
    near = max(0.0, float(skirmish_near))
    y0 = int(round(py - up))
    h = int(round(up + dn))
    w = int(round(rx + bh))
    if facing == "right":
        attack = (int(round(px - bh)), y0, w, h)
        rear = (int(round(px - rx)), y0, w, h)
        front_skirmish = (int(round(px)), y0, int(round(near)), h)
        rear_skirmish = (int(round(px - near)), y0, int(round(near)), h)
    else:
        attack = (int(round(px - rx)), y0, w, h)
        rear = (int(round(px - bh)), y0, w, h)
        front_skirmish = (int(round(px - near)), y0, int(round(near)), h)
        rear_skirmish = (int(round(px)), y0, int(round(near)), h)
    return AttackBoxes(attack=attack, rear_attack=rear,
                       front_skirmish=front_skirmish,
                       rear_skirmish=rear_skirmish)


@dataclass(frozen=True)
class MainViewResult:
    player_found: bool = False
    player_pos: Optional[tuple] = None          # (px, py) 角色身体中心
    player_bbox: Optional[tuple] = None         # (x, y, w, h) 参考身体框（由锚点推导）
    feature_bbox: Optional[tuple] = None        # 匹配到的名字牌框 (x, y, w, h)
    facing_direction: str = "right"
    facing_confidence: float = 0.0
    is_facing_locked: bool = False
    attack_box: Optional[tuple] = None
    rear_attack_box: Optional[tuple] = None
    front_skirmish_box: Optional[tuple] = None
    rear_skirmish_box: Optional[tuple] = None
    monsters: list = field(default_factory=list)
    locked_target: Optional[dict] = None
    proc_time_ms: float = 0.0
    timestamp: float = 0.0

    def as_dict(self) -> dict:
        return {
            "player_found": bool(self.player_found),
            "player_pos": self.player_pos,
            "player_bbox": self.player_bbox,
            "feature_bbox": self.feature_bbox,
            "facing_direction": self.facing_direction,
            "facing_confidence": float(self.facing_confidence),
            "is_facing_locked": bool(self.is_facing_locked),
            "attack_box": self.attack_box,
            "rear_attack_box": self.rear_attack_box,
            "front_skirmish_box": self.front_skirmish_box,
            "rear_skirmish_box": self.rear_skirmish_box,
            "monsters": list(self.monsters),
            "locked_target": dict(self.locked_target)
            if self.locked_target is not None else None,
            "proc_time_ms": float(self.proc_time_ms),
            "timestamp": float(self.timestamp),
        }
