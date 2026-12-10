# -*- coding: utf-8 -*-
"""喝药 + 低血保命状态机 (从 FarmLoop 抽出, 重构 Step 2b)

只暴露: try_potion() / while_paused() / survive_tick() / holds_block_potion() / snapshot()
依赖全部注入, 不读任何别的模块的私有字段。

原实现要点(保持不变):
  · warmup: 前 N 次有效读数不喝 (首帧未渲染会读成 0%)
  · latch/rearm: 喝过等回升; 超过 retry 仍低 -> 允许再喝一瓶
  · 连按无效(每 5 次): 提示检查 keybinds/背包, 并暂停 15s (不拖慢主循环)
  · 门禁期间保命: 只有"gate"来源时可以喝药 (用户暂停/掉线仍禁键)
  · 低血保命: HP < low -> 停输出窗口; HP < crit -> 窗口拉长
"""
from __future__ import annotations


class PotionUnit:
    def __init__(self, *, tap, stats, rng, state_fn, paused_fn, active_holders_fn,
                 clear_stand_fn, gate_ok_fn, potion_alive_fn,
                 warmup: int = 0, cd_s: float = 1.0, retry_s=None,
                 low_hp: float = 0.0, crit_hp: float = 0.0,
                 enabled_fn=None, level_max_bonus: float = 0.0):
        self._tap = tap
        self.stats = stats
        self._rng = rng
        self._state = state_fn
        self._paused = paused_fn
        self._holders = active_holders_fn
        self._clear_stand = clear_stand_fn
        self._gate_ok = gate_ok_fn
        self._alive = potion_alive_fn
        self._enabled = enabled_fn
        self.warmup = int(warmup or 0)
        self.cd_s = float(cd_s or 0.0)
        self.retry_s = dict(retry_s or {})
        self.low_hp = float(low_hp or 0.0)
        self.crit_hp = float(crit_hp or 0.0)
        # ---- 私有状态 (Step 2b 从 loop 搬来) ----
        self.cd = {"hp": 0.0, "mp": 0.0}
        self.rearm = {}
        self.latched = {"hp": False, "mp": False}
        self.at = {"hp": 0.0, "mp": 0.0}
        self.reads = {"hp": 0, "mp": 0}
        self.last = {}
        self.flat = {}
        self.emerg_cd = 0.0
        self.hold_until = 0.0        # 低血保命窗口截止
        self._surv_log_t = 0.0

    # ---------------- 门禁白名单 ----------------
    def holds_block_potion(self) -> bool:
        """门禁来源里只有 "gate"(路线/采集) 时, 保命按键仍然允许。"""
        try:
            for h in self._holders():
                if h not in ("gate",):
                    return True
        except Exception:                          # noqa: BLE001
            return True
        return False

    # ---------------- 常规喝药 ----------------
    def try_potion(self, kind: str, value, threshold: float, now: float):
        """-> None=无需喝药/门禁暂停/闩住未解 / True=已按成功 / False=ACK失败"""
        if value is None:
            return None
        # ① warmup
        n_read = int(self.reads.get(kind, 0)) + 1
        self.reads[kind] = n_read
        if self.warmup > 0 and n_read <= self.warmup:
            return None
        # ② rearm
        _rearm = self.rearm.get(kind) or (threshold + 0.05)
        if value >= min(1.0, _rearm) and self.latched.get(kind):
            self.latched[kind] = False
        # ③ latch
        if self.latched.get(kind):
            _retry = float(self.retry_s.get(kind, 2.0))
            if now - float(self.at.get(kind, 0.0)) < _retry:
                return None
            self.latched[kind] = False
            print(f"[pot] {kind.upper()} 喝过 {_retry:.1f}s 仍低于 "
                  f"{threshold:.2f} (当前 {value:.3f}) -> 允许再喝一瓶")
        if not 0.0 <= value < threshold or now < float(self.cd.get(kind, 0.0)):
            return None
        if self._paused() or not self._gate_ok():
            return None      # 门禁/暂停来源活跃: 不乱按键 (也不计 ACK 失败)
        key = f"{kind}_pot"
        ok = self._tap(key, self._rng.uniform(70, 110))
        if ok:
            self.cd[kind] = now + self.cd_s
            self.latched[kind] = True
            self.at[kind] = now
            self.stats[f"{kind}_pot"] = int(self.stats.get(f"{kind}_pot", 0) or 0) + 1
            print(f"[pot] {kind.upper()} {value:.3f} < {threshold} -> {key}")
            _last = self.last.get(kind)
            if _last is not None and value <= _last + 1e-6:
                self.flat[kind] = int(self.flat.get(kind, 0)) + 1
            else:
                self.flat[kind] = 0
            self.last[kind] = value
            if self.flat.get(kind, 0) and self.flat[kind] % 5 == 0:
                print(f"[pot] {kind.upper()} 连按 {self.flat[kind]} 次都没见回升 "
                      f"(还在 {value:.3f}) — 检查 keybinds.yaml 的 {key} / 背包里有没有药")
                self.cd[kind] = now + 15.0     # 无效按药先停 15s (别拖慢主循环)
        return ok

    # ---------------- 门禁期间保命 ----------------
    def while_paused(self, now: float) -> None:
        """门禁/暂停期间只做一件事: 血低就喝药 (实测 2026-12-10 停机会被打死)。"""
        if self._enabled is not None and not self._enabled():
            return
        if self.holds_block_potion():
            return
        hp = (self._state() or {}).get("hp")
        if hp is None:
            return
        thr = max(0.0, self.low_hp)
        if thr <= 0.0:
            return
        if hp >= thr:
            return
        if now < float(self.emerg_cd):
            return
        ok = self._tap("hp_pot", 90)
        self.emerg_cd = now + 0.8
        if ok:
            self.stats["hp_pot"] = int(self.stats.get("hp_pot", 0) or 0) + 1
            self.at["hp"] = now
            print(f"[pot] HP {hp:.3f} < {thr:.2f} (门禁中保命) -> hp_pot")

    # ---------------- 低血保命 ----------------
    def survive_tick(self, now: float) -> bool:
        """HP < low -> 停输出窗口; HP < crit -> 窗口拉长。返回 True = 处于保命状态。"""
        hp = (self._state() or {}).get("hp")
        low = self.low_hp
        crit = self.crit_hp
        if low <= 0.0 or hp is None or hp >= low:
            self.hold_until = 0.0
            return False
        self.hold_until = now + (1.0 if hp < crit else 0.5)
        self._clear_stand()
        self.cd["hp"] = 0.0
        self.latched["hp"] = False
        if now - self._surv_log_t > 2.0:
            self._surv_log_t = now
            _lvl = "危" if hp < crit else "低"
            print(f"[survive] HP {hp:.3f} {_lvl} (< {low:.2f}) -> 停输出+强喝药, "
                  f"保命窗口 {self.hold_until - now:.1f}s")
        return True

    def snapshot(self) -> dict:
        return {"hold_until": self.hold_until, "cd": dict(self.cd),
                "latched": dict(self.latched), "emerg_cd": self.emerg_cd}
