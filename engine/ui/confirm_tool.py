"""UM 桥接面板里的「截确认模板」工具（Tk）

用法（由页面按钮调用）：
    open_confirm_tool(self)          # self 是 MiniPage（能拿到采集帧）
交互：
    1. 弹窗显示当前采集帧（缩放显示，带坐标换算）
    2. 在画面上按住左键拖出【确认】按钮的方框
    3. 点「保存为普通态」/「保存为悬停态」→ 写入 assets/confirm/*.png
       并立刻在整帧上回测，显示最高分与命中中心
    4. 路径会自动追加到 config/farm.yaml 的 um_bridge.confirm_templates
"""

import os
import threading

import cv2
import numpy as np
import tkinter as tk

CONFIRM_DIR = os.path.join("assets", "confirm")
MAX_W, MAX_H = 960, 540          # 显示尺寸（画面 1920x1080 时缩放 0.5）


def crop_and_save(frame, box, name="confirm_normal"):
    """把 box=(x,y,w,h)（整帧坐标）裁出来存 PNG，并在整帧回测

    返回 dict(path, tw, th, score, center)
    """
    h, w = frame.shape[:2]
    x, y, bw, bh = [int(v) for v in box]
    x = max(0, min(x, w - 1))
    y = max(0, min(y, h - 1))
    bw = max(8, min(bw, w - x))
    bh = max(8, min(bh, h - y))
    tpl = frame[y:y + bh, x:x + bw].copy()
    os.makedirs(CONFIRM_DIR, exist_ok=True)
    path = os.path.join(CONFIRM_DIR, f"{name}.png")
    cv2.imwrite(path, tpl)

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    tg = cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    score, center = 0.0, (None, None)
    if tg.shape[0] <= gray.shape[0] and tg.shape[1] <= gray.shape[1]:
        res = cv2.matchTemplate(gray, tg, cv2.TM_CCOEFF_NORMED)
        _, mx, _, mloc = cv2.minMaxLoc(res)
        score = float(mx)
        center = (mloc[0] + tg.shape[1] // 2, mloc[1] + tg.shape[0] // 2)
    return {"path": path, "tw": tpl.shape[1], "th": tpl.shape[0],
            "score": score, "center": center}


def register_template(path):
    """把模板路径写进 config/farm.yaml 的 um_bridge.confirm_templates（去重）"""
    try:
        import yaml
        p = os.path.join("config", "farm.yaml")
        with open(p, encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
        ub = doc.setdefault("um_bridge", {})
        lst = list(ub.get("confirm_templates") or [])
        rel = path.replace("\\", "/")
        if rel not in lst:
            lst.append(rel)
            ub["confirm_templates"] = lst
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
            return True
    except Exception:                              # noqa: BLE001
        pass
    return False


def _grab_frame(page):
    """从页面拿最新采集帧（多种路径都试一遍）"""
    for getter in (
        lambda: page.session.cap.latest()[0],
        lambda: page.app.session.cap.latest()[0],
        lambda: page.preview_cap.latest()[0],
        lambda: page.cap.latest()[0],
    ):
        try:
            f = getter()
            if f is not None:
                return f.copy()
        except Exception:                          # noqa: BLE001
            continue
    return None


def open_confirm_tool(page):
    fr = _grab_frame(page)
    if fr is None:
        try:
            page._mini_log("⚠ 截模板：没有采集帧（先启动采集/预览）")
        except Exception:                          # noqa: BLE001
            pass
        return None

    top = tk.Toplevel()
    top.title("截取【确认】按钮模板")
    top.configure(bg="#1e1e1e")
    h, w = fr.shape[:2]
    scale = min(MAX_W / w, MAX_H / h, 1.0)
    dw, dh = int(w * scale), int(h * scale)

    info = tk.Label(top, text=f"画面 {w}x{h} · 显示缩放 {scale:.2f} · "
                              f"在画面上拖出按钮方框",
                    bg="#1e1e1e", fg="#cfcfcf", font=("Microsoft YaHei UI", 9))
    info.pack(anchor="w", padx=8, pady=(6, 2))

    canvas = tk.Canvas(top, width=dw, height=dh, bg="#000000",
                       highlightthickness=0, cursor="crosshair")
    canvas.pack(padx=8)

    # 帧 -> PPM -> PhotoImage（一次性，不影响预览性能）
    disp = cv2.resize(fr, (dw, dh), interpolation=cv2.INTER_AREA) if scale < 1 else fr
    ppm = cv2.cvtColor(disp, cv2.COLOR_BGR2RGB)
    header = f"P6 {dw} {dh} 255 ".encode()
    img = tk.PhotoImage(data=header + ppm.tobytes(), format="ppm")
    canvas.create_image(0, 0, anchor="nw", image=img)
    canvas._img = img                         # 防止被 GC

    state = {"x0": None, "y0": None, "rect": None, "box": None}

    def _to_frame(px, py):
        return int(px / scale), int(py / scale)

    def on_press(e):
        state["x0"], state["y0"] = e.x, e.y
        if state["rect"] is not None:
            canvas.delete(state["rect"])
        state["rect"] = canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                outline="#ff4040", width=2)

    def on_drag(e):
        if state["x0"] is None:
            return
        canvas.coords(state["rect"], state["x0"], state["y0"], e.x, e.y)
        x1, y1 = _to_frame(state["x0"], state["y0"])
        x2, y2 = _to_frame(e.x, e.y)
        bx, by = min(x1, x2), min(y1, y2)
        bw, bh = abs(x2 - x1), abs(y2 - y1)
        state["box"] = (bx, by, bw, bh)
        box_lbl.config(text=f"框选（整帧坐标）: {bx},{by},{bw},{bh}"
                            f"   （按钮中心 {bx + bw // 2},{by + bh // 2}）")

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)

    box_lbl = tk.Label(top, text="框选（整帧坐标）: —", bg="#1e1e1e", fg="#8ec07c",
                       font=("Consolas", 9))
    box_lbl.pack(anchor="w", padx=8, pady=(4, 2))

    res_lbl = tk.Label(top, text="", bg="#1e1e1e", fg="#e5c07b",
                       font=("Consolas", 9), justify="left")
    res_lbl.pack(anchor="w", padx=8)

    def save(name):
        box = state["box"]
        if not box or box[2] < 8 or box[3] < 6:
            res_lbl.config(text="⚠ 先在画面上拖出按钮方框（至少 8x6 像素）")
            return
        r = crop_and_save(fr, box, name=name)
        ok = register_template(r["path"])
        msg = (f"已保存 {r['path']}  ({r['tw']}x{r['th']})\n"
               f"回测最高分 {r['score']:.3f}  命中中心 {r['center']}\n"
               f"{'已写入 farm.yaml，重启桥接生效' if ok else '（farm.yaml 未改动）'}")
        if r["score"] < 0.9:
            msg += "\n⚠ 分数偏低：只截按钮本体，别带背景/光效/鼠标指针"
        res_lbl.config(text=msg)
        try:
            page._mini_log(f"[confirm] 模板已保存 {r['path']} 回测 {r['score']:.3f}")
        except Exception:                          # noqa: BLE001
            pass

    def regrab():
        f = _grab_frame(page)
        if f is None:
            res_lbl.config(text="⚠ 抓不到帧")
            return
        nonlocal fr
        fr = f
        d = cv2.resize(f, (dw, dh), interpolation=cv2.INTER_AREA) if scale < 1 else f
        rgb = cv2.cvtColor(d, cv2.COLOR_BGR2RGB)
        ni = tk.PhotoImage(data=f"P6 {dw} {dh} 255 ".encode() + rgb.tobytes(), format="ppm")
        canvas.itemconfig(canvas.find_all()[0], image=ni)
        canvas._img = ni
        state["box"] = None
        box_lbl.config(text="框选（整帧坐标）: —")
        res_lbl.config(text="已重新抓帧，请重新拖框")

    row = tk.Frame(top, bg="#1e1e1e")
    row.pack(anchor="w", padx=8, pady=8)
    tk.Button(row, text="保存为普通态", command=lambda: save("confirm_normal"),
              bg="#3a6ea5", fg="white", relief="flat", padx=10).pack(side="left")
    tk.Button(row, text="保存为悬停态", command=lambda: save("confirm_hover"),
              bg="#6a4f9e", fg="white", relief="flat", padx=10).pack(side="left", padx=8)
    tk.Button(row, text="重新抓帧", command=regrab,
              bg="#444444", fg="white", relief="flat", padx=10).pack(side="left")
    tk.Button(row, text="关闭", command=top.destroy,
              bg="#444444", fg="white", relief="flat", padx=10).pack(side="left", padx=8)

    return top