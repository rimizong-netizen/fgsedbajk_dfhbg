# -*- coding: utf-8 -*-
"""怪物标定工具 (人工点框, 自测系统的一部分; 上架前可整目录删掉)

为什么要有它: 评测需要**干净的人工真值**。之前那版标定有 5~6 个框落在天空上,
把"召回 43.8%"这种错误结论一路带了下去。

怎么用:
    双击 标注工具.bat   (或 .venv\\Scripts\\python.exe tools\\mob_label.py)

    ┌ 工具条: 帧选择 / 上一帧 下一帧 / 抓一帧 / 保存 / 删选中 / 清空
    ├ 类别: 1=野猪  2=黑斧木妖  3=幼魔精灵  4=其它
    ├ 画框: 在画面上按住左键拖
    ├ 选中: 左键点框;  删除: Delete 或 右键点框;  撤销: Ctrl+Z
    ├ 翻页: A / D 或 ← →   (翻页自动保存)
    ├ 本帧无怪: 空格 (存一个空列表 —— 这对"误报率"很重要)
    └ 缩放: 滚轮;  平移: 中键或右键拖

产物 (我下一轮直接读):
    eval/labels/<帧文件名>.json     {"frame": "frames/x.png", "mobs": [{"cls":..,"box":[x,y,w,h]}]}
    eval/progress.json              总进度 (不在 labels/ 里, 免得被评测当成标定文件)
"""
# 标注工具要抓帧, 所以不设 NO_CAPTURE; 但它不发键 -> DRY 保留
from __future__ import annotations

import json
import os
import sys
import time
import tkinter as tk
from tkinter import ttk, messagebox

import shutil

import cv2
import numpy as np

# 演练: 标定工具不发任何键 (collect 卡要抓帧, 所以不设 NO_CAPTURE)
import os as _os
_os.environ.setdefault("KINGSMAN_DRY", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 专用标定目录: frames/ 里有大量带框的诊断图, 混在一起容易标错帧
FRAME_DIR = os.path.join(ROOT, "frames_label")
LABEL_DIR = os.path.join(ROOT, "eval", "labels")
PROGRESS = os.path.join(ROOT, "eval", "progress.json")

CLS = [("1", "野猪", "#3ddc84"), ("2", "黑斧木妖", "#ffb300"),
       ("3", "幼魔精灵", "#4fc3f7"), ("4", "其它", "#ff6e6e")]
SKIP_PREFIX = ("_", ".")


def _imread(path):
    return cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)


def _ppm(bgr):
    """cv2 BGR -> PPM 字节 (tk.PhotoImage 吃得最快, 项目里其它图都这么做)"""
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    return b"P6\n%d %d\n255\n" % (w, h) + rgb.tobytes()


class App:
    def __init__(self, root):
        self.root = root
        root.title("怪物标定 —— 拖框标出画面里所有怪")
        root.geometry("1600x950")
        root.configure(bg="#1e1f22")

        self._seed()
        self.frames = self._scan_frames()
        self.i = 0
        self.img = None            # 当前帧 BGR
        self.name = ""
        self.boxes = []            # [{"cls":.., "box":[x,y,w,h]}]
        self.sel = -1
        self.scale = 1.0
        self.ox = 0.0
        self.oy = 0.0
        self._drag = None
        self._pan = None
        self._undo = []
        self._photo = None
        self.dirty = False
        self._user_view = False     # 手动缩放/平移过 -> 窗口变化不再自动 fit

        self._build_ui()
        if self.frames:
            self.load(0)
        else:
            self.set_status("frames/ 里没有可标定的图 —— 点「抓一帧」从采集卡抓, 或把截图放进去")

    # ---------------------------------------------------------------- 数据
    def _seed(self):
        """第一次跑: 建目录, 并把 frames/test_last.png 拷一份当例子"""
        os.makedirs(FRAME_DIR, exist_ok=True)
        dst = os.path.join(FRAME_DIR, "test_last.png")
        src = os.path.join(ROOT, "frames", "test_last.png")
        if not os.path.isfile(dst) and os.path.isfile(src):
            try:
                shutil.copyfile(src, dst)
            except Exception:  # noqa: BLE001
                pass

    def _scan_frames(self):
        if not os.path.isdir(FRAME_DIR):
            return []
        out = [f for f in sorted(os.listdir(FRAME_DIR))
               if f.lower().endswith((".png", ".bmp", ".jpg", ".jpeg"))
               and not f.startswith(SKIP_PREFIX)]
        return out

    def label_path(self, name=None):
        n = name or self.name
        return os.path.join(LABEL_DIR, os.path.splitext(n)[0] + ".json")

    def load_labels(self, name):
        p = self.label_path(name)
        if not os.path.isfile(p):
            return [], False
        try:
            j = json.load(open(p, encoding="utf-8"))
            return [{"cls": m.get("cls") or "野猪",
                     "box": [int(v) for v in m["box"]]} for m in j.get("mobs") or []], True
        except Exception:  # noqa: BLE001
            return [], False

    def save(self, quiet=False):
        if not self.name or self.img is None:
            return
        os.makedirs(LABEL_DIR, exist_ok=True)
        p = self.label_path()
        old = None
        if os.path.isfile(p):
            try:
                old = json.load(open(p, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                old = None
        mobs = [{"cls": b["cls"], "box": [int(v) for v in b["box"]]} for b in self.boxes]
        doc = {"frame": "frames_label/" + self.name,
               "note": (old or {}).get("note") or "人工标注 (mob_label.py)",
               "mobs": mobs}
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        self.dirty = False
        self.write_progress()
        if not quiet:
            self.set_status(f"已保存 {os.path.basename(p)}: {len(mobs)} 个框")

    def write_progress(self):
        os.makedirs(os.path.dirname(PROGRESS), exist_ok=True)
        data = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "frames": {}}
        total = 0
        for f in sorted(os.listdir(LABEL_DIR)) if os.path.isdir(LABEL_DIR) else []:
            if not f.endswith(".json"):
                continue
            try:
                j = json.load(open(os.path.join(LABEL_DIR, f), encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            fr = os.path.basename(str(j.get("frame") or "")) or f
            n = len(j.get("mobs") or [])
            data["frames"][fr] = n
            total += n
        data["n_frames"] = len(data["frames"])
        data["total_mobs"] = total
        tmp = PROGRESS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PROGRESS)

    # ---------------------------------------------------------------- UI
    def _build_ui(self):
        bar = tk.Frame(self.root, bg="#26282c")
        bar.pack(side="top", fill="x")
        tk.Label(bar, text="帧", bg="#26282c", fg="#cfd3d8").pack(side="left", padx=(8, 4))
        self.cb = ttk.Combobox(bar, values=self.frames, width=34, state="readonly")
        self.cb.pack(side="left")
        self.cb.bind("<<ComboboxSelected>>", self._on_pick)

        def btn(text, cmd, w=0):
            b = tk.Button(bar, text=text, command=cmd, bg="#33363b", fg="#e8eaed",
                          activebackground="#3f444a", relief="flat", padx=8, pady=3)
            b.pack(side="left", padx=3, pady=5)
            return b

        btn("◀ 上一帧", self.prev)
        btn("下一帧 ▶", self.next)
        btn("抓一帧", self.grab)
        btn("保存 Ctrl+S", self.save)
        tk.Label(bar, text="   ", bg="#26282c").pack(side="left")
        tk.Label(bar, text="类别", bg="#26282c", fg="#cfd3d8").pack(side="left")
        self.cls_var = tk.StringVar(value="野猪")
        for key, name, color in CLS:
            rb = tk.Radiobutton(bar, text=f"{key} {name}", value=name,
                                variable=self.cls_var, bg="#26282c", fg=color,
                                selectcolor="#1e1f22", activebackground="#26282c",
                                activeforeground=color, font=("Microsoft YaHei UI", 9))
            rb.pack(side="left", padx=2)
        tk.Label(bar, text="    ", bg="#26282c").pack(side="left")
        btn("删选中 Del", self.del_sel)
        btn("清空", self.clear_all)

        self.canvas = tk.Canvas(self.root, bg="#141517", highlightthickness=0,
                                cursor="crosshair")
        self.canvas.pack(side="top", fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_motion)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<ButtonPress-3>", self.on_press_r)
        self.canvas.bind("<B3-Motion>", self.on_pan)
        self.canvas.bind("<ButtonPress-2>", self.on_pan_start)
        self.canvas.bind("<B2-Motion>", self.on_pan)
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Configure>", self._on_configure)

        self.status = tk.Label(self.root, anchor="w", bg="#26282c", fg="#9aa0a6",
                               font=("Microsoft YaHei UI", 9))
        self.status.pack(side="bottom", fill="x")

        for k in ("1", "2", "3", "4"):
            self.root.bind(f"<Key-{k}>", lambda e, kk=k: self._key_cls(kk))
        self.root.bind("<Delete>", lambda e: self.del_sel())
        self.root.bind("<BackSpace>", lambda e: self.del_sel())
        self.root.bind("<Control-z>", lambda e: self.undo())
        self.root.bind("<Control-s>", lambda e: self.save())
        self.root.bind("<space>", lambda e: self.mark_empty())
        self.root.bind("<Right>", lambda e: self.next())
        self.root.bind("<Left>", lambda e: self.prev())
        self.root.bind("d", lambda e: self.next())
        self.root.bind("a", lambda e: self.prev())
        self.root.focus_set()

    def _key_cls(self, k):
        for key, name, _c in CLS:
            if key == k:
                self.cls_var.set(name)
                self.set_status(f"当前类别: {name}")
                return

    def _on_pick(self, _e=None):
        idx = self.cb.current()
        if idx >= 0 and idx != self.i:
            self.load(idx)

    def _on_configure(self, _e=None):
        """窗口大小变了: 没手动缩放/平移过就重新适配, 否则只重画"""
        if self.img is None:
            return
        if self._user_view:
            self.redraw()
        else:
            self.fit()

    def set_status(self, msg, extra=""):
        n = len(self.boxes)
        cnt = {}
        for b in self.boxes:
            cnt[b["cls"]] = cnt.get(b["cls"], 0) + 1
        detail = "  ".join(f"{k}×{v}" for k, v in cnt.items())
        self.status.config(text=f"[{self.i + 1}/{len(self.frames)}] {self.name}   "
                                f"本帧 {n} 个  {detail}   {extra or msg}")

    # ---------------------------------------------------------------- 帧
    def load(self, idx):
        if not self.frames:
            return
        if self.dirty:
            self.save(quiet=True)
        self.i = max(0, min(idx, len(self.frames) - 1))
        self.name = self.frames[self.i]
        self.cb.set(self.name)
        p = os.path.join(FRAME_DIR, self.name)
        img = _imread(p)
        if img is None:
            self.img = None
            self.set_status(f"读不出来: {self.name}")
            return
        self.img = img
        self._user_view = False
        self.boxes, had = self.load_labels(self.name)
        self.sel = -1
        self._undo = []
        self.dirty = False
        self.fit()
        self.set_status(("已有 %d 个框 (可直接改)" % len(self.boxes)) if had else "新帧, 开始拖框")

    def next(self):
        if self.i + 1 < len(self.frames):
            self.load(self.i + 1)

    def prev(self):
        if self.i > 0:
            self.load(self.i - 1)

    def grab(self):
        try:
            cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
            if not cap.isOpened():
                messagebox.showwarning("抓帧失败", "采集卡打不开 (可能被主程序/别的程序占用)")
                return
            ok, fr = False, None
            for _ in range(6):
                ok, fr = cap.read()
                if ok and fr is not None:
                    break
            cap.release()
            if not ok or fr is None:
                messagebox.showwarning("抓帧失败", "采集卡没读出画面")
                return
            name = "label_" + time.strftime("%m%d_%H%M%S") + ".png"
            os.makedirs(FRAME_DIR, exist_ok=True)
            cv2.imencode(".png", fr)[1].tofile(os.path.join(FRAME_DIR, name))
            self.frames = self._scan_frames()
            self.cb.config(values=self.frames)
            self.load(self.frames.index(name) if name in self.frames else self.i)
            self.set_status(f"已抓 {name}")
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("抓帧失败", repr(e))

    # ---------------------------------------------------------------- 视图
    def fit(self):
        if self.img is None:
            return
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 50 or ch < 50:        # 还没布局好 (启动第一帧), 用兜底尺寸
            cw, ch = max(400, cw), max(300, ch)
        h, w = self.img.shape[:2]
        self.scale = min(cw / float(w), ch / float(h))
        self.ox = (cw - w * self.scale) / 2.0
        self.oy = (ch - h * self.scale) / 2.0
        self.redraw()

    def to_img(self, cx, cy):
        return ((cx - self.ox) / self.scale, (cy - self.oy) / self.scale)

    def redraw(self):
        c = self.canvas
        c.delete("all")
        if self.img is None:
            return
        h, w = self.img.shape[:2]
        nw = max(1, int(round(w * self.scale)))
        nh = max(1, int(round(h * self.scale)))
        interp = cv2.INTER_AREA if self.scale < 1.0 else cv2.INTER_NEAREST
        shell = cv2.resize(self.img, (nw, nh), interpolation=interp)
        self._photo = tk.PhotoImage(data=_ppm(shell), format="PPM")
        c.create_image(int(self.ox), int(self.oy), image=self._photo, anchor="nw")
        for idx, b in enumerate(self.boxes):
            x, y, bw, bh = b["box"]
            color = next((cc for _k, nm, cc in CLS if nm == b["cls"]), "#3ddc84")
            x1 = self.ox + x * self.scale
            y1 = self.oy + y * self.scale
            x2 = self.ox + (x + bw) * self.scale
            y2 = self.oy + (y + bh) * self.scale
            width = 3 if idx == self.sel else 1
            c.create_rectangle(x1, y1, x2, y2, outline=color, width=width)
            c.create_text(x1 + 3, y1 + 7, anchor="w", text=str(idx),
                          fill=color, font=("Consolas", 11, "bold"))
        if self._drag:
            x0, y0, x1, y1 = self._drag
            c.create_rectangle(x0, y0, x1, y1, outline="#ffffff", width=2, dash=(4, 3))
        self.set_status("")

    # ---------------------------------------------------------------- 鼠标
    def _hit(self, cx, cy):
        for idx in range(len(self.boxes) - 1, -1, -1):
            x, y, bw, bh = self.boxes[idx]["box"]
            x1 = self.ox + x * self.scale
            y1 = self.oy + y * self.scale
            x2 = self.ox + (x + bw) * self.scale
            y2 = self.oy + (y + bh) * self.scale
            if x1 - 3 <= cx <= x2 + 3 and y1 - 3 <= cy <= y2 + 3:
                return idx
        return -1

    def on_press(self, e):
        if self.img is None:
            return
        hit = self._hit(e.x, e.y)
        if hit >= 0:
            self.sel = hit
            self.redraw()
            return
        self.sel = -1
        self._drag = (e.x, e.y, e.x, e.y)
        self.redraw()

    def on_motion(self, e):
        if self._drag:
            x0, y0, _x1, _y1 = self._drag
            self._drag = (x0, y0, e.x, e.y)
            self.redraw()

    def on_release(self, e):
        if not self._drag:
            return
        x0, y0, x1, y1 = self._drag
        self._drag = None
        px0, py0 = self.to_img(min(x0, x1), min(y0, y1))
        px1, py1 = self.to_img(max(x0, x1), max(y0, y1))
        h, w = self.img.shape[:2]
        bx = max(0, min(int(round(px0)), w - 1))
        by = max(0, min(int(round(py0)), h - 1))
        bw = int(round(px1)) - bx
        bh = int(round(py1)) - by
        if bw < 6 or bh < 6:
            self.redraw()
            return
        bx = max(0, min(bx, w - bw))
        by = max(0, min(by, h - bh))
        bw = min(bw, w - bx)
        bh = min(bh, h - by)
        self._undo.append(list(self.boxes))
        self.boxes.append({"cls": self.cls_var.get(), "box": [bx, by, bw, bh]})
        self.sel = len(self.boxes) - 1
        self.dirty = True
        self.redraw()

    def on_press_r(self, e):
        hit = self._hit(e.x, e.y)
        if hit >= 0:
            self._undo.append(list(self.boxes))
            del self.boxes[hit]
            self.sel = -1
            self.dirty = True
            self.redraw()
            return
        self._pan = (e.x, e.y, self.ox, self.oy)

    def on_pan_start(self, e):
        self._pan = (e.x, e.y, self.ox, self.oy)

    def on_pan(self, e):
        if not self._pan:
            return
        sx, sy, ox, oy = self._pan
        self._user_view = True
        self.ox = ox + (e.x - sx)
        self.oy = oy + (e.y - sy)
        self.redraw()

    def on_wheel(self, e):
        if self.img is None:
            return
        old = self.scale
        f = 1.15 if e.delta > 0 else 1 / 1.15
        self._user_view = True
        ns = max(0.05, min(8.0, old * f))
        ix, iy = self.to_img(e.x, e.y)
        self.scale = ns
        self.ox = e.x - ix * ns
        self.oy = e.y - iy * ns
        self.redraw()

    # ---------------------------------------------------------------- 编辑
    def del_sel(self):
        if 0 <= self.sel < len(self.boxes):
            self._undo.append(list(self.boxes))
            del self.boxes[self.sel]
            self.sel = -1
            self.dirty = True
            self.redraw()

    def clear_all(self):
        if not self.boxes:
            return
        if messagebox.askyesno("清空", f"清掉本帧 {len(self.boxes)} 个框?"):
            self._undo.append(list(self.boxes))
            self.boxes = []
            self.sel = -1
            self.dirty = True
            self.redraw()

    def undo(self):
        if self._undo:
            self.boxes = self._undo.pop()
            self.sel = -1
            self.dirty = True
            self.redraw()

    def mark_empty(self):
        """本帧没怪 -> 存空列表 (评测误报率需要这种负样本)"""
        self._undo.append(list(self.boxes))
        self.boxes = []
        self.dirty = True
        self.save()
        self.set_status("本帧标记为「无怪」(空标定) —— 按 D 继续下一帧")


def main():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        pass
    root = tk.Tk()
    try:
        root.tk.call("tk", "scaling", 1.25)
    except Exception:  # noqa: BLE001
        pass
    app = App(root)
    root.protocol("WM_DELETE_WINDOW", lambda: (app.save(quiet=True), root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main()