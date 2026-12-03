# -*- coding: utf-8 -*-
"""UI 布局体检: 不靠截图, 直接量控件几何, 找出"被裁/溢出/重叠/文字截断"

为什么不用截图: Tk 不支持 WM_PRINT, 屏幕抓取在有别的窗口时不可靠。
几何量出来的是硬事实, 而且能指到具体控件。

用法:
    .venv\\Scripts\\python.exe -X utf8 tools\\ui_layout_audit.py [--size 1600x950]
    .venv\\Scripts\\python.exe -X utf8 tools\\ui_layout_audit.py --tree   # 顺便打印控件树
"""
import os
import sys

import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")
_os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import argparse  # noqa: E402
import time  # noqa: E402
import queue
import tkinter as tk  # noqa: E402

SKIP_CLASS = (tk.Canvas, tk.Text, tk.Listbox, "Toplevel")
# 这些类本来就"吃剩下的空间", 分到小于请求值是正常的 -> 不算被裁
EXPANDABLE = ("Canvas", "Text", "Listbox", "Frame", "LabelFrame",
              "TFrame", "TLabelframe", "TPanedwindow", "PanedWindow",
              "Toplevel", "TScrollbar", "Scrollbar")


def _is_scroll(w):
    """ScrollFrame 里的内容"超出可视区"是正常的 (能滚), 不该报溢出"""
    try:
        return hasattr(w, "_sync_bar") and hasattr(w, "body")
    except Exception:  # noqa: BLE001
        return False


def walk(w, out, depth=0, in_scroll=False):
    for c in w.winfo_children():
        _in = in_scroll or _is_scroll(c)
        out.append((c, depth, _in))
        walk(c, out, depth + 1, _in)


def path_of(w, stop):
    parts = []
    cur = w
    while cur is not None and cur is not stop:
        n = cur.winfo_name()
        parts.append(n)
        cur = cur.master
    return "/".join(reversed(parts)) or "."


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="1600x950")
    ap.add_argument("--tree", action="store_true")
    a = ap.parse_args()
    sw, sh = [int(v) for v in a.size.lower().split("x")]

    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass

    from ui.app import KingsmanUI
    names = tuple(KingsmanUI.NAV_PAGES)
    root = tk.Tk()
    root.geometry(f"{sw}x{sh}")
    app = KingsmanUI(queue.Queue())
    root = app.root
    for _ in range(3):
        root.update_idletasks()
        root.update()
        time.sleep(0.2)

    problems = []
    summary = []
    for name in names:
        try:
            app._goto_page(name)
        except Exception as e:  # noqa: BLE001
            problems.append((name, "-", f"切页异常 {e!r}"))
            continue
        for _ in range(3):
            root.update_idletasks()
            root.update()
            time.sleep(0.12)
        page = None
        for t, w in getattr(app.nb, "_items", []):
            if str(t).strip() == name:
                page = w
                break
        if page is None:
            problems.append((name, "-", "找不到页面容器"))
            continue
        ws = []
        walk(page, ws)
        pw, ph = page.winfo_width(), page.winfo_height()
        n_card = sum(1 for w, _d, _s in ws if w.winfo_class() == "Frame")
        summary.append(f"  {name:12} 页面 {pw}x{ph}  控件 {len(ws):3d}  Frame {n_card:3d}")
        for w, _d, _in_sc in ws:
            if not w.winfo_ismapped():
                continue
            x, y = w.winfo_x(), w.winfo_y()
            cw, ch = w.winfo_width(), w.winfo_height()
            rw, rh = w.winfo_reqwidth(), w.winfo_reqheight()
            cls = w.winfo_class()
            p = path_of(w, page)
            if cw <= 1 or ch <= 1:
                problems.append((name, p, f"{cls} 尺寸 {cw}x{ch} (没被布局出来)"))
                continue
            # 溢出父容器
            if not _in_sc and x + cw > pw + 2:
                problems.append((name, p, f"{cls} 右溢出: x={x} w={cw} > 页宽 {pw}"))
            if not _in_sc and y + ch > ph + 2:
                problems.append((name, p, f"{cls} 下溢出: y={y} h={ch} > 页高 {ph}"))
            # 被裁: 分配到的明显小于请求的 (排除可伸缩类)
            if cls not in EXPANDABLE and rw > 8:
                if cw < rw * 0.75:
                    problems.append((name, p,
                                     f"{cls} 宽度被裁: 分到 {cw} < 请求 {rw}"))
            if cls not in EXPANDABLE and rh > 8:
                if ch < rh * 0.75:
                    problems.append((name, p,
                                     f"{cls} 高度被裁: 分到 {ch} < 请求 {rh}"))
            # 文字截断 (Label/Button): 中文≈13px/字, 英文≈7px
            txt = ""
            try:
                txt = str(w.cget("text") or "")
            except Exception:  # noqa: BLE001
                pass
            _wrap = 0
            try:
                _wrap = int(w.cget("wraplength") or 0)
            except Exception:  # noqa: BLE001
                _wrap = 0
            if txt and cls in ("Label", "Button", "Checkbutton", "Radiobutton") \
                    and _wrap <= 0:
                est = sum(13 if ord(ch) > 0x2E80 else 7 for ch in txt)
                if est > cw and cw > 4:
                    problems.append((name, p,
                                     f"{cls} 文字可能截断: 「{txt[:18]}」估宽 {est} > 实宽 {cw}"))
            if a.tree:
                summary.append(f"      {'  ' * _d}{cls:12} {x:4},{y:4} {cw:4}x{ch:<4} "
                               f"req {rw:4}x{rh:<4} {txt[:24]}")

    print("=== 页面概况 ===")
    print("\n".join(summary if a.tree else summary[:len(names)]))
    print(f"\n=== 布局问题 {len(problems)} 条 ===")
    seen = set()
    for name, p, msg in problems:
        key = (name, msg.split(":")[0])
        if key in seen and len(problems) > 60:
            continue
        seen.add(key)
        print(f"  [{name}] {p} — {msg}")
    root.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())