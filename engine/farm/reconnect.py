# -*- coding: utf-8 -*-
"""掉线检测 (从 FarmLoop._tick_disconnect 抽出, 重构 Step 2d)

只暴露 tick()/snapshot(): 输入当前 HP/MP/EXP 与两个回调(掉线对话框匹配、
"人在登录界面"判定), 输出一个信号 ReconnectSignal。
怎么处置(暂停注入/按回车/进登录流程)由调度方决定。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReconnectSignal:
    kind: str = "none"        # none / at_login / disconnect
    hit: dict | None = None   # 掉线对话框命中
    message: str = ""         # 要打印的日志(空=不打印)


class ReconnectDetector:
    def __init__(self, freeze_s: float = 8.0, gap_s: float = 2.0,
                 hp_back: float = 0.0, at_login_cool_s: float = 20.0):
        self.freeze_s = float(freeze_s or 0.0)
        self.gap_s = float(gap_s or 0.0)
        self.hp_back = float(hp_back or 0.0)
        self.at_login_cool_s = float(at_login_cool_s or 0.0)
        self.last = None          # 上次 (hp,mp,exp)
        self.t = 0.0              # 冻结起点
        self.next = 0.0           # 层2 限流
        self.warned = False
        self.at_login_cnt = 0
        self.at_login_next = 0.0

    def reset(self) -> None:
        self.last = None
        self.t = 0.0
        self.next = 0.0
        self.warned = False
        self.at_login_cnt = 0
        self.at_login_next = 0.0

    def tick(self, now: float, hp, mp, exp, *, at_login_fn=None, disc_hit_fn=None,
             at_login_probe: bool = False) -> ReconnectSignal:
        """-> ReconnectSignal(kind=at_login/disconnect/none)。"""
        # ---- 层 0: 人已经在登录界面 -> 直接走登录流程(不等掉线对话框) ----
        if at_login_probe and at_login_fn is not None and now >= self.at_login_next:
            if (hp is None or float(hp) <= self.hp_back) and at_login_fn():
                self.at_login_cnt += 1
                if self.at_login_cnt >= 3:
                    self.at_login_cnt = 0
                    self.at_login_next = now + self.at_login_cool_s
                    return ReconnectSignal(
                        "at_login", None,
                        "[reconnect] 发现【连接】按钮 (人已在登录界面, 没有掉线对话框) "
                        "-> 直接开始登录流程")
                return ReconnectSignal("none")
            self.at_login_cnt = 0
        # ---- 层 1: 零成本信号 ----
        cur = (hp, mp, exp)
        if self.last is None or any(
                abs((a or 0.0) - (b or 0.0)) > 0.0005
                for a, b in zip(cur, self.last)):
            self.last, self.t = cur, now
            return ReconnectSignal("none")
        if now - self.t < self.freeze_s:
            return ReconnectSignal("none")        # 还没冻够 -> 正常游戏
        # ---- 层 2: 疑似了, 限流做模板确认 ----
        if now < self.next:
            return ReconnectSignal("none")
        self.next = now + self.gap_s
        hit = disc_hit_fn() if disc_hit_fn is not None else None
        if hit is None:
            if not self.warned:
                self.warned = True
                return ReconnectSignal(
                    "none", None,
                    f"[reconnect] HP/MP/EXP 已 {now - self.t:.0f}s 没动, "
                    f"但没认出掉线对话框 (可能是真没掉线)")
            return ReconnectSignal("none")
        # ---- 层 3: 确认掉线 ----
        return ReconnectSignal(
            "disconnect", hit,
            f"[reconnect] 确认掉线! 对话框 @({hit['x']},{hit['y']}) "
            f"conf={hit['conf']:.2f} -> 暂停注入 + 按回车【确定】")

    def snapshot(self) -> dict:
        return {"frozen_s": self.t, "last": self.last,
                "at_login_cnt": self.at_login_cnt}
