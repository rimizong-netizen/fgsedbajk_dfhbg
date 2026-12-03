"""真机端到端: 预览 -> 启动挂机 -> 预览是否还活着（用真采集卡, 不发按键）

不设 KINGSMAN_NO_CAPTURE（要用真采集卡）, 只设 KINGSMAN_DRY=1（注入空转, 不发键）。
跑法: .venv\\Scripts\\python.exe tools\\test_preview_farm_live.py
"""
import os
import sys
import time
import traceback

os.environ["KINGSMAN_DRY"] = "1"
os.environ.pop("KINGSMAN_NO_CAPTURE", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import tkinter as tk                              # noqa: E402

import cv2                                        # noqa: E402
import numpy as np                                # noqa: E402

from core.capture import shared_status            # noqa: E402
from ui import app as A                           # noqa: E402

root = tk.Tk()
app = A.KingsmanUI(root)
root.update()
app.pv_canvas.configure(width=900, height=505)
root.update()


def pump(sec):
    t0 = time.monotonic()
    while time.monotonic() - t0 < sec:
        root.update()
        time.sleep(0.02)


def state(tag):
    st = shared_status()
    cap = None
    try:
        cap = getattr(app.session, "cap", None) if app.session else None
    except Exception:                             # noqa: BLE001
        pass
    live = app._session_live()
    photo = getattr(app, "_photo", None) is not None
    frame = app._pv_live_frame()
    print(f"  [{tag}] live={live} preview_on={app.preview_on} "
          f"own={getattr(app, 'preview_own', None)} "
          f"session.cap={'有' if cap is not None else 'None'} "
          f"photo={photo} live_frame={'有' if frame is not None else 'None'} "
          f"capture={st.get('state')}/{st.get('detail')} fps={st.get('fps')} "
          f"age={st.get('age_s')}")
    return photo, frame


print("=== 1) 打开预览（真采集）===")
app._pv_open()
pump(20.0)
p1, f1 = state("预览")
if f1 is not None:
    cv2.imwrite(os.path.join("docs", "pv_e2e_before.png"), f1)

print("\n=== 2) 启动挂机 ===")
try:
    app._start()
except Exception:                                 # noqa: BLE001
    traceback.print_exc()
for i in range(5):
    pump(4.0)
    state(f"挂机+{(i + 1) * 2}s")
    if i == 2:
        fr = app._pv_live_frame()
        if fr is not None:
            cv2.imwrite(os.path.join("docs", "pv_e2e_after.png"), fr)

print("\n=== 3) 结论 ===")
ok_before = p1 or f1 is not None
ok_after = app._photo is not None or app._pv_live_frame() is not None
print(f"  启动挂机前有画面: {ok_before}")
print(f"  启动挂机后有画面: {ok_after}")
print("  RESULT:", "PASS" if (ok_before and ok_after) else "FAIL(预览在挂机后断了)")

try:
    app._stop()
except Exception:                                 # noqa: BLE001
    pass
pump(1.0)
root.destroy()