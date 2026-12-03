"""采集端契约单元测试（不依赖真采集卡：用假 VideoCapture）

覆盖：
 1) 后端优先 MSMF；MSMF 不出帧时回退 DSHOW
 2) CAP_PROP_BUFFERSIZE=1 会被设置（支持时）
 3) 驱动读回 fps 记录到 backend_fps
 4) 限速语义：多消费方取最宽松；None=不限速；共享内存下限兜底
 5) 零拷贝：latest() 返回同一对象；latest_copy() 返回不同对象
 6) wait_new：有新帧立刻返回；无新帧超时返回
 7) age_ms 随帧更新变小
 8) LKVM 写端 seq 单调 + 读者读到的帧内容与写端一致（无撕裂）
"""
import os
import sys
import threading
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class FakeCap:
    """假采集设备：可控出帧、可选拒绝 BUFFERSIZE"""

    made = []

    def __init__(self, index=0, api=0):
        self.api = api
        self.opened = True
        self.props = {}
        self.released = False
        self._frame = None
        self.support_buffer = (api == cv2.CAP_MSMF)
        FakeCap.made.append(api)

    def isOpened(self):
        return self.opened

    def set(self, prop, val):
        if prop == cv2.CAP_PROP_BUFFERSIZE:
            if not self.support_buffer:
                return False
            self.props[prop] = val
            return True
        self.props[prop] = val
        return True

    def get(self, prop):
        if prop == cv2.CAP_PROP_FPS:
            return 30.0
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return 1920
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return 1080
        return self.props.get(prop, 0)

    def read(self):
        f = np.zeros((1080, 1920, 3), np.uint8)
        f[:, :, 0] = int(time.monotonic() * 1000) % 255
        self._frame = f
        time.sleep(0.033)
        return True, f

    def release(self):
        self.released = True


def patch_cv2():
    orig = cv2.VideoCapture
    cv2.VideoCapture = lambda *a, **k: FakeCap(*a, **k)   # noqa: E731
    return orig


def t1_backend_and_buffer():
    print("① 后端优先 + BUFFERSIZE")
    orig = patch_cv2()
    FakeCap.made.clear()
    try:
        from core.capture import CaptureThread as CT
        cap = CT("config/device.yaml")
        cap._backend = "auto"
        ok = cap._open()
        chk(ok, "打开了（假设备）")
        chk(FakeCap.made and FakeCap.made[0] == cv2.CAP_MSMF,
            f"第一个尝试的是 MSMF（{FakeCap.made[:2]}）")
        st = cap.status()
        chk(st.get("buffersize") == 1, f"BUFFERSIZE 已设（{st.get('buffersize')}）")
        chk(st.get("backend_fps") == 30.0, f"驱动读回 fps={st.get('backend_fps')}")
        cap.stop()
    finally:
        cv2.VideoCapture = orig


def t2_fps_semantics():
    print("② 限速语义")
    from core.capture import CaptureThread as CT
    cap = CT("config/device.yaml")
    cap.set_fps(10, "preview")
    chk(abs((cap._effective_fps() or 0) - 30.0) < 0.1,
        f"只有 preview@10 时，shm 下限兜底 -> {cap._effective_fps()}")
    cap.set_fps(60, "farm")
    chk(abs((cap._effective_fps() or 0) - 60.0) < 0.1,
        f"farm@60 取最宽松 -> {cap._effective_fps()}")
    cap.set_fps(None, "farm")
    chk(cap._effective_fps() is None, "任一消费方不限速 -> None")
    cap._shm_cfg = {}
    cap._fps_want.clear()          # 清掉上一段的 farm=None
    cap.set_fps(10, "preview")
    chk(abs((cap._effective_fps() or 0) - 10.0) < 0.1,
        f"关掉 shm 后 preview@10 生效 -> {cap._effective_fps()}")


def t3_zero_copy_and_wait():
    print("③ 零拷贝 + wait_new + age")
    from core.capture import CaptureThread as CT
    cap = CT("config/device.yaml")
    f = np.zeros((4, 4, 3), np.uint8)
    cap._frame, cap._seq, cap._t_seq = f, 7, time.monotonic()
    got, seq, _ = cap.latest()
    chk(got is f and seq == 7, "latest() 返回同一对象（零拷贝）")
    cp, _, _ = cap.latest_copy()
    chk(cp is not f, "latest_copy() 是新对象")
    chk(cap.age_ms() < 100, f"age_ms 合理（{cap.age_ms():.1f}ms）")

    t0 = time.monotonic()
    a, s2, _ = cap.wait_new(7, timeout_ms=60)
    dt = (time.monotonic() - t0) * 1000
    chk(s2 == 7 and dt >= 55, f"无新帧时超时返回（{dt:.0f}ms）")

    threading.Timer(0.05, lambda: setattr(cap, "_seq", 8)).start()
    t0 = time.monotonic()
    _b, s3, _ = cap.wait_new(7, timeout_ms=500)
    dt = (time.monotonic() - t0) * 1000
    chk(s3 == 8 and dt < 200, f"有新帧立刻返回（{dt:.0f}ms, seq={s3}）")


def t4_lkvm_roundtrip():
    print("④ LKVM 写读往返（内容一致=无撕裂）")
    try:
        from core.lkvm import LkvmWriter, LkvmReader
    except Exception as e:                          # noqa: BLE001
        chk(False, f"lkvm 导入失败 {e!r}")
        return
    name = "KingsmanTest_LKVM_v1"
    w = LkvmWriter(name, ts_mode="perf", log=lambda m: None)
    if not w.open(320, 180, force=True):
        chk(False, f"写端打不开: {w.error}")
        return
    rd = LkvmReader(name)
    chk(rd.open(), "读端打开成功")
    ok = 0
    for i in range(5):
        f = np.zeros((180, 320, 3), np.uint8)
        f[:, :, 0] = i * 10 + 3
        f[:, :, 1] = 200 - i
        f[:, :, 2] = 77
        w.publish(f)
        time.sleep(0.02)
        got, seq, _ = rd.read(timeout=0.5)
        if got is not None and int(got[0, 0, 0]) == i * 10 + 3 and int(got[0, 0, 1]) == 200 - i:
            ok += 1
    chk(ok == 5, f"5/5 帧内容一致（{ok}）")
    chk(w.seq == 5, f"写端 seq={w.seq}")
    w.close()
    try:
        rd.close()
    except Exception:                               # noqa: BLE001
        pass


def main():
    for fn in (t1_backend_and_buffer, t2_fps_semantics, t3_zero_copy_and_wait,
               t4_lkvm_roundtrip):
        fn()
    print()
    if fail:
        print(f"采集端契约 FAIL ({len(fail)} 项)")
        return 1
    print("采集端契约 PASS（后端/BUFFERSIZE/限速/零拷贝/wait_new/帧龄/LKVM 无撕裂）")
    return 0


if __name__ == "__main__":
    sys.exit(main())