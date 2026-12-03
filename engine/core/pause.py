# -*- coding: utf-8 -*-
"""暂停来源 (对齐 KING `pause(holder=来源)/resume(holder=来源)`)

KING 寻路把所有"停手"统一成一套来源登记: `pause(holder)` 记下是谁在暂停,
`resume(holder)` **只允许同一来源恢复自己** (原注释: "外部暂停优先于攻击冷却")。
只要有任一来源活跃:
  - 不许按方向键 (movement gate)
  - 攻击线程跳过攻击 (attack gate)

为什么不用一个 bool: 多个来源会互相覆盖 —— A(门禁丢帧)暂停后 B(拟人化冷却)又暂停,
B 先恢复就把 A 的暂停也解了; 反过来 A 松了方向键、B 又把方向键按回去。
来源登记 + TTL 让"谁暂停的谁恢复"变成结构性保证, 不靠调用顺序。
"""
from __future__ import annotations

import time


class PauseHolders:
    """暂停来源登记表 (线程安全: 只有 dict 的增删改, 由 GIL 保证原子性)"""

    def __init__(self) -> None:
        self._until: dict[str, float] = {}   # holder -> 解除时刻 (inf = 需显式 resume)

    # ---------- 登记 / 解除 ----------
    def pause(self, holder: str, seconds: float | None = None) -> None:
        """登记暂停来源。seconds=None -> 需显式 resume() 才解除; 否则自动过期。

        重复 pause 同来源 = 刷新 (TTL 类来源每 tick 刷新即可保持活跃)。
        """
        self._until[str(holder)] = (float("inf") if not seconds
                                    else time.monotonic() + float(seconds))

    def resume(self, holder: str) -> bool:
        """解除**自己的**来源; 返回本次是否真的解除 (未登记过 -> False)"""
        return self._until.pop(str(holder), None) is not None

    def resume_all(self) -> list[str]:
        gone = sorted(self._until)
        self._until.clear()
        return gone

    # ---------- 查询 ----------
    def _prune(self, now: float) -> None:
        for k in [k for k, v in self._until.items() if v <= now]:
            del self._until[k]

    def active(self, now: float | None = None) -> list[str]:
        now = time.monotonic() if now is None else now
        self._prune(now)
        return sorted(self._until)

    def held(self, holder: str, now: float | None = None) -> bool:
        return str(holder) in self.active(now)

    def is_paused(self, now: float | None = None) -> bool:
        return bool(self.active(now))

    def text(self, now: float | None = None) -> str:
        a = self.active(now)
        return ",".join(a) if a else "-"
