# -*- coding: utf-8 -*-
"""V4/05 全局战斗状态机（P1：只读聚合，不改现有控制流）

BotState 管理宏观生命周期：IDLE / PATROLLING / APPROACHING / ATTACKING /
LOOTING / UNSTUCK / ATTACK_ONLY_WAIT。当前阶段只根据既有模块的只读信号派生
状态并记录迁移，不持有动作权、不打断导航/攻击线程；后续 P2+ 再把优先级、
平台巡逻阶段与恢复阶梯接进来。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class BotState(str, Enum):
    IDLE = "IDLE"
    PATROLLING = "PATROLLING"
    APPROACHING = "APPROACHING"
    ATTACKING = "ATTACKING"
    LOOTING = "LOOTING"
    UNSTUCK = "UNSTUCK"
    ATTACK_ONLY_WAIT = "ATTACK_ONLY_WAIT"


@dataclass(frozen=True)
class CombatStateSnapshot:
    state: BotState
    reason: str
    since: float
    updated_at: float
    target_status: str = ""
    nav_phase: str = ""
    attack_box: bool = False
    paused: bool = False
    attack_only: bool = False
    loot: bool = False
    unstuck: bool = False

    def as_dict(self) -> dict:
        return {
            "state": self.state.value, "reason": self.reason,
            "since": float(self.since), "updated_at": float(self.updated_at),
            "target_status": self.target_status, "nav_phase": self.nav_phase,
            "attack_box": bool(self.attack_box), "paused": bool(self.paused),
            "attack_only": bool(self.attack_only), "loot": bool(self.loot),
            "unstuck": bool(self.unstuck),
        }


class CombatFSM:
    def __init__(self, log=None):
        self.state = BotState.IDLE
        self.reason = "init"
        self.since = 0.0
        self.updated_at = 0.0
        self._attack_hold_until = 0.0
        self._snap = CombatStateSnapshot(
            state=BotState.IDLE, reason="init", since=0.0, updated_at=0.0)
        self._log = log

    def observe(self, now: float, *, running: bool = True,
                paused: bool = False, unstuck: bool = False,
                loot: bool = False, attack_only: bool = False,
                target_fresh: bool = False, in_attack_box: bool = False,
                approach: bool = False, target_status: str = "",
                nav_phase: str = "") -> CombatStateSnapshot:
        """根据一组只读信号推进状态（优先级：停止/暂停 > 脱困 > 攻击 > 拾取 >
        靠近 > 仅攻击待命 > 巡逻）。只记录迁移，不执行动作。"""
        if target_fresh and in_attack_box:
            self._attack_hold_until = now + 0.35
        if not running:
            new, why = BotState.IDLE, "stopped"
        elif paused:
            new, why = BotState.IDLE, "paused"
        elif unstuck:
            new, why = BotState.UNSTUCK, "unstuck_recovery"
        elif target_fresh and in_attack_box:
            new, why = BotState.ATTACKING, "fresh_target_in_attack_box"
        elif self.state == BotState.ATTACKING and now < self._attack_hold_until:
            new, why = BotState.ATTACKING, "attack_reacquire_grace"
        elif loot:
            new, why = BotState.LOOTING, "pickup_active"
        elif target_fresh and approach and not attack_only:
            new, why = BotState.APPROACHING, "target_outside_attack_box"
        elif attack_only:
            new, why = BotState.ATTACK_ONLY_WAIT, "stand_farm_or_no_patrol"
        else:
            new, why = BotState.PATROLLING, "patrol_or_nav"
        prev = self.state
        if new != prev:
            self.state = new
            self.reason = why
            self.since = now
            if self._log is not None:
                try:
                    self._log(f"[fsm] {prev.value} -> {new.value} ({why})")
                except Exception:  # noqa: BLE001
                    pass
        self.updated_at = now
        self._snap = CombatStateSnapshot(
            state=new, reason=why, since=self.since, updated_at=now,
            target_status=str(target_status or ""),
            nav_phase=str(nav_phase or ""),
            attack_box=bool(in_attack_box), paused=bool(paused),
            attack_only=bool(attack_only), loot=bool(loot),
            unstuck=bool(unstuck))
        return self._snap

    def snapshot(self) -> CombatStateSnapshot:
        return self._snap
