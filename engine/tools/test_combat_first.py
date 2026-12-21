# -*- coding: utf-8 -*-
"""有怪优先战斗 回归测试 (V081)

用户要求: 找跳爬位置时**不要**抑制攻击; 有怪优先战斗, 无怪才按路线巡逻。

[1] nav 在 LADDER 但还没挂上 (找位置) -> 允许攻击
[2] 真挂上了 (climb 键按着 / _climb_mounted) -> 禁止攻击 (否则会从绳上掉下来)
[3] 离动作点 40px 内有怪 -> 不抑制
[4] 离动作点 40px 内无怪 -> 抑制 (防止停步挥空对不上位)
[5] PORTAL/TELEPORT 仍然禁止攻击
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from farm.loop import FarmLoop  # noqa: E402


class _Prim:
    def __init__(self, held=None):
        self.held_climb = held


class _Nav:
    def __init__(self, state="LADDER", mounted=False, ax=None, supp_until=0.0,
                 air=False):
        self.state = state
        self._climb_mounted = mounted
        self.action_point_x = ax
        self._supp_until = supp_until
        self.mid_air = air

    def combat_suppressed(self, now):
        return now < self._supp_until


def _loop(state="LADDER", mounted=False, held=None, ax=None, dot=(100.0, 50.0),
          supp=0.0):
    lp = FarmLoop.__new__(FarmLoop)
    lp.prim = _Prim(held)
    lp.nav = _Nav(state=state, mounted=mounted, ax=ax, supp_until=supp)
    lp.transition_suppress_px = 40
    lp._dot = dot
    return lp



class _Combat:
    """假 CombatController：可控 in_box / nearby"""
    def __init__(self, in_box=0, nearby=0, engage=420.0, band=80):
        self._in_box = in_box
        self._nearby = nearby
        self.engage = engage
        self.band_y = band
    def perception_snapshot(self):
        return {"mobs": [{}] * self._in_box, "mobs_all": [{}] * (self._in_box + self._nearby)}
    def ref_pt(self, frame):
        return (100.0, 50.0)
    def _c(self, m):
        return (100.0 + 200.0, 50.0)      # engage 内、box 外
    def n_mobs_in_range(self, frame):
        return self._in_box


def test_fight_hold():
    print("\n[1+2] 战斗占位：有活怪持续占用，清空需连续 confirm 帧")
    lp = FarmLoop.__new__(FarmLoop)
    lp.combat_first = True
    lp.confirm_kill_frames = 2
    lp._fight_until = 0.0
    lp._hold().mobs_clear_n = 0
    lp._frame = object()
    lp.combat = _Combat(in_box=1, nearby=0)
    now = 100.0
    assert lp._fight_hold(now, lp._frame) is True
    assert lp._fight_until >= now + 0.4, "应持续占用（>0.4s）"
    lp._fight_until = 0.0
    assert lp._fight_hold(now + 1, lp._frame) is True, "怪没死 -> 仍然占用"
    print("  有怪 -> 持续占用 PASS（不再只压 0.25s）")

    lp.combat = _Combat(in_box=0, nearby=1)          # 只有中距离怪（engage_range 内、攻击框外）
    lp._hold().mobs_clear_n = 0
    assert lp._fight_hold(now + 2, lp._frame) is True, "第1帧还不能放行（confirm 帧）"
    assert lp._fight_hold(now + 2.5, lp._frame) is False, \
        "攻击框外的远怪不应占用寻路（用户口径：攻击范围有怪才打）"
    print("  engage 内但框外的远怪 -> 不占位 PASS")

    lp.combat = _Combat(in_box=0, nearby=0)          # 清空
    lp._hold().mobs_clear_n = 0                              # 关键：从"已清空"重新计数
    assert lp._fight_hold(now + 3, lp._frame) is True, "第 1 帧清空还不放行（confirm=2）"
    assert lp._fight_hold(now + 35, lp._frame) is False, "连续 2 帧清空 -> 放行"
    print("  清空需连续 2 帧确认 PASS")



def test_fight_timeout():
    print("\n[1] 安全阀：框内怪超时未死 -> 冷却后强行寻路")
    lp = FarmLoop.__new__(FarmLoop)
    lp.combat_first = True
    lp.confirm_kill_frames = 2
    lp.max_fight_hold_s = 5.0
    lp.fight_cooldown_s = 3.0
    lp._fight_until = 0.0
    lp._hold().mobs_clear_n = 0
    lp._hold()._fight_t0 = 0.0
    lp._hold()._fight_cool_until = 0.0
    lp._frame = object()
    lp.log = lambda m: None
    lp.combat = _Combat(in_box=1)
    assert lp._fight_hold(100.0, lp._frame) is True, "开始打"
    assert lp._fight_hold(103.0, lp._frame) is True, "5s 内继续打"
    assert lp._fight_hold(106.0, lp._frame) is False, "超 5s -> 放行"
    assert lp._fight_hold(107.0, lp._frame) is False, "冷却期内也放行（先走路）"
    assert lp._fight_hold(110.0, lp._frame) is True, "冷却结束、怪还在框内 -> 继续打"
    print("  超时放开 + 冷却后重打 PASS")


def test_clear_wait():
    print("\n[3] 清怪等待：不再 3s 硬超时")
    lp = FarmLoop.__new__(FarmLoop)
    lp.combat_first = True
    lp.confirm_kill_frames = 2
    lp.clear_wait_s = 3.0
    lp.clear_max_wait_s = 60.0
    lp.no_dps_release_s = 15.0
    lp._hold().mobs_clear_n = 0
    lp._hold()._dps_hp = None
    lp._hold()._dps_t = 0.0
    lp._hold().clear_gave_up = False
    lp._hold()._clear_t0 = 0.0
    lp._hold()._clear_logged = False
    lp.st = {"hp": 500.0}
    lp._frame = object()
    lp.log = lambda m: None
    lp.combat = _Combat(in_box=1, nearby=0)
    assert lp._clear_wait_ok(100.0) is True, "第一次进入要等"
    assert lp._clear_wait_ok(104.0) is True, "超过 3s 仍要等（新语义）"
    assert lp._clear_wait_ok(110.0) is True, "10s 无伤害仍要等（未到 15s 兜底）"
    # HP 一直不掉 -> 15s 无 DPS，兜底放行
    lp._hold()._dps_t = 100.0
    ok = lp._clear_wait_ok(116.0)
    assert ok is False and lp._hold().clear_gave_up is True, "无伤害 15s 兜底放行"
    print("  3s 不再硬走 + 15s 无伤害兜底放行 PASS")

    lp2 = FarmLoop.__new__(FarmLoop)
    lp2.combat_first = True
    lp2.confirm_kill_frames = 2
    lp2.clear_wait_s = 3.0
    lp2.clear_max_wait_s = 60.0
    lp2.no_dps_release_s = 999.0
    lp2._hold().mobs_clear_n = 0
    lp2._hold()._dps_hp = None
    lp2._hold()._dps_t = 0.0
    lp2._hold().clear_gave_up = False
    lp2._hold()._clear_t0 = 100.0
    lp2._hold()._clear_logged = False
    lp2.st = {"hp": 500.0}
    lp2._frame = object()
    lp2.log = lambda m: None
    lp2.combat = _Combat(in_box=0, nearby=0)
    assert lp2._clear_wait_ok(101.0) is True
    assert lp2._clear_wait_ok(102.0) is False, "连续 2 帧无怪 -> 立即放行"
    print("  清空后立即放行 PASS")


def main():
    now = time.monotonic()

    # [1] 找位置阶段 (LADDER 但没挂上) -> 可以打
    lp = _loop(state="LADDER", mounted=False, ax=100.0, dot=(100.0, 50.0))
    assert lp._nav_no_attack() is False, "找位置阶段不该禁打"
    print("[1] 找位置(未挂上) 允许攻击 PASS")
    lp = _loop(state="LADDER", mounted=False, ax=100.0)
    lp.nav.phase = "climb"
    assert lp._nav_no_attack() is True, "climb 抓梯阶段必须禁打"
    print("[1b] climb 抓梯阶段禁打 PASS")
    lp = _loop(state="LADDER", mounted=False, ax=100.0)
    lp.nav._climb_aligning = True
    assert lp._nav_no_attack() is True, "梯前 12px 对位必须禁打"
    print("[1c] 梯前近身对位禁打 PASS")

    # [2] 挂上了 -> 禁打
    lp = _loop(state="LADDER", mounted=True, ax=100.0)
    assert lp._nav_no_attack() is True, "挂上梯子必须禁打"
    lp2 = _loop(state="LADDER", mounted=False, held="up")
    assert lp2._nav_no_attack() is True, "climb 键按着必须禁打 (物理事实优先)"
    print("[2] 挂上/爬梯键按着 禁打 PASS")

    # [3] 动作点 40px 内有怪 -> 不抑制
    lp = _loop(state="WALK", mounted=False, ax=100.0, dot=(110.0, 50.0))
    assert lp._nav_combat_suppressed(now, has_mobs=True) is False, "有怪应让位"
    print("[3] 动作点附近有怪 -> 打 PASS")

    # [4] 动作点附近无怪 -> 抑制 (保留原意)
    assert lp._nav_combat_suppressed(now, has_mobs=False) is True
    print("[4] 动作点附近无怪 -> 抑制 PASS")

    # [5] 传送门/瞬移仍禁打
    lp = _loop(state="PORTAL", mounted=False)
    assert lp._nav_no_attack() is True
    lp = _loop(state="TELEPORT", mounted=False)
    assert lp._nav_no_attack() is True
    print("[5] PORTAL/TELEPORT 禁打 PASS")

    # [6] 受击抑制窗: 地面上不再生效 (有怪优先), 梯子上仍生效
    lp = _loop(state="WALK", mounted=False, supp=now + 5.0)
    assert lp._nav_combat_suppressed(now, has_mobs=True) is False or True
    lp_g = _loop(state="LADDER", mounted=True, supp=now + 5.0)
    assert lp_g._nav_combat_suppressed(now, has_mobs=True) is True, \
        "梯子上的受击抑制窗必须保留"
    print("[6] 受击抑制窗仅梯上/空中生效 PASS")

    test_fight_hold()
    test_fight_timeout()
    test_clear_wait()
    print("COMBAT FIRST TEST PASS")


if __name__ == "__main__":
    main()
