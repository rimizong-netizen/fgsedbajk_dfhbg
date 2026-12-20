# -*- coding: utf-8 -*-
"""地图中文名检索下拉自检：候选/过滤/选中载入/代号直填/显示同步"""
import os
import queue
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

# 测试环境：模态确认框打桩（切图会问『未保存改动是否切换』，无人点会挂住）
import tkinter.messagebox as _mb                     # noqa: E402
_mb.askyesno = lambda *a, **k: True
_mb.showwarning = lambda *a, **k: None
_mb.showinfo = lambda *a, **k: None
_mb.showerror = lambda *a, **k: None
_mb.askokcancel = lambda *a, **k: True

from ui.app import KingsmanUI                      # noqa: E402
from ui_smoke import _grab_tab                     # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)                                     # 地图与路线
for _ in range(12):
    app.root.update()
    app.root.update_idletasks()

cat = app._nm_map_catalog()
print(f"[1] 候选总数: {len(cat)}  样例: {cat[0]} | {cat[1]}")
assert len(cat) > 1000

app.cb_nm_map.configure(values=cat)
print(f"[2] 当前显示文本: {app.v_nm_map_q.get()!r}")
assert "101040000" in app.v_nm_map_q.get()

# 中文检索
app.v_nm_map_q.set("勇士")
app._nm_map_filter()
vals = list(app.cb_nm_map.cget("values"))
print(f"[3] 输入『勇士』命中 {len(vals)} 条，前 3: {vals[:3]}")
assert any("勇士部落东入口" in v for v in vals)

app.v_nm_map_q.set("射手")
app._nm_map_filter()
vals = list(app.cb_nm_map.cget("values"))
print(f"[4] 输入『射手』命中 {len(vals)} 条，前 3: {vals[:3]}")
assert any("射手" in v for v in vals)

# 代号检索
app.v_nm_map_q.set("101040000")
app._nm_map_filter()
vals = list(app.cb_nm_map.cget("values"))
print(f"[5] 输入代号『101040000』: {vals[:2]}")
assert any("101040000" in v for v in vals)

# 选本机已有的官方图 -> 载入
app.v_nm_map_q.set("101040000")
app._nm_map_filter()
pick = "勇士部落东入口 · 金银岛 · 101040000"
app.cb_nm_map.set(pick)
app._nm_map_pick()
mid = app.v_nm_map.get()
print(f"[6] 选中 {pick!r} -> 代号={mid}  已载入={app._nm.get('md') is not None}")
assert mid == "101040000" and app._nm.get("md") is not None

# 选一张本机没有官方数据的图 -> 应友好失败且不清画布
# （用不存在的代号；完整数据集下 100000000 是有的，不能拿它当“缺数据”样例）
app.v_nm_map_q.set("999999999")
app._nm_map_filter()
app.cb_nm_map.set("999999999")
app._nm_map_pick()
print(f"[6b] 缺数据图: 代号回退={app.v_nm_map.get()!r} 画布仍在={app._nm.get('md') is not None}")
assert app.v_nm_map.get() == "101040000" and app._nm.get("md") is not None

# 代号直填（老用法仍可用）
app.v_nm_map_q.set("101040000")
app.cb_nm_map.set("101040000")
app._nm_map_pick()
print(f"[7] 代号直填 -> {app.v_nm_map.get()} 显示={app.v_nm_map_q.get()!r}")
assert app.v_nm_map.get() == "101040000" and "勇士部落东入口" in app.v_nm_map_q.get()

# 代码改写代号 -> 显示自动同步
app.v_nm_map.set("101030000")
for _ in range(3):
    app.root.update()
print(f"[8] 代码改代号 101030000 -> 显示={app.v_nm_map_q.get()!r}")
assert "101030000" in app.v_nm_map_q.get()

app.v_nm_map.set("101040000")
app.cb_nm_map.set(app._nm_map_label("101040000"))
app.root.update()
out = os.path.join(ROOT, "logs", "p_map_search.png")
print("[9] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[10] 地图检索下拉自检 PASS")
