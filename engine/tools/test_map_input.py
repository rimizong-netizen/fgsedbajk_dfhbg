# -*- coding: utf-8 -*-
"""验证「地图框能输入」：
  · 模拟真实按键：把焦点放到 Combobox，逐字符 insert 并触发 KeyRelease
  · 每次按键后再调用 _nm_draw()（模拟页面刷新），文本不能被改回规范名
  · 过滤结果随输入收窄；回车/选中才载入
"""
import os
import queue
import sys

ROOT = r"C:\Users\Administrator\Desktop\kingsman\engine"
os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import tkinter.messagebox as _mb                      # noqa: E402
_mb.askyesno = lambda *a, **k: True
_mb.showwarning = lambda *a, **k: None
_mb.showinfo = lambda *a, **k: None
_mb.showerror = lambda *a, **k: None

from ui.app import KingsmanUI                          # noqa: E402
from ui_smoke import _grab_tab                         # noqa: E402

app = KingsmanUI(queue.Queue())
app.root.geometry("1400x900")
app.root.update()
app._nav_go(3)
for _ in range(12):
    app.root.update()
    app.root.update_idletasks()

cb = app.cb_nm_map


class _E:
    pass


# 1) 聚焦（模拟点击进入）
app.root.focus_force()
cb.focus_set()
cb.event_generate("<FocusIn>")
app.root.update()
print(f"[1] 聚焦后当前文本: {app.v_nm_map_q.get()!r}  typing={app._nm_map_typing}")
assert app.v_nm_map_q.get()

# 2) 逐字符输入「射手」（真实 insert + KeyRelease + 页面刷新）
cb.delete(0, "end")
typed = ""
for ch in "射手":
    cb.insert("end", ch)
    typed += ch
    cb.event_generate("<KeyRelease>")
    app.root.update()
    app._nm_draw()                                  # 模拟页面刷新（以前这里会冲掉文本）
text_after = app.v_nm_map_q.get()
print(f"[2] 输入『射手』后文本={text_after!r} typing={app._nm_map_typing}")
assert text_after == "射手", f"文本被覆盖成 {text_after!r}"

vals = list(cb.cget("values"))
print(f"[3] 过滤候选 {len(vals)} 条，前 3: {vals[:3]}")
assert vals and all("射" in v or "手" in v for v in vals[:5])

# 3) 继续输入成更精确的名字，仍不被覆盖
for ch in "村":
    cb.insert("end", ch)
    cb.event_generate("<KeyRelease>")
    app.root.update()
    app._nm_draw()
print(f"[4] 继续输入『射手村』-> 文本={app.v_nm_map_q.get()!r} 候选={len(list(cb.cget('values')))} 条")
assert app.v_nm_map_q.get() == "射手村"

# 4) 不弹下拉 = 焦点仍在输入框（以前每键 event_generate 会把焦点抢走）
print(f"[5] 焦点仍在输入框: {app.root.focus_get() is cb}")
assert app.root.focus_get() is cb

# 5) 回车/选中：用代号直接回车载入
cb.delete(0, "end")
cb.insert("end", "101040000")
cb.event_generate("<Return>")
app.root.update()
print(f"[6] 回车载入 -> 代号={app.v_nm_map.get()!r} 显示={app.v_nm_map_q.get()!r} "
      f"typing={app._nm_map_typing}")
assert app.v_nm_map.get() == "101040000"
assert "勇士部落东入口" in app.v_nm_map_q.get()

# 6) 失焦恢复正常显示
cb.delete(0, "end")
cb.insert("end", "射")
app.root.update()
cb.event_generate("<FocusOut>")
app.root.update()
print(f"[7] 输入一半后失焦 -> 文本恢复为当前图: {app.v_nm_map_q.get()!r}")
assert "101040000" in app.v_nm_map_q.get()

cb.event_generate("<FocusIn>")
app.root.update()
app._nm_draw()
out = os.path.join(ROOT, "logs", "p_map_input.png")
print("[8] 截图:", "OK" if _grab_tab(app, 0, out) else "FAIL")
app.root.destroy()
print("[9] 地图框输入自检 PASS")