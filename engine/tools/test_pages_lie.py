"""测谎页面接线验收：_trig 保存/清理、stop 释放采集、确认坐标与跟随同坐标系"""
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("KINGSMAN_NO_CAPTURE", "1")

import tkinter as tk  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class FakeCap:
    def __init__(self):
        self.released = []
        self.acquired = []

    def acquire(self, c="default"):
        self.acquired.append(c)
        return True

    def release(self, c="default"):
        self.released.append(c)

    def status(self):
        return {"state": "ok", "fps": 30, "fps_want": 30, "eff_fps": 30}

    def latest(self):
        import numpy as np
        return np.zeros((1080, 1920, 3), "uint8"), 1, 0.0

    def wait_new(self, seq, timeout_ms=30):
        fr, s, t = self.latest()
        return fr, 2, t


class FakePtr:
    def absolute_frame(self, x, y):
        pass

    def resync(self):
        return True


class StubSM:
    def __init__(self, cfg, log=None, now=None, sleep=None):
        self.state = "IDLE"
        self.stats = {}
        self.bound = {}

    def bind(self, **kw):
        self.bound = kw

    def force_recover(self, why="x"):
        pass

    def run(self, should_stop=None):
        pass


class StubDet:
    def __init__(self, cfg, log=None):
        self.provider_used = "stub"
        self.warm_ms = 0.0
        self.sess = object()

    def detect(self, fr):
        return []


class StubTrk:
    def __init__(self, cfg, log=None):
        self.stats = {}

    def update(self, dets):
        return {"out": None}

    def reset(self):
        pass


class StubTrig:
    def __init__(self, cfg, log=None):
        self.cfg = cfg
        self.last_box = None

    def score(self, fr):
        return 0.0, ""

    def update(self, fr):
        return False

    def cooling(self):
        return False

    def cool_down(self):
        pass



def t_probe_without_start():
    print("④ 未启动监控时「检测一帧」也能打分")
    import numpy as np
    import cv2
    import ui.pages_lie as pl
    from core.imgio import imread_u

    r = tk.Tk(); r.withdraw()
    from ui import theme
    theme.apply_theme(r)

    class T(pl.LiePageMixin):
        pass

    t = T(); t.root = r
    fr = tk.Frame(r)
    t._page_lie(fr)

    # 造一帧：把真实标题模板贴到弹窗位置
    tpl_p = "assets/trigger/tm_live_title.png"
    if not os.path.exists(tpl_p):
        print("  [skip] 缺少 tm_live_title.png")
        r.destroy()
        return
    tpl = imread_u(tpl_p, cv2.IMREAD_COLOR)
    h, w = tpl.shape[:2]
    frame = np.full((1080, 1920, 3), 45, np.uint8)
    cv2.rectangle(frame, (663, 250), (1263, 787), (210, 210, 210), -1)
    frame[252:252 + h, 668:668 + w] = tpl

    class Cap:
        def latest(self):
            return frame, 1, 0.0
        def wait_new(self, seq, timeout_ms=30):
            return frame, 2, 0.0
        def status(self):
            return {"state": "ok", "fps": 30}

    class Det:
        def __init__(self, *a, **k):
            self.sess = object()
            self.provider_used = "stub"
            self.warm_ms = 0.0
        def detect(self, fr):
            return []

    import farm.minigame.detector as dm
    dm.ShapesDetector = Det

    t._lie_capture = lambda: Cap()
    t._lie_cfg = lambda: {"trigger_templates": [tpl_p], "trigger_threshold": 0.84,
                          "trigger_threshold_mask": 0.86, "trigger_min_templates": 1,
                          "trigger_scale": 1.0, "trigger_roi": [640, 230, 640, 580],
                          "_cfg_file": "config/farm.yaml"}
    chk(getattr(t, "_trig", None) is None, "此时没有常驻触发器（未点开始监控）")

    logs = []
    t._lie_log = lambda m: logs.append(str(m))
    t._lie_probe()

    joined = "\n".join(logs)
    chk("触发分" in joined, f"日志里有触发分：{logs[-1] if logs else ''}")
    chk(getattr(t, "trig", None) is not None or getattr(t, "_probe_trig", None) is not None,
        "懒加载的触发器已创建")
    trig = getattr(t, "_probe_trig", None)
    chk(trig is not None and trig.last_score >= 0.84,
        f"临时触发器给出真实分 {getattr(trig, 'last_score', -1):.3f}")
    chk("命中=1/1" in joined, "日志带命中张数")
    r.destroy()


def main():
    import ui.pages_lie as pl

    pl.ShapesStateMachine = StubSM
    pl.TriggerDetector = StubTrig
    r = tk.Tk()
    r.withdraw()
    from ui import theme
    theme.apply_theme(r)

    class T(pl.LiePageMixin):
        pass

    t = T()
    t.root = r
    fr = tk.Frame(r)
    t._page_lie(fr)

    import farm.minigame.detector as dm
    import farm.minigame.tracker as tm
    dm.ShapesDetector = StubDet
    tm.ShapeTracker = StubTrk

    caps = []

    def _resolve():
        c = FakeCap()
        caps.append(c)
        return c, "测试采集"
    t._lie_resolve_cap = _resolve
    t._lie_capture = lambda: (caps[-1] if caps else None)
    t._lie_pointer = lambda: FakePtr()
    t._lie_cfg = lambda: {"imgsz": [256, 384], "trigger_threshold": 0.9,
                          "idle_hz": 8, "target_roi": [0, 0, 0, 0],
                          "_cfg_file": "config/farm.yaml"}

    print("① 启动后保存 _trig")
    t._lie_start()
    chk(getattr(t, "_trig", None) is not None, f"_trig 已保存（{type(getattr(t, '_trig', None)).__name__}）")
    chk(getattr(t, "_sm", None) is not None, "状态机已创建")
    chk(getattr(t, "_lie_cap", None) is not None, "采集源已登记")

    print("② 停止时释放采集 + 清理 trigger")
    t._lie_stop()
    cap = caps[-1] if caps else None
    chk(cap is not None and "lie" in cap.released, f"cap.release('lie') 被调用（{cap.released if cap else None}）")
    chk(getattr(t, "_lie_cap", None) is None, "_lie_cap 已清空")
    chk(getattr(t, "_trig", None) is None, "_trig 已清空")

    print("③ 确认坐标与跟随同坐标系")
    t._lie_frame_size = (1920, 1080)
    a = t._lie_to_screen(1200, 700)
    chk(a == (1200, 700), f"整屏采集时原样返回（{a}）")
    t._lie_frame_size = (960, 540)          # 面板尺寸 = 屏幕一半
    b = t._lie_to_screen(480, 270)
    chk(b == (960, 540), f"面板坐标系按 panel_box/screen 换算（{b}）")

    r.destroy()
    t_probe_without_start()
    print()
    if fail:
        print(f"页面接线验收 FAIL ({len(fail)} 项)")
        return 1
    print("页面接线验收 PASS（_trig / release / 坐标映射）")
    return 0


if __name__ == "__main__":
    sys.exit(main())