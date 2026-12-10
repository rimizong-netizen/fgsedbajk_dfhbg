# -*- coding: utf-8 -*-
"""停步打冻结 + 清怪等待 策略 (从 FarmLoop 抽出, 重构 Step 4a)

这两块以前散在 loop 里, 但语义上都是"战斗侧对导航的请求":
  · fight_hold(): 攻击框里有怪 -> 占用寻路; 超时(max_fight_hold_s)强制放行 + 冷却
  · clear_wait_ok(): 过渡前还等不等清怪; 含"无伤害输出"与"绝对上限"两级兜底

依赖全部注入(不读 loop 私有): mobs_alive_fn / cf_log / frame_fn / hp_fn + 配置值。
"""
from __future__ import annotations


class HoldPolicy:
    def __init__(self, *, mobs_alive_fn, cf_log, frame_fn, hp_fn,
                 combat_first: bool = True, confirm_kill_frames: int = 2,
                 max_fight_hold_s: float = 20.0, fight_cooldown_s: float = 3.0,
                 clear_wait_s: float = 3.0, clear_max_wait_s: float = 60.0,
                 no_dps_release_s: float = 15.0):
        self._mobs_alive = mobs_alive_fn
        self._cf_log = cf_log
        self._frame = frame_fn
        self._hp = hp_fn
        self.combat_first = bool(combat_first)
        self.confirm_kill_frames = int(confirm_kill_frames or 1)
        self.max_fight_hold_s = float(max_fight_hold_s or 0.0)
        self.fight_cooldown_s = float(fight_cooldown_s or 0.0)
        self.clear_wait_s = float(clear_wait_s or 0.0)
        self.clear_max_wait_s = float(clear_max_wait_s or 0.0)
        self.no_dps_release_s = float(no_dps_release_s or 0.0)
        # ---- 状态 (Step 4a 从 loop 搬来) ----
        self._fight_t0 = 0.0
        self._fight_cool_until = 0.0
        self.fight_until = 0.0
        self.mobs_clear_n = 0
        self._clear_t0 = 0.0
        self.clear_gave_up = False
        self._clear_logged = False
        self._dps_hp = None
        self._dps_t = 0.0

    # ---------------- 停步打冻结 ----------------
    def fight_hold(self, now: float, frame=None) -> bool:
        """攻击框内有怪 -> 持续占用寻路；攻击框内没怪 -> 放行。

        安全阀: 同一批怪在框内超过 max_fight_hold_s 还没死(够不着/无敌/隔墙),
        冷却 fight_cooldown_s 后强制放行, 避免永久站桩。
        """
        if not self.combat_first:
            return False
        if now < self._fight_cool_until:
            return False                      # 冷却中: 先走路, 别死磕
        info = self._mobs_alive(frame if frame is not None else self._frame(), now)
        need = max(1, self.confirm_kill_frames)
        if info["alive"]:
            if self._fight_t0 <= 0:
                self._fight_t0 = now
            held = now - self._fight_t0
            mx = self.max_fight_hold_s
            if mx > 0 and held >= mx:
                self._fight_t0 = 0.0
                self._fight_cool_until = now + max(0.5, self.fight_cooldown_s)
                self.fight_until = 0.0
                self._cf_log(f"[combat] 攻击框内怪 {held:.0f}s 未清（够不着/无敌？）-> 冷却 "
                             f"{self.fight_cooldown_s:.0f}s 后强行寻路")
                return False
            self.mobs_clear_n = 0
            self.fight_until = max(self.fight_until, now + 0.5)
            return True
        # 框内清空 -> 连续 confirm 帧确认
        self._fight_t0 = 0.0
        self.mobs_clear_n += 1
        if self.mobs_clear_n < need:
            self.fight_until = max(self.fight_until, now + 0.2)
            return True
        return False

    # ---------------- 清怪等待 ----------------
    def clear_wait_ok(self, now: float) -> bool:
        """过渡前清怪: 还要不要继续等 (到点/无伤害 -> 放行, 不卡死)。"""
        if self.clear_wait_s <= 0:
            return False
        if self.clear_gave_up:
            return False
        if self._clear_t0 <= 0.0:
            self._clear_t0 = now
        info = (self._mobs_alive(self._frame(), now)
                if self.combat_first else {"alive": False})
        need = max(1, self.confirm_kill_frames)
        if info.get("alive"):
            self.mobs_clear_n = 0
        else:
            self.mobs_clear_n += 1
            if self.mobs_clear_n >= need:
                return False                    # 确认清空 -> 放行
        hp = self._hp()
        if hp is not None:
            if self._dps_hp is None:
                self._dps_hp, self._dps_t = float(hp), now
            elif abs(float(hp) - self._dps_hp) >= 0.5:
                self._dps_hp, self._dps_t = float(hp), now
        no_dps = (now - self._dps_t) if self._dps_hp is not None else 0.0
        if self.no_dps_release_s > 0 and info.get("alive") and no_dps >= self.no_dps_release_s:
            self.clear_gave_up = True
            self._dps_hp, self._dps_t = float(hp), now   # 重置计时锚(否则下次秒放行)
            self._cf_log(f"[combat] 清怪 {no_dps:.1f}s 无伤害输出（HP 未变）-> 兜底放行 "
                         f"(in_box={info.get('in_box')} nearby={info.get('nearby')})")
            return False
        waited = now - self._clear_t0
        if self.clear_max_wait_s > 0 and waited >= self.clear_max_wait_s:
            self.clear_gave_up = True
            self._cf_log(f"[combat] 清怪等待 {waited:.0f}s 达上限 {self.clear_max_wait_s:.0f}s -> 兜底放行")
            return False
        if waited >= self.clear_wait_s and not self._clear_logged:
            self._clear_logged = True
            self._cf_log(f"[combat] 怪仍在（in_box={info.get('in_box')} nearby={info.get('nearby')}）"
                         f"-> 继续等，不推进路线")
        return True

    # ---------------- 场景复位 ----------------
    def reset_clear(self) -> None:
        self.clear_gave_up = False
        self._clear_t0 = 0.0
        self._clear_logged = False
        self.mobs_clear_n = 0

    def snapshot(self) -> dict:
        return {"fight_until": self.fight_until, "cooling": self._fight_cool_until,
                "gave_up": self.clear_gave_up, "no_dps_s": self._dps_t}
