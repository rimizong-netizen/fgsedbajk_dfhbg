"""预览渲染基准：Tk PhotoImage(PPM) vs GDI StretchDIBits

用真实 KingsmanUI 的预览页（窗口可见但不置顶），直接调 _pv_render 计时。
"""
import os
import queue
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["KINGSMAN_NO_CAPTURE"] = "1"
os.environ.setdefault("KINGSMAN_DRY", "1")


def bench(ui, label, n=40):
    frame = np.random.randint(0, 255, (1080, 1920, 3), np.uint8)
    # 先跑 3 帧热身（首帧会建 GDI 面/缓存）
    for _ in range(3):
        ui._pv_render(frame, live=False)
        ui.root.update()
    ts = []
    for _ in range(n):
        t0 = time.monotonic()
        ui._pv_render(frame, live=False)
        ui.root.update()
        ts.append((time.monotonic() - t0) * 1000.0)
    ts.sort()
    med = ts[len(ts) // 2]
    print(f"  {label:12s} 中位 {med:6.2f} ms  最小 {ts[0]:6.2f}  最大 {ts[-1]:6.2f}  "
          f"→ 理论 {1000.0 / max(0.1, med):5.1f} fps")
    return med


def main():
    import ui.params  # noqa: F401
    from ui.app import KingsmanUI

    ui = KingsmanUI(queue.Queue())
    ui.root.geometry("1400x900+40+40")
    # 切到预览页并等布局完成（否则 canvas 还是 1x1，测量没意义）
    try:
        for i, t in enumerate(ui.nb.tabs()):
            if "预览" in str(ui.nb.tab(t, "text")):
                ui.nb.select(i)
                break
    except Exception:  # noqa: BLE001
        pass
    for _ in range(20):
        ui.root.update()
        if ui.pv_canvas.winfo_width() > 200:
            break
    ui.preview_on = True
    print(f"  预览区: {ui.pv_canvas.winfo_width()}x{ui.pv_canvas.winfo_height()}")

    print("=== 渲染耗时对比（同一窗口 1280x760 预览区） ===")
    gdi_ok = ui._pv_gdi_ok()
    print(f"  GDI 可用: {gdi_ok}")
    gdi_ms = None
    if gdi_ok:
        gdi_ms = bench(ui, "GDI")
        # 强制回退 Tk，再测一遍
        ui._pv_gdi_release()
        ui._pv_gdi_off = True
    tk_ms = bench(ui, "Tk PhotoImage")

    print("\n  === 结论 ===")
    if gdi_ms:
        print(f"  GDI {gdi_ms:.2f} ms vs Tk {tk_ms:.2f} ms -> "
              f"提升 {tk_ms / max(0.1, gdi_ms):.1f}x")
        print(f"  挂机目标 {ui.cfg['ui'].get('preview_fps_farm', 25)}Hz 时: "
              f"GDI 单帧预算占比 {gdi_ms / (1000 / 25) * 100:.1f}% / "
              f"Tk {tk_ms / (1000 / 25) * 100:.1f}%")
    ui.root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())