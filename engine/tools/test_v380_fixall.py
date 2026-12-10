# -*- coding: utf-8 -*-
"""V380 验收: 「全修」——撞墙死循环五项

1) 路线数据 p0/p2 端点 + 下跳边
2) 战斗冻结时限 (max_fight_hold_s / no_dps_release_s / clear_max_wait_s) + 计时锚重置
3) 爬梯受击: 先退一步 + 连续受击绕开该梯 (penalties 压成本)
4) DROP/EDGE 禁刀只限前 1.5s
5) 黄点平台归属分层 (x 真在平台内优先; 跨档不滞后)
"""
import io
import json
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from farm.loop import FarmLoop                      # noqa: E402
from nav import executor as ex                      # noqa: E402

ok_all = []


def ck(cond, msg):
    ok_all.append(bool(cond))
    print(f"  [{'OK' if cond else '!!'}] {msg}")


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RT = os.path.join(ROOT, "routes", "遗迹之墓2.json")
CFG = os.path.join(ROOT, "config", "farm.yaml")
EX = os.path.join(ROOT, "nav", "executor.py")
LP = os.path.join(ROOT, "farm", "loop.py")

# ---------------- ① 路线数据 ----------------
print("① 路线数据: p0/p2 端点 (消除重叠抖动)")
d = json.load(io.open(RT, encoding="utf-8"))
plats = {int(p["id"]): p for p in d["platforms"]}
ck(list(plats[0]["x_range"]) == [12, 104], f"p0 x_range = {plats[0]['x_range']} (右端 112->104)")
ck(list(plats[2]["x_range"]) == [17, 41], f"p2 x_range = {plats[2]['x_range']} (原 [12,43])")
_ov = min(plats[0]["x_range"][1], plats[2]["x_range"][1]) - max(plats[0]["x_range"][0], plats[2]["x_range"][0])
ck(_ov < 31, f"p0/p2 x 重叠从 31px 降到 {_ov}px")
drop = [x for x in d["drop_links"] if int(x["to_platform"]) == 0][0]
ck(int(drop["from_x"]) == 41 and int(drop["to_x"]) == 45, "下跳边仍 from_x=41 -> to_x=45")
ck(plats[2]["x_range"][0] <= int(drop["from_x"]) <= plats[2]["x_range"][1],
   "下跳起点落在 p2 范围内")
ck(plats[0]["x_range"][0] <= int(drop["to_x"]) <= plats[0]["x_range"][1],
   "下跳落点落在 p0 范围内")

# ---------------- ② 战斗冻结时限 ----------------
print("② 战斗冻结: 秒级解冻 + 计时锚重置")
cfg = io.open(CFG, encoding="utf-8").read()
ck("max_fight_hold_s: 5.0" in cfg, "max_fight_hold_s = 5.0 (原 20)")
ck("no_dps_release_s: 4.0" in cfg, "no_dps_release_s = 4.0 (原 15)")
ck("clear_max_wait_s: 15.0" in cfg, "clear_max_wait_s = 15.0 (原 60)")
lp_src = io.open(LP, encoding="utf-8").read()
ck("self._dps_hp, self._dps_t = float(hp), now" in lp_src,
   "无伤害放行后重置计时锚 (否则下次秒放行: 日志 384s~789s 的来源)")

# ---------------- ③ 爬梯抗打断 ----------------
print("③ 爬梯: 先退一步 + 连续受击绕开该梯")
ex_src = io.open(EX, encoding="utf-8").read()
ck("爬梯受击打断 -> 先退一步" in ex_src, "受击后先退一步再抓")
ck("爬梯连续受击" in ex_src, "连续受击 >=2 -> 判失败绕开")
ck('self.penalties[("ladder", int(_eid))] = 1e6' in ex_src,
   "拉黑梯子同时压 penalties (find_route 才真的绕开)")
ck("self._climb_hits = 0" in ex_src, "每步开始重置受击计数")

# ---------------- ④ DROP/EDGE 禁刀收窄 ----------------
print("④ DROP: EDGE 只禁刀前 1.5s")
nav = ex.Navigator.__new__(ex.Navigator)
nav.state, nav.phase = "DROP", ex.EDGE
nav._air = False
nav.drop_edge_suppress_s = 1.5
nav._t_act = 100.0
nav._tick_now = 100.8                       # 刚踏出边缘 0.8s
ck(ex.Navigator.drop_critical.fget(nav) is True, "0.8s 内仍禁刀 (保轨迹)")
nav._tick_now = 103.0                       # 卡在边缘 3s
ck(ex.Navigator.drop_critical.fget(nav) is False, "3s 后恢复出刀 (不再整段白挨打)")
nav.drop_edge_suppress_s = 0.0
nav._tick_now = 105.0
ck(ex.Navigator.drop_critical.fget(nav) is True, "配置 0 = 退回旧行为(全程禁刀)")

# ---------------- ⑤ 黄点平台归属分层 ----------------
print("⑤ 黄点平台归属: x 真在平台内优先, 跨档不滞后")


def _rm():
    ps = [SimpleNamespace(id=0, x0=12, x1=104, y=50),
          SimpleNamespace(id=1, x0=46, x1=66, y=32),
          SimpleNamespace(id=2, x0=17, x1=41, y=38)]
    return SimpleNamespace(snap=10, platforms=ps)


def _loop_stub():
    st = SimpleNamespace()
    st.route_map = _rm()
    st._dot_plat = None
    st._dot_tier = None
    return st


st = _loop_stub()
p = FarmLoop._dot_plat_of(st, 36, 33)      # 站在 p2(17..41,y=38)，y 偏上 5px
ck(p is not None and p.id == 2, f"x=36,y=33 -> p{p.id if p else None} (应 p2, 不再误判 p0)")
ck(st._dot_tier == "x-in", "档位记录 x-in")

st = _loop_stub()
p = FarmLoop._dot_plat_of(st, 110, 50)     # 被怪打退到 p0 右界外 6px
ck(p is not None and p.id == 0, f"x=110 (p0 右界 104 外 6px) -> p{p.id if p else None} (宽松档兜住)")
ck(st._dot_tier == "x-out", "档位记录 x-out")

st = _loop_stub()
p = FarmLoop._dot_plat_of(st, 124, 49)     # 日志里的 OFF_ROUTE 点 (超界 20px)
ck(p is None, "x=124 (超界 20px) -> 判离线 (仍触发 OFF_ROUTE 门禁)")

# 跨档必须能换平台: 先在 p0(宽松档), 再走到 p1 正上方(严格档) -> 必须判 p1
st = _loop_stub()
st._dot_plat = st.route_map.platforms[0]
st._dot_tier = "x-out"
p = FarmLoop._dot_plat_of(st, 56, 32)
ck(p is not None and p.id == 1, f"跨档 -> p{p.id if p else None} (爬梯上来必须能换到 p1)")

# 同档近并列 -> 保持旧平台 (防 ±1px 抖动翻平台)
st = _loop_stub()
st._dot_plat = st.route_map.platforms[2]
st._dot_tier = "x-in"
p = FarmLoop._dot_plat_of(st, 40, 40)      # p2 |dy|=2, p0 |dy|=10
ck(p is not None and p.id == 2, f"近并列 -> p{p.id if p else None} (滞后生效)")

print()
_bad = [i for i, v in enumerate(ok_all) if not v]
print(f"V380 验收 {'PASS' if not _bad else 'FAIL'} ({len(ok_all)} 项断言, 失败 {len(_bad)})")
sys.exit(0 if not _bad else 1)