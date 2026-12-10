# -*- coding: utf-8 -*-
"""输入层守护 (KMBox 自救 + 停机止损) —— 从 FarmLoop 抽出 (重构 Step 2a)

职责边界:
  · 只处理"注入层"的事: 序号错位自救、硬释放、停机止损补药
  · 不读导航/战斗状态; 需要"框内有没有怪"时由外部注入 mobs_fn
  · 只暴露 heal() / stop_safety() / snapshot(), 状态私有

背景 (2026-12-10 实机):
  停机 = 死因。程序一停就不再发键, 角色站在怪堆里被打死。
  所以 ACK 连续失败不改停机, 而是"硬释放 -> resync(序号归零) -> 冷却"后继续跑。
"""
from __future__ import annotations

import time


class InputGuard:
    def __init__(self, inj, stats=None, mobs_fn=None, cfg_fn=None,
                 heal_cooldown_s: float = 3.0):
        self.inj = inj
        self.stats = stats if stats is not None else {}
        self._mobs_fn = mobs_fn
        self._cfg_fn = cfg_fn
        self.heal_cooldown_s = float(heal_cooldown_s or 0.0)
        self._heal_until = 0.0        # 自救冷却截止
        self.heals = 0                # 累计自救次数 (快照用)

    # ---------------- ACK 序号错位自救 ----------------
    def heal(self, ack_fail: int = 0, where: str = "") -> bool:
        """连续 ACK 失败 -> 就地自救。返回 True = 本次真的动手了。

        硬释放(避免卡键) -> injector.resync(序号归零) -> 冷却 heal_cooldown_s。
        冷却期内直接返回 False, 不再叠加。
        """
        now = time.monotonic()
        if now < self._heal_until:
            return False
        self.heals += 1
        try:
            self.stats["ack_heal"] = int(self.stats.get("ack_heal", 0) or 0) + 1
        except Exception:                          # noqa: BLE001
            pass
        print(f"[farm] 连续 {ack_fail} 次 ACK 失败({where}) -> 自救: "
              f"释放+resync, 不停机 (第 {self.heals} 次)")
        inj = self.inj
        if inj is not None:
            try:
                inj.hard_release_all()
            except Exception as e:                 # noqa: BLE001
                print(f"[farm] 自救: 硬释放失败 {e!r}")
            try:
                inj.resync(f"ack-fail x{ack_fail}")
            except Exception as e:                 # noqa: BLE001
                print(f"[farm] 自救: resync 失败 {e!r}")
        self._heal_until = now + self.heal_cooldown_s
        return True

    # ---------------- 停机止损 ----------------
    def stop_safety(self, why: str = "") -> None:
        """停机前: 硬释放所有键; 攻击框里还有怪就补一瓶 HP 药 (不回城)。"""
        inj = self.inj
        if inj is None:
            return
        try:
            out = inj.hard_release_all()
            print(f"[safety] 停机止损({why}): 硬释放 {out}")
        except Exception as e:                     # noqa: BLE001
            print(f"[safety] 停机止损({why}): 硬释放失败 {e!r}")
        mobs = ()
        if self._mobs_fn is not None:
            try:
                mobs, _all = self._mobs_fn()
            except Exception:                      # noqa: BLE001
                mobs = ()
        _cfg = {}
        if self._cfg_fn is not None:
            try:
                _cfg = ((self._cfg_fn() or {}).get("safety") or {})
            except Exception:                      # noqa: BLE001
                _cfg = {}
        try:
            if mobs and bool(_cfg.get("potion_on_stop", True)):
                inj.tap("hp_pot", 90)
                print(f"[safety] 停机止损({why}): 框内还有 {len(mobs)} 只怪 -> 补一瓶 HP 药")
        except Exception as e:                     # noqa: BLE001
            print(f"[safety] 停机止损({why}): 应急按键失败 {e!r}")

    # ---------------- 快照 ----------------
    def snapshot(self) -> dict:
        return {"heals": self.heals, "cooling": time.monotonic() < self._heal_until}
