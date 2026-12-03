# -*- coding: utf-8 -*-
"""验证: 高级参数页重排后, 原 ORPHAN_ROWS 里每个参数是否仍可编辑

这是重排的唯一真风险 —— 字段被"搬丢"就等于用户再也改不了它。
做法: 遍历 高级参数 页 与 战斗参数 页 的所有 FieldRow, 收集它们的 textvariable 名,
      再和 ORPHAN_ROWS 逐一对照。
"""
import os

import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

import sys
import time
import queue
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from ui.app import KingsmanUI           # noqa: E402
from ui.pages_adv import ORPHAN_ROWS    # noqa: E402

try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:  # noqa: BLE001
    pass

root = tk.Tk()
root.geometry("1600x950")
app = KingsmanUI(queue.Queue())
root = app.root
for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.2)


def page_of(app_obj, name):
    for t, w in app_obj.nb._items:
        if str(t).strip() == name:
            return w
    return None


def collect_fields(page):
    """-> set(变量路径字符串)"""
    out = set()

    def walk(w):
        for c in w.winfo_children():
            try:
                if c.winfo_class() == "Frame" and len(c.winfo_children()) >= 2:
                    ents = [x for x in c.winfo_children()
                            if x.winfo_class() == "Entry"]
                    if ents:
                        out.add(str(ents[0].cget("textvariable")))
            except Exception:  # noqa: BLE001
                pass
            walk(c)

    walk(page)
    return out


have = set()
for pname in ("高级参数", "战斗参数"):
    app._goto_page(pname)
    for _ in range(4):
        root.update_idletasks()
        root.update()
        time.sleep(0.15)
    pg = page_of(app, pname)
    if pg is None:
        print(f"  {pname}: 找不到页面")
        continue
    f = collect_fields(pg)
    print(f"  {pname}: {len(f)} 个可编辑字段")
    have |= f

miss = []
for vn, lbl, _unit in ORPHAN_ROWS:
    var = getattr(app, vn, None)
    if var is None:
        continue
    if str(var) not in have:
        miss.append((vn, lbl))

print(f"\n  ORPHAN 总数 {len(ORPHAN_ROWS)}; 仍找不到控件 {len(miss)}")
for vn, lbl in miss:
    print(f"    [丢] {vn:18} {lbl}")
try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass


# =====================================================================
# 设置页: 同理验一遍 —— 重排最容易把某个参数搬丢
# =====================================================================
SET_VARS = ("v_update_ms", "v_ema", "v_gate_bad", "v_gate_good", "v_min_fps",
            "v_stale", "v_ack", "v_resume", "v_bf_keys", "v_bf_cd",
            "v_bf_def", "v_wd_range", "v_wd_to")

root2 = tk.Tk()
root2.geometry("1600x950")
app2 = KingsmanUI(queue.Queue())
root2 = app2.root
for _ in range(3):
    root2.update_idletasks()
    root2.update()
    time.sleep(0.2)
app2._goto_page("设置")
for _ in range(5):
    root2.update_idletasks()
    root2.update()
    time.sleep(0.15)

pg2 = page_of(app2, "设置")
if pg2 is None:
    print("  [!!] 找不到设置页")
    miss2 = [("设置页", "页面没建出来")]
else:
    have2 = collect_fields(pg2)
    print(f"  设置: {len(have2)} 个可编辑字段")
    miss2 = []
    for vn in SET_VARS:
        var = getattr(app2, vn, None)
        if var is None:
            continue
        if str(var) not in have2:
            miss2.append((vn, "字段不在页面上"))

    # 勾选框 (BooleanVar 不走 FieldRow): 至少页面上要有那个"启用"文案
    txts = []

    def _collect_text(w):
        for c in w.winfo_children():
            try:
                t = str(c.cget("text"))
                if t:
                    txts.append(t)
            except Exception:  # noqa: BLE001
                pass
            _collect_text(c)

    _collect_text(pg2)
    if getattr(app2, "v_wd_en", None) is not None and "启用" not in txts:
        miss2.append(("v_wd_en", "看门狗勾选框没画出来"))
    # 设备信息框与保存按钮也要在
    if getattr(app2, "txt_dev", None) is None:
        miss2.append(("txt_dev", "设备信息框没了"))
    if not any("保存" in t for t in txts):
        miss2.append(("save", "保存按钮没了"))

print(f"\n  设置页: 期望字段 {len(SET_VARS) + 3}; 缺失 {len(miss2)}")
for vn, why in miss2:
    print(f"    [丢] {vn:14} {why}")
try:
    root2.destroy()
except Exception:  # noqa: BLE001
    pass

ok_all = (not miss) and (not miss2)
print(f"\nFIELDS PRESERVED {'PASS' if ok_all else 'FAIL'}")
raise SystemExit(0 if ok_all else 1)
