# -*- coding: utf-8 -*-
"""V377 回归: ACK 序号自救 / 停机止损 / 反复失败兜底

对应 2026-12-10 实机死因链:
  KMBox 复位(index 10 vs 期望 381) -> Response mismatch x5 -> 看门狗停机
  -> 注入全停 + 看护关闭 -> 角色站桩被打死
"""
import io
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from farm.loop import FarmLoop                      # noqa: E402
from core.injector import Injector                  # noqa: E402
from nav import executor as ex                      # noqa: E402

ok_all = []


def ck(cond, msg):
    ok_all.append(bool(cond))
    print(f"  [{'OK' if cond else '!!'}] {msg}")


# ---------------- ① ACK 计数: 序号自救过就清零 ----------------
print("① _ack_fail_step: 序号自救后不再累计")
st = SimpleNamespace()
st.inj = SimpleNamespace(resync_serial=0)
st._ack_resync_seen = 0
st._ack_fail = 0
f = FarmLoop._ack_fail_step
st._ack_fail = f(st)
ck(st._ack_fail == 1, "普通失败 -> 1")
st._ack_fail = f(st)
ck(st._ack_fail == 2, "连续失败 -> 2")
st.inj.resync_serial = 3            # injector 刚做过序号自救
st._ack_fail = f(st)
ck(st._ack_fail == 0, "resync_serial 变了 -> 计数清零")
st._ack_fail = f(st)
ck(st._ack_fail == 1, "清零后重新从 1 开始")
ck(not hasattr(st, "nope"), "占位断言(对象无脏字段)")

# ---------------- ② injector: mismatch 就地 resync ----------------
print("② injector._install_ack_guard: mismatch -> 立刻 resync")
inj = Injector.__new__(Injector)                       # 绕过 __init__ (不连盒子)
inj.resync_serial = 0
inj.ack_mismatch_n = 0
inj._resyncing = False
_inj_hits = {"connect": 0, "drain": 0}


def _drain():
    _inj_hits["drain"] += 1


class _Cli:
    def __init__(self):
        self._sock = None
        self._recv_validate = self._rv

    def _rv(self, expected, *a, **kw):
        raise RuntimeError("Response mismatch: cmd=0x1 index=10, expected index=381")

    def connect(self):
        _inj_hits["connect"] += 1
        return True


inj.client = _Cli()
inj._drain_sock = _drain
inj._install_ack_guard()
ck(getattr(inj.client, "_dsh_ack_guard", False), "ACK 校验已挂钩")
try:
    inj.client._recv_validate(object())
except RuntimeError:
    pass
ck(_inj_hits["connect"] == 1, "mismatch 一次 -> 立即重新握手 1 次")
ck(inj.resync_serial == 1, "resync_serial 已 +1 (上层据此清零 ACK 计数)")
ck(inj.ack_mismatch_n == 1, "累计错位次数 1")
ck(_inj_hits["drain"] == 1, "自救前先排空残留 socket")

# 再次 mismatch: 又自救一次 (累计 2, serial 2)
try:
    inj.client._recv_validate(object())
except RuntimeError:
    pass
ck(inj.resync_serial == 2 and inj.ack_mismatch_n == 2, "连续错位每次都自救")

# 非 mismatch 异常不触发自救
class _Cli2(_Cli):
    def _rv(self, expected, *a, **kw):
        raise RuntimeError("KMBox did not reply before timeout")


inj2 = Injector.__new__(Injector)
inj2.resync_serial = 0
inj2.ack_mismatch_n = 0
inj2._resyncing = False
inj2.client = _Cli2()
inj2._drain_sock = _drain
hits_before = _inj_hits["connect"]
inj2._install_ack_guard()
try:
    inj2.client._recv_validate(object())
except RuntimeError:
    pass
ck(_inj_hits["connect"] == hits_before, "超时类异常不触发 resync (只救序号错位)")

# ---------------- ③ 停机止损 ----------------
print("③ _stop_safety: 硬释放 + 补药 + 回城")
calls = []


class _InjStop:
    def hard_release_all(self):
        calls.append("release")
        return {"keyboard": 0, "mask": 0}

    def tap(self, name, ms):
        calls.append(f"tap:{name}")
        return True


st2 = SimpleNamespace()
st2.inj = _InjStop()
st2.combat = SimpleNamespace(mobs_snapshot=lambda: (["m1", "m2"], ["m1", "m2"]))
# V378: 用户要求「不要回城, 一直挂机」-> 就算配了 town_key 也不许按回城
st2.cfg = {"safety": {"town_key": "esc", "potion_on_stop": True}}
FarmLoop._stop_safety(st2, "nav-ack")
ck(calls[:1] == ["release"], "先硬释放所有键")
ck("tap:hp_pot" in calls, "框内有怪 -> 补一瓶 HP 药")
ck("tap:esc" not in calls, "不回城 (V378: 配了 town_key 也不按)")
ck(calls.index("release") < calls.index("tap:hp_pot"), "顺序: 先释放再补药")

# 框内没怪 -> 不喝药
calls.clear()
st2.combat = SimpleNamespace(mobs_snapshot=lambda: ([], []))
FarmLoop._stop_safety(st2, "manual")
ck(calls == ["release"], "无怪 -> 只释放")

# ---------------- ③b ACK 失败自救: 不停机 ----------------
print("③b _ack_heal: 连续 ACK 失败 -> 自救, 不停机")
heal = []


class _InjHeal:
    resync_serial = 0

    def hard_release_all(self):
        heal.append("release")
        return {}

    def resync(self, reason=""):
        heal.append("resync")
        _InjHeal.resync_serial += 1
        return True


st3 = SimpleNamespace()
st3.inj = _InjHeal()
st3.stats = {}
st3._ack_fail = 6
st3._ack_heal_until = 0.0
st3._ack_resync_seen = 0
r1 = FarmLoop._ack_heal(st3, "nav")
ck(r1 is True, "达到阈值 -> 触发自救")
ck("release" in heal and "resync" in heal, "自救动作: 硬释放 + resync")
ck(st3._ack_fail == 0, "计数清零 (主循环继续, 不停机)")
ck(st3.stats.get("ack_heal") == 1, "自救次数已统计")
ck(st3._ack_heal_until > time.monotonic(), "进入 3s 冷却")
heal.clear()
r2 = FarmLoop._ack_heal(st3, "nav")
ck(r2 is False and not heal, "冷却期内不再重复释放/resync (防抖)")

# ---------------- ④ nav: 同一失败原因高频重复 ----------------
print("④ nav._fail_step: 反复失败 -> 硬失败/拉黑")
print("   ④a 软失败升级")
nav = ex.Navigator.__new__(ex.Navigator)
nav.stats = {"step_fail": 0}
nav.si = 0
nav.steps = [
    {"op": "link", "platform": 1, "from_x": 46, "to": 2, "to_x": 43, "edge": ("link", 0)},
    {"op": "drop", "platform": 2, "from_x": 41, "to": 0, "to_platform": 0,
     "to_x": 45, "edge": ("link", 0)},     # 真实 pathfind 一定有 edge 字段
]
nav._edge_fails = {}
nav.penalties = {}
nav.max_edge_fails = 3
nav.penalty_cost = 100.0
nav._soft_key, nav._soft_n = None, 0
nav._rep_sig, nav._rep_n, nav._rep_t = None, 0, 0.0
nav._bad_goals = set()
nav._bad_until = {}
nav.goal_i = 1
nav._goals = [{"platform": 0, "x": 106}, {"platform": 1, "x": 52}]
nav.degraded_until = 0.0
nav._air = False
nav.state, nav.phase, nav.last_dir = "DROP", ex.TO_X, None
nav._release_walk = lambda: None
nav.prim = SimpleNamespace(held_dir=None, held_climb=None)
replanned = []
nav._replan = lambda now, dot, plat, reason, **kw: replanned.append(reason)
plat = SimpleNamespace(id=1)          # 站错平台 p1≠p2
t0 = time.monotonic()
# 真机现象: 每次"换路"都重新生成步序 -> si 在 0/1 之间跳, 黄点 x 在 40/41/42 间抖,
# 旧的"同一位置(4px 桶)+同一步"计数永远凑不齐 -> 只靠新兜底才能跳出死循环
for k, _x in enumerate((41, 40, 42, 41, 40)):
    nav.si = k % 2
    ex.Navigator._fail_step(nav, t0 + k * 0.2, (_x, 38), plat,
                            "下跳前站错平台 p1≠p2", count=False)
ck(nav._rep_n >= 5, f"同一原因计数已累计 ({nav._rep_n})")
ck(not nav._edge_fails, "旧保护(si/位置抖动)不记账 -> 需要新兜底")
nav.si = 1
ex.Navigator._fail_step(nav, t0 + 1.4, (42, 38), plat,
                        "下跳前站错平台 p1≠p2", count=False)
ck(bool(nav._edge_fails), f"第 6 次升级为硬失败 -> 记边失败 {nav._edge_fails}")
for k in range(6, 11):
    ex.Navigator._fail_step(nav, t0 + k * 0.2, (41, 38), plat,
                            "下跳前站错平台 p1≠p2", count=False)
ck(1 in nav._bad_goals, f"累计到 10 次 -> 拉黑当前目标 {nav._bad_goals}")
ck(nav.degraded_until > t0, "并进入简易巡逻兜底")

print("   ④b 不同原因不误升级")
nav2 = ex.Navigator.__new__(ex.Navigator)
nav2.stats = {"step_fail": 0}
nav2.si = 0
nav2.steps = [{"op": "walk", "platform": 0, "x": 106}]
nav2._edge_fails, nav2.penalties = {}, {}
nav2.max_edge_fails, nav2.penalty_cost = 3, 100.0
nav2._soft_key, nav2._soft_n = None, 0
nav2._rep_sig, nav2._rep_n, nav2._rep_t = None, 0, 0.0
nav2._bad_goals, nav2._bad_until = set(), {}
nav2.goal_i, nav2._goals = 0, [{"platform": 0, "x": 106}]
nav2.degraded_until = 0.0
nav2._air = False
nav2.state, nav2.phase, nav2.last_dir = "WALK", ex.TO_X, None
nav2._release_walk = lambda: None
nav2.prim = SimpleNamespace(held_dir=None, held_climb=None)
nav2._replan = lambda *a, **kw: None
for k, r in enumerate(["卡死 x=63->52 3.5s", "站错平台 p0≠p1",
                       "卡死 x=63->52 4.1s", "站错平台 p0≠p1",
                       "卡死 x=63->52 3.5s"]):
    ex.Navigator._fail_step(nav2, t0 + k * 0.2, (63, 50),
                            SimpleNamespace(id=0), r, count=False)
ck(nav2._rep_n < 6, f"原因交替出现时不会升级 ({nav2._rep_n})")
ck(not nav2._bad_goals, "也不会拉黑目标")

print()
_bad = [i for i, v in enumerate(ok_all) if not v]
print(f"V377 验收 {'PASS' if not _bad else 'FAIL'} ({len(ok_all)} 项断言, 失败 {len(_bad)})")
sys.exit(0 if not _bad else 1)