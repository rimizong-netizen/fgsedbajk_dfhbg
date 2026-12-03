# -*- coding: utf-8 -*-
"""回归: KINGSMAN_NO_CAPTURE 必须让 CaptureThread.start() 返回 False

背景 (2026-11-22): start() 走 _start_locked(), 那里直接 cv2.VideoCapture(0, CAP_MSMF),
既不认 KINGSMAN_NO_CAPTURE 也绕过 _open() 的多后端回退 —— 结果自检/打包验证时
真的把采集卡抢走, 用户正在挂机的会话因此掉线。
"""
import os
import sys

os.environ["KINGSMAN_NO_CAPTURE"] = "1"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.capture import CaptureThread   # noqa: E402

ok = []


def chk(c, msg):
    ok.append(bool(c))
    print(("  [OK] " if c else "  [!!] ") + msg)


c = CaptureThread()
r = c.start()
chk(r is False, f"start() 返回 False（实际 {r}）")
chk(c.latest()[0] is None, "没有帧")
try:
    c.stop()
except Exception as e:  # noqa: BLE001
    chk(False, f"stop() 抛异常 {e!r}")

# 第二种: 通过 Session 启动 -> 必须因为采集失败而抛错退出, 不许"假装在跑"
import threading                         # noqa: E402
os.environ["KINGSMAN_DRY"] = "1"
from farm.runner import Session, load_config   # noqa: E402

s = Session(load_config("config/farm.yaml"), minutes=0, stop=threading.Event())
th = threading.Thread(target=s.run, daemon=True)
th.start()
th.join(timeout=30)
chk(not th.is_alive(), "Session 在无采集卡时 30 秒内退出（不挂死）")
chk(s.rc != 0 or s.error, f"Session 报错退出（rc={s.rc}, error={s.error!r}）")

# 第三种: 预检用的 probe_capture 也必须跳过 (以前它直接 cv2.VideoCapture 开设备)
from core.capture import probe_capture   # noqa: E402

_ok, _det = probe_capture()
chk(_ok is False and "跳过探测" in _det, f"probe_capture 跳过（{_det}）")

print(f"\nNO-CAPTURE GUARD {'PASS' if all(ok) else 'FAIL'} ({sum(ok)}/{len(ok)})")
sys.exit(0 if all(ok) else 1)