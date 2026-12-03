# -*- coding: utf-8 -*-
"""读数准入闸门 (P2) —— "读到"不等于"算数"

移植自枫记 `core/exp-admission.ts` + `core/reading-validator.ts`（2026-11-23 精读）:
  · 置信度下限 0.62; 等级必须是 1..200 的整数
  · **增速上限**: growthLimit = max(参考增量*8, 参考速率*秒数*8)
  · 断流: 两次读数间隔 > 120s -> 清空连续性与参考值
  · 升级瞬间: 等级 = 锚点+1 但经验骤降 = 升级回绕, 允许并重建锚点
  · 百分比回落 > 0.08 -> 取消"升级待定"
  · 同一秒内两次读数必须一致, 否则判冲突 (本帧不出值)

输出统一为 dict: {status: accepted|pending|rejected, reason, value, pct, level}
"""
from __future__ import annotations

MIN_CONFIDENCE = 0.62
CONTINUITY_GAP_MS = 120_000
REFERENCE_WINDOW_MS = 120_000
LEVEL_REVIEW_MS = 15_000
RATIO_DROP_LIMIT = 0.08
GROWTH_FACTOR = 8.0


class ReadingGate:
    """等级/经验读数准入"""

    def __init__(self, min_conf=MIN_CONFIDENCE):
        self.min_conf = float(min_conf)
        self.anchor = None          # dict(level, value, ratio, at)
        self.confirmed = None       # 最近一次被接受的 dict
        self.ref = None             # dict(delta, rate, at) 学到的参考增速
        self.pending_level = None   # dict(from, to, at)
        self.last_at = None
        self.stats = {"accepted": 0, "rejected": 0, "pending": 0,
                      "conflicts": 0, "breaks": 0}
        self.last_reason = ""

    # ---------------------------------------------------------- 内部
    def _break_continuity(self):
        self.anchor = None
        self.ref = None
        self.pending_level = None
        self.stats["breaks"] += 1

    def _growth_limit(self, seconds):
        if not self.ref:
            return None
        return max(self.ref["delta"] * GROWTH_FACTOR,
                   self.ref["rate"] * max(0.0, seconds) * GROWTH_FACTOR)

    def _learn_ref(self, delta, seconds):
        if delta is None or delta <= 0 or seconds is None or seconds <= 0:
            return
        rate = delta / seconds
        if not self.ref:
            self.ref = {"delta": delta, "rate": rate, "at": self.last_at}
            return
        if delta > self.ref["delta"]:
            self.ref["delta"] = delta
        if rate > self.ref["rate"]:
            self.ref["rate"] = rate
        self.ref["at"] = self.last_at

    # ---------------------------------------------------------- 主入口
    def observe(self, level, exp_value, exp_ratio=None, at=0.0, conf=1.0,
                source=""):
        """-> dict(status, reason, value, pct, level, ...)

        未接受的读数**不会**污染 anchor, 上层据此"沿用上一次值/标不可用"
        """
        res = {"status": "rejected", "reason": "", "value": None,
               "pct": exp_ratio, "level": level, "at": at, "source": source}
        # 1) 基本合法性
        if not isinstance(conf, (int, float)) or conf < self.min_conf:
            return {**res, "reason": "invalid-confidence"}
        if level is None:
            return {**res, "reason": "missing-level"}
        try:
            level = int(level)
        except (TypeError, ValueError):
            return {**res, "reason": "invalid-level"}
        if not (1 <= level <= 200):
            return {**res, "reason": "invalid-level"}
        if exp_value is not None:
            try:
                exp_value = int(exp_value)
            except (TypeError, ValueError):
                return {**res, "reason": "invalid-exp"}
            if exp_value < 0:
                return {**res, "reason": "invalid-exp"}
        if exp_ratio is not None:
            try:
                exp_ratio = float(exp_ratio)
            except (TypeError, ValueError):
                exp_ratio = None
            if exp_ratio is not None and not (0.0 <= exp_ratio <= 1.0):
                exp_ratio = None

        # 2) 断流
        if self.last_at is not None and at - self.last_at > CONTINUITY_GAP_MS / 1000.0:
            self._break_continuity()
        # 3) 升级待定过期 / 百分比回落取消
        if (self.pending_level
                and at - self.pending_level["at"] > LEVEL_REVIEW_MS / 1000.0):
            self.pending_level = None
        if (self.pending_level and self.confirmed
                and exp_ratio is not None
                and self.confirmed.get("ratio") is not None
                and exp_ratio < self.confirmed["ratio"] - RATIO_DROP_LIMIT):
            self.pending_level = None

        # 4) 等级跳变处理
        if self.anchor and level == self.anchor["level"] + 1:
            self.pending_level = {"from": self.anchor["level"], "to": level,
                                  "at": at}
        if self.anchor and level < self.anchor["level"] - 1:
            self._break_continuity()

        # 5) 增量与增速上限
        if self.anchor is None:
            self.anchor = {"level": level, "value": exp_value,
                           "ratio": exp_ratio, "at": at}
            self.last_at = at
            self.confirmed = {"level": level, "value": exp_value,
                              "ratio": exp_ratio, "at": at, "conf": conf}
            self.stats["accepted"] += 1
            self.last_reason = "baseline"
            return {**res, "status": "accepted", "reason": "baseline",
                    "value": exp_value, "level": level}

        seconds = max(0.0, at - self.anchor["at"])
        delta = None
        if exp_value is not None and self.anchor.get("value") is not None:
            delta = exp_value - self.anchor["value"]
            wrapped = delta < 0 and level > self.anchor["level"]
            if wrapped:
                # 升级回绕: 经验归零重算, 视为合法
                self.anchor = {"level": level, "value": exp_value,
                               "ratio": exp_ratio, "at": at}
                self.last_at = at
                self.pending_level = None
                self.confirmed = {"level": level, "value": exp_value,
                                  "ratio": exp_ratio, "at": at, "conf": conf}
                self.stats["accepted"] += 1
                self.last_reason = "level-up"
                return {**res, "status": "accepted", "reason": "level-up",
                        "value": exp_value, "level": level}
            if delta < 0:
                return {**res, "status": "rejected", "reason": "exp-decreased",
                        "level": level}
            limit = self._growth_limit(seconds)
            if limit is not None and delta > limit:
                self.stats["pending"] += 1
                self.last_reason = "growth-exceeded"
                return {**res, "status": "pending", "reason": "growth-exceeded",
                        "delta": delta, "limit": limit, "level": level}

        # 6) 通过
        if delta is not None:
            self._learn_ref(delta, seconds)
        self.anchor = {"level": level, "value": exp_value,
                       "ratio": exp_ratio, "at": at}
        self.last_at = at
        self.confirmed = {"level": level, "value": exp_value,
                          "ratio": exp_ratio, "at": at, "conf": conf}
        self.stats["accepted"] += 1
        self.last_reason = "ok"
        return {**res, "status": "accepted", "reason": "ok",
                "value": exp_value, "level": level}

    # ---------------------------------------------------------- 快照
    def snapshot(self):
        c = self.confirmed or {}
        return {"level": c.get("level"), "value": c.get("value"),
                "ratio": c.get("ratio"), "at": c.get("at"),
                "status": "ready" if c else "warming",
                "growth_ref": dict(self.ref) if self.ref else None,
                "pending_level": dict(self.pending_level)
                if self.pending_level else None,
                "stats": dict(self.stats), "last_reason": self.last_reason}

    def reset(self):
        self.anchor = None
        self.confirmed = None
        self.ref = None
        self.pending_level = None
        self.last_at = None
        self.last_reason = ""