"""离线验证采集限速算法（不碰真采集卡）

为什么: 上一版限速睡眠**没扣 read 时间** -> 目标 10fps 实际只有 ~5.7fps ->
门禁 min_fps=10 永远过不去 -> 挂机 hold=gate -> 人物原地不动。

验证:
  [1] 预览限速 10fps 时, 实得 fps ≈ 10（不是 5.x）
  [2] 挂机登记满速(None) 后, fps 明显升上去
  [3] 预览/挂机同时存在时取"最宽松"的那个
"""
import os
import sys
import time

os.environ["KINGSMAN_NO_CAPTURE"] = "1"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np                                # noqa: E402

import core.capture as C                          # noqa: E402

OK = []


def chk(cond, msg):
    if cond:
        OK.append(msg)
        print(f"  [OK] {msg}")
    else:
        print(f"  [!!] {msg}")
        raise SystemExit(1)


class FakeCap:
    """假的 cv2.VideoCapture: read 固定耗 60ms（模拟 1080p MJPG 解码）"""

    def __init__(self):
        self.frames = 0

    def read(self):
        time.sleep(0.06)
        self.frames += 1
        return True, np.full((1080, 1920, 3), 60, np.uint8)   # 非黑(避免触发无信号判定)

    def release(self):
        pass


t = C.CaptureThread()
# 本测试只验证预览限频，关掉 lkvm_shm 的帧率下限（V308 起：共享内存开启时采集保底 30fps）
t._shm_cfg = {}; t._shm_min_fps = 0
fake = FakeCap()
t._open = lambda: (setattr(t, "_cap", fake) or True)     # 不碰设备
t._try_backend = lambda *a, **k: None
t._api_order = lambda: []
chk(t.start(), "采集线程(假设备)已启动")

print("=== 1) 预览限速 10fps（旧实现只有 ~5.7）===")
t.acquire("preview")
t.set_fps(10, "preview")
time.sleep(2.5)
fps10 = t.fps_ema
print(f"   fps_ema = {fps10:.1f}")
chk(9.0 <= fps10 <= 11.5, f"限速 10fps 实测 {fps10:.1f}（容差 8.5~11.5）")

print("=== 2) 挂机登记满速后应明显更快 ===")
t.set_fps(None, "farm")
time.sleep(2.5)
fpsfree = t.fps_ema
print(f"   fps_ema = {fpsfree:.1f}")
chk(fpsfree > fps10 * 1.3, f"满速后 {fpsfree:.1f} > 限速时 {fps10:.1f}×1.3")

print("=== 3) 两个消费方同时存在: 取最宽松 ===")
t.set_fps(10, "preview")
t.set_fps(None, "farm")
chk(t._effective_fps() is None, "预览要 10 + 挂机要满速 -> 不限制")
t2 = C.CaptureThread()
t2._shm_cfg = {}; t2._shm_min_fps = 0
t2.set_fps(10, "preview")
t2.set_fps(5, "farm")
chk(t2._effective_fps() == 10.0,
    f"两边都限速 -> 取较大值 {t2._effective_fps()}")

t.stop()
print(f"\nCAPTURE FPS TEST PASS ({len(OK)} 项)")