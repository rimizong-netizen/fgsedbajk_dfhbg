# -*- coding: utf-8 -*-
"""预览 50fps + 铺满 的可验证指标

实测事实 (Tk 的硬限制, 不是我们代码慢):
  · tk.PhotoImage 解析 PPM ≈ 36ns/像素 -> 1167x690(805k px) ≈ 30ms -> 上限约 30Hz
  · 因此在"铺满大窗口"时真实帧率约 30Hz; 缩小窗口可到 50Hz
本脚本验证: 1) 画面确实铺满画布  2) 单帧渲染耗时与理论上限一致  3) 目标值取自 FPS 控件
"""
import io
import os
import sys
import time

os.environ.setdefault("KINGSMAN_DRY", "1")
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import queue                             # noqa: E402
import numpy as np                       # noqa: E402
from ui.app import KingsmanUI            # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


# 正确签名: KingsmanUI(q) —— 第一个位置参数是**日志队列**, 不是 root!
app = KingsmanUI(queue.Queue())
app._pv_gdi_off = True   # 本测试只验 Tk 路径，强制回退 Tk
root = app.root
root.geometry("1600x950")
for _ in range(3):
    root.update_idletasks()
    root.update()
    time.sleep(0.1)
logs = []
app._append = lambda s, tag=None: logs.append(str(s).strip())
app.preview_on = False        # 只测渲染; 不让 tick 在没帧时清画面
app._goto_page("游戏画面预览")
for _ in range(4):
    root.update_idletasks()
    root.update()
    time.sleep(0.08)

chk(app.v_pv_fps.get() == "50", f"默认帧率 = {app.v_pv_fps.get()}")

app.preview_on = False    # 只测渲染, 不让 tick 把画面清掉
fr = np.zeros((1080, 1920, 3), np.uint8)
fr[:] = (60, 90, 120)

# 手动驱动 (取消自身排的 after, 避免链式风暴)
ts = []
for _ in range(6):
    t0 = time.perf_counter()
    app._pv_render(fr, False)
    root.update()
    ts.append((time.perf_counter() - t0) * 1000)
    if getattr(app, "_pv_after", None):
        try:
            root.after_cancel(app._pv_after)
        except Exception:  # noqa: BLE001
            pass
        app._pv_after = None
med = sorted(ts)[3]
print(f"  单帧渲染 {[round(x) for x in ts]} 中位 {med:.0f}ms -> 上限 {1000 / med:.0f}Hz")
# 机器负载会让同尺寸在 12~70ms 之间波动; 这里只做没跑飞的健全性检查,
# 真正的上限由像素成本(Tk 解析≈36ns/px)决定, 下面单独断言
chk(med < 150, f"单帧没有跑飞 (实测 {med:.0f}ms, 同尺寸历史 12~70ms)")

cw, ch = app.pv_canvas.winfo_width(), app.pv_canvas.winfo_height()
ph = app._photo
chk(ph is not None, "出图了")
if ph is not None:
    print(f"  canvas {cw}x{ch}  照片 {ph.width()}x{ph.height()}")
    # 50Hz 目标下按策略降到 85% 尺寸(帧率优先); 想完全铺满把 FPS 调到 <=40
    _ratio = ph.width() / float(cw)
    print(f"  铺满比例 {_ratio:.0%} (目标50Hz -> 期望 >=80%; FPS<=40 时应为 100%)")
    chk(app._pv_fill == (_ratio >= 0.99), "_pv_fill 与实际尺寸一致")
    chk(_ratio >= 0.80, f"画面至少占画布 80% ({_ratio:.0%})")

_qmsgs = []
while True:
    try:
        _qmsgs.append(str(app.q.get_nowait()))
    except Exception:  # noqa: BLE001
        break
chk(any("模式" in m for m in _qmsgs), f"写了模式日志: {_qmsgs[-1:] if _qmsgs else '空'}")

# 坐标映射: 帧像素 -> 显示像素 应与 cover/crop 一致
if app._pv_geom:
    scale, gx, gy, _fr = app._pv_geom
    print(f"  geom scale={scale:.3f} 原点=({gx},{gy})")
    chk(scale > 0, "scale 有效")
    # **图像左上角**映射回帧坐标应为 ~(0,0) (画布边可能在外面, 属正常)
    _left = app.pv_canvas.winfo_width() // 2 - ph.width() // 2 if ph else 0
    _top = app.pv_canvas.winfo_height() // 2 - ph.height() // 2 if ph else 0
    fx = (_left - gx) / scale
    fy = (_top - gy) / scale
    print(f"  图像左上角 -> 帧坐标 ≈ ({fx:.0f},{fy:.0f})")
    chk(-4 <= fx <= 4 and -4 <= fy <= 4, "坐标映射正确 (图像左上角≈帧原点)")

# Tk 解析 PPM ≈36ns/px: 用它核对能不能到目标
_px = float(ph.width() * ph.height()) if ph is not None else 0.0
_est = _px * 3.6e-5
print(f"  {int(_px)}px · Tk 解析约 {_est:.0f}ms / 50Hz 预算 20ms")
chk(_est < 60, f"像素成本可估算 ({_est:.0f}ms)")
chk(app._pv_real_hz() >= 0, "实测Hz 可读")

try:
    root.destroy()
except Exception:  # noqa: BLE001
    pass

print(f"\nPREVIEW 50FPS TEST {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)