# -*- coding: utf-8 -*-
"""V379 验�证: 保证不死亡 + 一直挂机

覆盖:
  ① 门禁期间保命喝药 (OFF_ROUTE/CAP_STALE 暂停时也能喝)
  ② 低血保命 (停输出/强解药冷却/撤离窗口)
  ③ 三处停机点已改为自愈 (源码级断言: 不再有 ok_all = False)
  ④ 配置里有保命阈值与看护自启
"""
import io
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from farm.loop import FarmLoop                      # noqa: E402

ok_all = []


def ck(cond, msg):
    ok_all.append(bool(cond))
    print(f"  [{'OK' if cond else '!!'}] {msg}")


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LP = os.path.join(ROOT, "farm", "loop.py")
CFG = os.path.join(ROOT, "config", "farm.yaml")


def _stub(active=("gate",), hp=0.5):
    st = SimpleNamespace()
    st._feat = {"potion": True}
    st.holds = SimpleNamespace(active=lambda: list(active))
    st.st = {"hp": hp, "gate": True}
    st.hp_t = 0.55
    st.hp_low = 0.32
    st.hp_crit = 0.18
    st.stats = {"hp_pot": 0}
    st._pot_at = {"hp": 0.0}
    st._pot_cd = {"hp": 0.0}
    st._pot_latched = {"hp": True}
    st._emerg_cd = 0.0
    st._survive_hold_until = 0.0
    st._stand_until = 5.0
    st.taps = []
    st.inj = SimpleNamespace(tap=lambda k, ms: (st.taps.append(k), True)[1])
    st._holds_block_potion = lambda: FarmLoop._holds_block_potion(st)
    return st


# ---------------- ① 门禁期间保命喝药 ----------------
print("① 门禁暂停时也能喝药 (2026-12-10 死亡根因)")
st = _stub(active=("gate",), hp=0.40)
ck(FarmLoop._holds_block_potion(st) is False, "只有 gate 来源 -> 不拦保命按键")
FarmLoop._potion_while_paused(st, 1000.0)
ck(st.taps == ["hp_pot"], "HP 0.40 < 0.55 -> 门禁中按了 hp_pot")
ck(st.stats["hp_pot"] == 1, "计数 +1")
FarmLoop._potion_while_paused(st, 1000.2)
ck(len(st.taps) == 1, "0.8s 内不重复按 (防抖)")

st = _stub(active=("gate", "user"), hp=0.10)
ck(FarmLoop._holds_block_potion(st) is True, "用户暂停来源 -> 拦保命按键")
FarmLoop._potion_while_paused(st, 1000.0)
ck(not st.taps, "用户暂停时不按键")

st = _stub(active=("gate",), hp=None)
FarmLoop._potion_while_paused(st, 1000.0)
ck(not st.taps, "HP 读数缺失 -> 不乱按")

st = _stub(active=("gate",), hp=0.90)
FarmLoop._potion_while_paused(st, 1000.0)
ck(not st.taps, "HP 正常 -> 门禁中不喝")

# ---------------- ② 低血保命 ----------------
print("② 低血保命: 停输出 + 强解药冷却 + 撤离窗口")
st = _stub(hp=0.25)
_now = 5000.0
r = FarmLoop._survive_tick(st, _now)
ck(r is True, "HP 0.25 < low 0.32 -> 进入保命")
ck(st._survive_hold_until > _now, "保命窗口已开启 (期间不出刀)")
ck(st._stand_until == 0.0, "停步打让路 -> 导航继续走(撤离)")
ck(st._pot_cd["hp"] == 0.0, "药冷却被强制解除")
ck(st._pot_latched["hp"] is False, "药闩解除 -> 可以马上喝")

st = _stub(hp=0.10)
r = FarmLoop._survive_tick(st, _now)
ck(r is True and st._survive_hold_until - _now >= 0.9, "危血 (< crit) -> 保命窗口更长 (1.0s)")

st = _stub(hp=0.80)
ck(FarmLoop._survive_tick(st, _now) is False, "HP 0.80 -> 不触发保命")
ck(st._survive_hold_until == 0.0, "保命窗口已复位")

# 保命窗口内 _do_attack 直接返回 (不吃攻击后摇)
st = _stub(hp=0.10)
st._survive_hold_until = time.monotonic() + 1.0
st._atk_lock = None
st.combat = SimpleNamespace(target_snapshot=lambda: (_ for _ in ()).throw(
    AssertionError("保命窗口内不该读目标")))
st.nav = None
FarmLoop._do_attack(st, time.monotonic(), None)
ck(st._stand_until == 0.0, "保命窗口内 _do_attack 直接返回, 并把停步打清掉")

# ---------------- ③ 三处停机点已改自愈 (源码断言) ----------------
print("③ 停机点 -> 自愈 (源码级)")
src = io.open(LP, encoding="utf-8").read()
ck("ok_all = False" not in src, "farm/loop.py 里已没有 ok_all = False (不再主动结束会话)")
ck("攻击线程致命错误 -> 自动重启" in src, "攻击线程致命错误 -> 自动重启")
ck("等自动认图切图" in src, "地图不匹配 -> 暂停注入等自动认图")
ck("保持挂机会话, 继续重试登录" in src, "掉线 -> 保持会话继续重试登录")
ck("_ack_heal" in src, "ACK 失败 -> 自救不停机")

# ---------------- ④ 配置 ----------------
print("④ 配置: 保命阈值 + 看护自启")
cfg = io.open(CFG, encoding="utf-8").read()
ck("low_hp: 0.32" in cfg, "safety.low_hp = 0.32")
ck("crit_hp: 0.18" in cfg, "safety.crit_hp = 0.18")
ck("auto_restart: true" in cfg, "supervisor.auto_restart = true")
ck("town_key" not in cfg, "没有 town_key (不回城)")

print()
_bad = [i for i, v in enumerate(ok_all) if not v]
print(f"V379 验收 {'PASS' if not _bad else 'FAIL'} ({len(ok_all)} 项断言, 失败 {len(_bad)})")
sys.exit(0 if not _bad else 1)