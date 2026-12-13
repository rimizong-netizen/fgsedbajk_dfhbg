# -*- coding: utf-8 -*-
"""P2-11 自检：分级体检（全通过/断路/孤立平台/节点非法/配置一致性）+ 点击定位 + 校准写回"""
import os
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import queue                                              # noqa: E402
from ui.app import KingsmanUI                             # noqa: E402
from ui_smoke import _grab_tab                            # noqa: E402
from newmap.mapdata import MapData                        # noqa: E402
from newmap.topology import Topology                      # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(8):
    app.root.update()
    app.root.update_idletasks()

md = app._nm["md"]
topo = app._nm["topo"]
plats = [p for p in topo.platforms if p.length >= 6][:3]
p0, p1, p2 = plats
cx = lambda p: (p.cx0 + p.cx1) / 2

def load_ring(extra=None):
    route = app._nm["route"]
    route.platforms.clear(); route.links.clear(); route.ropes.clear()
    route.patrol.clear(); route.stations.clear()
    for p in (p0, p1, p2):
        route.add_platform(p.id)
    route.add_link("walk", p0.id, cx(p0), p1.id, cx(p1))
    route.add_link("jump", p1.id, cx(p1), p2.id, cx(p2))
    route.add_link("walk", p2.id, cx(p2), p0.id, cx(p0))
    route.patrol = [p0.id, p1.id, p2.id]
    if extra:
        extra(route)
    app._nm["planner"] = None
    app._nm_after_edit("测试路线")

# ---------------- 1. 完整闭环：应全部通过（可能有"未保存"提示）----------------
load_ring()
fs = app._nm_audit_show()
lv = [f["level"] for f in fs]
print(f"[1] 完整闭环体检: 错误={lv.count('err')} 警告={lv.count('warn')} 通过={lv.count('ok')}")
for f in fs:
    print("     ", f["level"], f["text"][:60])
assert lv.count("err") <= 1, fs          # 至多"当前方案未保存"一条

# ---------------- 2. 断路（删回环边）----------------
def break_ring(route):
    lk = next(x for x in route.links if x["a"] == p2.id and x["b"] == p0.id)
    route.links.remove(lk)
load_ring(break_ring)
fs2 = app._nm_audit_show()
errs = [f for f in fs2 if f["level"] == "err"]
print(f"[2] 断路体检: 错误 {len(errs)} 条")
for f in errs:
    print("     ", f["text"][:64], "| 定位:", f["sel"])
assert any(f"p{p2.id}→p{p0.id}" in f["text"] for f in errs)
broken_sel = next(f["sel"] for f in errs if f"p{p2.id}→p{p0.id}" in f["text"])

# 点击定位：切换选中 + 视图居中 + 闪烁圈
app._nm_focus_sel(broken_sel)
print(f"[3] 点击定位: sel={app._nm['sel']} 平移=({app._nm['pan_x']:.0f},"
      f"{app._nm['pan_y']:.0f}) 闪烁图元={len(app.nm_cv.find_withtag('nm_flash'))}")
assert isinstance(app._nm["sel"], tuple) and app.nm_cv.find_withtag("nm_flash")

# ---------------- 3. 孤立平台 ----------------
def add_lonely(route):
    route.add_platform(plats[4].id if len(plats) > 3 else 999999) if False else None
load_ring()
route = app._nm["route"]
lonely_pid = [p for p in topo.platforms if p.length >= 6][5].id
route.platforms.append(lonely_pid)                 # 加入路线但没有任何连接
app._nm["planner"] = None
app._nm_after_edit("加孤立平台")
fs3 = app._nm_audit_show()
warns = [f for f in fs3 if "孤立平台" in f["text"]]
print(f"[4] 孤立平台体检: 报出 {len(warns)} 条 → {[w['text'][:40] for w in warns]}")
assert warns and warns[0]["sel"] == ("plat", lonely_pid)

# ---------------- 4. 站桩点非法（x 越界） ----------------
load_ring()
route = app._nm["route"]
st = route.add_station(p1.id, cx(p1))
route.stations.append({"id": 999, "platform": p1.id, "x": float(p1.cx1) + 40.0,
                       "y": float(p1.surface_y(p1.cx1))})
app._nm["planner"] = None
app._nm_after_edit("站桩越界")
fs4 = app._nm_audit_show()
bad = [f for f in fs4 if "站桩" in f["text"] and f["level"] in ("err", "warn")]
print(f"[5] 站桩体检: {[f['text'][:52] for f in bad]}")
assert any("超出平台" in f["text"] for f in bad)

# ---------------- 5. 绳索缺绑定 ----------------
load_ring()
route = app._nm["route"]
route.ropes.append({"rid": 777, "up": None, "down": None})
app._nm["planner"] = None
app._nm_after_edit("绳索缺绑定")
fs5 = app._nm_audit_show()
rope_bad = [f for f in fs5 if "绳索 R777" in f["text"]]
print(f"[6] 绳索体检: {[f['text'][:52] for f in rope_bad]} "
      f"定位={rope_bad[0]['sel'] if rope_bad else None}")
assert rope_bad and rope_bad[0]["sel"] == ("rope", 777)

# ---------------- 6. 配置一致性 ----------------
load_ring()
fs6 = app._nm_audit_show()
cfg_lines = [f["text"] for f in fs6 if ("配置" in f["text"] or "farm.yaml" in f["text"]
                                        or "方案" in f["text"])]
print(f"[7] 配置一致性条目: {[t[:60] for t in cfg_lines]}")

# ---------------- 7. 校准入口（写回 world 段，用临时副本验证不污染真配置）----------------
import shutil, tempfile                                  # noqa: E402
import yaml as _y                                        # noqa: E402
real = os.path.join(ROOT, "config", "farm.yaml")
before = _y.safe_load(open(real, encoding="utf-8"))["world"]["foot_offset"]
tmpd = tempfile.mkdtemp(prefix="p211_")
tmp = os.path.join(tmpd, "farm.yaml")
shutil.copy2(real, tmp)
app._nm_cfg_path = lambda: tmp                            # 临时指向副本
try:
    app._nm_write_world_cfg({"foot_offset": 41.5, "gate_tol": 55})
    w = _y.safe_load(open(tmp, encoding="utf-8"))["world"]
    print(f"[8] 校准写回(副本): foot_offset={w['foot_offset']} gate_tol={w['gate_tol']} "
          f"| 真配置未被改={ _y.safe_load(open(real, encoding='utf-8'))['world']['foot_offset'] == before }")
    assert w["foot_offset"] == 41.5 and w["gate_tol"] == 55
    # 注释保留
    a = io_a = sum(1 for ln in open(real, encoding="utf-8").read().splitlines()
                   if "#" in ln and not ln.strip().startswith("#"))
    b = sum(1 for ln in open(tmp, encoding="utf-8").read().splitlines()
            if "#" in ln and not ln.strip().startswith("#"))
    print(f"[9] 行尾注释 {a} -> {b}（应相等）")
    assert a == b
finally:
    shutil.rmtree(tmpd, ignore_errors=True)
    del app._nm_cfg_path

# ---------------- 8. 刷新联动（静态层 + 动态层都重画）----------------
s0 = int(app._nm["static_draws"]); l0 = int(app._nm["live_draws"])
app._nm_draw(); app._nm_draw_live()
print(f"[10] 校准后刷新: static {s0}->{app._nm['static_draws']} "
      f"live {l0}->{app._nm['live_draws']}")
assert app._nm["static_draws"] > s0

app.root.update()
out = os.path.join(ROOT, "logs", "p211_audit.png")
print("[11] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[12] P2-11 自检 PASS")