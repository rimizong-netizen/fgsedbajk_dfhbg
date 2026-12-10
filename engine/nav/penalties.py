# -*- coding: utf-8 -*-
"""规划层账本: 边惩罚 / 目标拉黑 / 死梯 (从 Navigator 抽出, 重构 Step 5a)

只做记账, 不做规划决策:
  · add_edge_fail(key, unit_cost, max_fails) -> (n, penalty)
  · clear_edge(key)                           走通一条边 -> 清惩罚与失败计数
  · mark_ladder_dead(eid)                     连续失败的梯子: 压 1e6 让 find_route 真绕开
  · blacklist_goal(i, until) / expire_goals(now) / reset_goals()
  · decay(now)                                每 60s 减半 + 失败计数 -1
"""
from __future__ import annotations

DECAY_S = 60.0
MIN_KEEP = 1.0
DEAD_COST = 1e6


class PenaltyBook:
    def __init__(self, decay_s: float = DECAY_S, min_keep: float = MIN_KEEP,
                 dead_cost: float = DEAD_COST):
        self.penalties: dict = {}      # {(kind, id): 附加成本}
        self.edge_fails: dict = {}     # {(kind, id): 连续失败次数}
        self.dead_ladders: set = set()
        self.bad_goals: set = set()
        self.bad_until: dict = {}      # {目标下标: 到期时刻}
        self.decay_s = float(decay_s)
        self.min_keep = float(min_keep)
        self.dead_cost = float(dead_cost)
        self._t_decay = 0.0

    # ---------------- 衰减 ----------------
    def decay(self, now: float):
        """到点就把惩罚减半、失败计数 -1; 返回 (衰减前条数, 衰减后条数)。"""
        if now - self._t_decay < self.decay_s:
            return (len(self.penalties), len(self.penalties))
        self._t_decay = now
        before = len(self.penalties)
        for k in list(self.penalties):
            self.penalties[k] *= 0.5
            if self.penalties[k] < self.min_keep:
                del self.penalties[k]
        for k in list(self.edge_fails):
            self.edge_fails[k] -= 1
            if self.edge_fails[k] <= 0:
                del self.edge_fails[k]
        return (before, len(self.penalties))

    # ---------------- 边失败 / 走通 ----------------
    def add_edge_fail(self, key, unit_cost: float, max_fails: int):
        """+1 次失败; 到上限才真正压惩罚。返回 (次数, 当前惩罚值)。"""
        if key is None:
            return (0, 0.0)
        self.edge_fails[key] = int(self.edge_fails.get(key, 0)) + 1
        n = self.edge_fails[key]
        if n >= int(max_fails):
            self.penalties[key] = n * float(unit_cost)
        return (n, float(self.penalties.get(key, 0.0)))

    def clear_edge(self, key) -> None:
        if key is None:
            return
        self.edge_fails.pop(key, None)
        self.penalties.pop(key, None)

    def mark_ladder_dead(self, eid) -> bool:
        """连续失败的梯子: 本次会话绕开 (penalties 必须一起压, 否则重规划还会选中)。"""
        try:
            eid = int(eid)
        except Exception:                          # noqa: BLE001
            return False
        self.dead_ladders.add(eid)
        self.penalties[("ladder", eid)] = self.dead_cost
        return True

    def ladder_fail(self, key, max_fails: int) -> bool:
        """梯子边失败到上限 -> 标记死梯。返回 True = 本次刚标记。"""
        if key is None or key[0] != "ladder":
            return False
        if int(self.edge_fails.get(key, 0)) != int(max_fails):
            return False
        return self.mark_ladder_dead(key[1])

    # ---------------- 目标拉黑 ----------------
    def blacklist_goal(self, i: int, until: float) -> None:
        self.bad_until[int(i)] = float(until)
        self.bad_goals.add(int(i))

    def expire_goals(self, now: float):
        """返回本次到期解黑的目标下标列表。"""
        out = [i for i, t in list(self.bad_until.items()) if t <= now]
        for i in out:
            self.bad_until.pop(i, None)
            self.bad_goals.discard(i)
        return out

    def reset_goals(self) -> None:
        self.bad_goals.clear()
        self.bad_until.clear()

    def is_goal_bad(self, i: int) -> bool:
        return int(i) in self.bad_goals

    def goals_all_bad(self, n: int) -> bool:
        return n > 0 and len(self.bad_goals) >= n

    def snapshot(self) -> dict:
        return {"penalties": len(self.penalties), "edge_fails": len(self.edge_fails),
                "dead_ladders": sorted(self.dead_ladders), "bad_goals": sorted(self.bad_goals)}
