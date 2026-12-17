# -*- coding: utf-8 -*-
"""验证：选一张「以前说缺数据」的图（遗迹发掘地Ⅲ 101030103）现在能正常载入"""
import io
import os
import queue
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import tkinter.messagebox as _mb                        # noqa: E402
_mb.askyesno = lambda *a, **k: True
_mb.showwarning = lambda *a, **k: None
_mb.showinfo = lambda *a, **k: None
_mb.showerror = lambda *a, **k: None

from ui.app import KingsmanUI                            # noqa: E402
from ui_smoke import _grab_tab                           # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(12):
    app.root.update()
    app.root.update_idletasks()

mid = "101030103"
label = app._nm_map_label(mid)
print(f"[1] 目标图标签: {label!r}")
assert mid in label

app.v_nm_map_q.set(label)
app._nm_map_filter()
vals = list(app.cb_nm_map.cget("values"))
print(f"[2] 检索『遗迹发掘地Ⅲ』命中 {len(vals)} 条: {vals[:3]}")
assert vals

app.cb_nm_map.set(label)
app._nm_map_pick()
md = app._nm.get("md")
topo = app._nm.get("topo")
print(f"[3] 载入结果: 代号={app.v_nm_map.get()!r} 数据目录={getattr(md,'root','?')} "
      f"canvas={getattr(md,'canvas_w','?')}x{getattr(md,'canvas_h','?')}")
print(f"[4] 拓扑: 平台 {len(topo.platforms)} / 绳索 {len(topo.ropes)} / 传送门 {len(topo.portals)}")
assert app.v_nm_map.get() == mid and md is not None and len(topo.platforms) > 0
assert "mxd-map-full" in str(getattr(md, "root", "")) or mid in str(getattr(md, "root", ""))

# 画布应已按新图重画（能看到平台线图元）
items = len(app.nm_cv.find_all())
print(f"[5] 画布图元数: {items}")
assert items > 20

log = app.nm_log.get("1.0", "end")
print(f"[6] 日志含『缺该图官方数据』: {'缺该图官方数据' in log}（应为 False）")
assert "缺该图官方数据" not in log

app.root.update()
out = os.path.join(ROOT, "logs", "p_map_101030103.png")
print("[7] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[8] 外部完整数据集载入自检 PASS")