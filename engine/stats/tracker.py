# -*- coding: utf-8 -*-
"""统计核心: 等级/经验 · 金币 · 消耗

来源全部来自挂机循环已有的状态字典 `loop.st`(不新增任何采集/识别开销):
    st["exp"]     经验条填充比例 0~1 (decision.py 已算)
    st["hp"]/st["mp"]
    st["hp_pot"]/st["mp_pot"]/st["attack"]/st["jump"]/st["walk"]/st["pick"] 累计计数

语义对齐「枫记」(https://fj.need.run) 的口径:
    · 经验按 **百分比/小时** 计 (0~1 -> 100%/h), 不依赖经验表 -> 不会因版本不同算错
    · 升级判定 = 经验比例从高位掉到低位 (跨级把 1-旧值 补进累计)
    · 有效观测时长只累计"门禁放行(OPEN)"的时间; 覆盖率 = 有效/总时长
    · 消耗按"药水次数 × 单价"折金币; 净收益 = 金币收益 - 消耗
    · 状态: warming(观测不足60s) / ready / partial(覆盖率<0.8) / paused
"""
from __future__ import annotations

import json
import os
import time

KEYS = ("hp_pot", "mp_pot", "attack", "jump", "walk", "pick")


class StatsTracker:
    def __init__(self, cfg=None):
        s = dict(((cfg or {}).get("stats") or {}))
        self.enabled = bool(s.get("enabled", True))
        self.level0 = int(s.get("level", 0) or 0)
        self.meso_per_pickup = float(s.get("meso_per_pickup", 0) or 0)
        self.hp_price = float(s.get("hp_pot_price", 0) or 0)
        self.mp_price = float(s.get("mp_pot_price", 0) or 0)
        self.reset()

    # ------------------------------------------------------------ 会话
    def reset(self, now=None):
        self.t0 = float(now if now is not None else time.monotonic())
        self.level = self.level0 or None
        self.exp_last = None
        self.exp_pct = 0.0          # 累计经验 (按 100% = 一级)
        self.exp_points = 0.0       # 累计经验**点数** (视觉读到 EXP 数字时用)
        self.exp_value = None       # 最近一次读到的经验点数
        self.level_ocr = None       # 最近一次读到的等级
        self.level_ups = 0
        self.acc = {k: 0 for k in KEYS}
        self._last_cnt = {}
        self.total_s = 0.0
        self.observed_s = 0.0
        self.per_map = {}
        self.cur_map = ""
        self._last_t = None
        self.active = True

    # ------------------------------------------------------------ 采样
    def tick(self, st, map_name="", now=None, active=None):
        """采一次样。

        active=None 时看 st["gate"] (门禁 OPEN 才算有效观测); 显式传就按传的算。
        """
        if not self.enabled:
            return
        now = float(now if now is not None else time.monotonic())
        st = st or {}
        if active is None:
            active = bool(st.get("gate", True))
        self.active = bool(active)
        if map_name:
            self.cur_map = str(map_name)
        pm = self.per_map.setdefault(self.cur_map or "-", {
            "exp_pct": 0.0, "hp_pot": 0, "mp_pot": 0, "pick": 0,
            "observed_s": 0.0, "level_ups": 0})

        if self._last_t is not None:
            dt = now - self._last_t
            if dt < 0:
                dt = 0.0
            dt = min(dt, 5.0)          # 卡顿/切窗别把时长算爆
            self.total_s += dt
            if active:
                self.observed_s += dt
                pm["observed_s"] += dt
        self._last_t = now

        # 计数增量 (计数只增不减; 会话重置时清 _last_cnt)
        for k in KEYS:
            v = st.get(k)
            if v is None:
                continue
            try:
                v = int(v)
            except (TypeError, ValueError):
                continue
            prev = self._last_cnt.get(k)
            if prev is None:
                self._last_cnt[k] = v
                continue
            d = v - prev
            self._last_cnt[k] = v
            if d > 0:
                self.acc[k] += d
                if k in pm:
                    pm[k] += d

        # 等级 (视觉读到就采信, 与配置的等级不同则以画面为准)
        _lv = st.get("level")
        if _lv is not None:
            try:
                _lv = int(_lv)
                if _lv > 0:
                    self.level_ocr = _lv
                    if self.level is None or self.level != _lv:
                        # 画面读数比"配置+升级推演"可靠; 只在明显变化时覆盖
                        if not self.level_ups or abs(_lv - int(self.level)) >= 1:
                            self.level = _lv
            except (TypeError, ValueError):
                pass

        # 经验**点数** (视觉读到 EXP 数字): 用差值累计, 掉一大截=升级
        _ev = st.get("exp_value")
        if _ev is not None and self.active:
            try:
                _ev = int(_ev)
            except (TypeError, ValueError):
                _ev = None
            if _ev is not None:
                if self.exp_value is not None and _ev >= self.exp_value:
                    self.exp_points += (_ev - self.exp_value)
                    pm["exp_points"] = pm.get("exp_points", 0.0) + \
                        (_ev - self.exp_value)
                elif self.exp_value is not None:
                    # 数字变小 = 升级后重新计数 (跨级补量未知, 只记录升级)
                    self.level_ups += 1
                    pm["level_ups"] += 1
                    if self.level is not None and self.level_ocr is None:
                        self.level += 1
                self.exp_value = _ev

        # 经验比例 (读不到点数时的口径)
        r = st.get("exp")
        if r is None:
            return
        try:
            r = float(r)
        except (TypeError, ValueError):
            return
        if not (0.0 <= r <= 1.0):
            return
        if self.exp_last is None or not self.active:
            # 门禁暂停期间不采信跳变, 重新对齐基准
            self.exp_last = r
            return
        d = r - self.exp_last
        if d >= -0.02:
            gain = max(0.0, d)
            self.exp_pct += gain
            pm["exp_pct"] += gain
        else:
            # 掉一大截 = 升级
            self.level_ups += 1
            pm["level_ups"] += 1
            if self.level is not None:
                self.level += 1
            self.exp_pct += (1.0 - self.exp_last) + r
            pm["exp_pct"] += (1.0 - self.exp_last) + r
        self.exp_last = r

    # ------------------------------------------------------------ 结果
    def snapshot(self):
        t = self.observed_s
        exp_h = (self.exp_pct / t * 3600.0) if t > 1.0 else None
        pot_h = ((self.acc["hp_pot"] + self.acc["mp_pot"]) / t * 3600.0) \
            if t > 1.0 else None
        meso = self.acc["pick"] * self.meso_per_pickup
        meso_h = (meso / t * 3600.0) if t > 1.0 else None
        cost = (self.acc["hp_pot"] * self.hp_price
                + self.acc["mp_pot"] * self.mp_price)
        cost_h = (cost / t * 3600.0) if t > 1.0 else None
        net_h = (meso_h - cost_h) if (meso_h is not None
                                      and cost_h is not None) else None
        cov = (self.observed_s / self.total_s) if self.total_s > 0.5 else None
        if t < 60.0:
            status = "warming"
        elif not self.active:
            status = "paused"
        elif cov is not None and cov < 0.8:
            status = "partial"
        else:
            status = "ready"
        ratio = self.exp_last
        eta = None
        if exp_h and exp_h > 0.01 and ratio is not None and 1.0 - ratio > 0:
            eta = (1.0 - ratio) / (exp_h / 100.0)
        return {
            "level": self.level,
            "exp_ratio": ratio,
            "exp_pct_total": self.exp_pct,
            "exp_value": self.exp_value,
            "exp_points_total": self.exp_points,
            "exp_points_per_hour": (
                (self.exp_points / t * 3600.0)
                if (t > 1.0 and self.exp_points > 0) else None),
            "exp_per_hour": exp_h,
            "eta_s": eta,
            "level_ups": self.level_ups,
            "meso_est": meso,
            "meso_per_hour": meso_h,
            "meso_per_pickup": self.meso_per_pickup,
            "pot_hp": self.acc["hp_pot"],
            "pot_mp": self.acc["mp_pot"],
            "pot_per_hour": pot_h,
            "cost": cost,
            "cost_per_hour": cost_h,
            "net_per_hour": net_h,
            "attack": self.acc["attack"],
            "pick": self.acc["pick"],
            "observed_s": self.observed_s,
            "total_s": self.total_s,
            "coverage": cov,
            "status": status,
            "map": self.cur_map,
            "per_map": {k: dict(v) for k, v in self.per_map.items()},
        }

    # ------------------------------------------------------------ 落盘
    def save(self, root=".", tag="session"):
        """追加一行会话记录到 logs/stats_sessions.jsonl"""
        snap = self.snapshot()
        snap["_t"] = time.strftime("%Y-%m-%d %H:%M:%S")
        snap["_tag"] = tag
        try:
            os.makedirs(os.path.join(root, "logs"), exist_ok=True)
            p = os.path.join(root, "logs", "stats_sessions.jsonl")
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(snap, ensure_ascii=False) + "\n")
            return p
        except Exception:  # noqa: BLE001
            return ""


def fmt_hms(sec):
    """秒 -> 1h23m / 12m34s"""
    if sec is None:
        return "-"
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"