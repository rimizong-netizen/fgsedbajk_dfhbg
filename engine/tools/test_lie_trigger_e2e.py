"""触发→接管 端到端验收（不依赖真实录像）

用真实模板贴到合成帧上，验证：
  1) 没有弹窗的帧：IDLE 一直不触发（多 tick）
  2) 弹出弹窗：2 帧内 IDLE → PREPARE，并且调用 host_pause（让渡）
  3) 触发模板命中分 >= 阈值（归一化 >= 1.0）
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from core.imgio import imread_u  # noqa: E402
from farm.minigame.shapes_flow import IDLE, PREPARE, ShapesStateMachine  # noqa: E402
from farm.minigame.trigger import TriggerDetector  # noqa: E402

fail = []


def chk(c, m):
    print(("  [OK] " if c else "  [!!] ") + m)
    if not c:
        fail.append(m)


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


TEMPLATES = ["assets/trigger/tm_live_title.png",
             "assets/trigger/tm_live_head3s.png",
             "assets/trigger/tm_live_thumbs.png",
             "assets/trigger/tm_live_movehint.png"]


def build_frame(with_popup: bool):
    """1920x1080 背景；with_popup 时把 4 张真实弹窗模板贴到弹窗位置"""
    img = np.full((1080, 1920, 3), 45, np.uint8)
    cv2.rectangle(img, (0, 900), (1920, 1080), (25, 25, 30), -1)     # 底部 UI 带
    if not with_popup:
        # 一些干扰元素，避免"全黑"让匹配过于容易
        for x, y in ((300, 200), (900, 700), (1500, 300)):
            cv2.rectangle(img, (x, y), (x + 120, y + 60), (90, 80, 60), -1)
        return img
    # 弹窗底色（浅灰）+ 贴真实模板
    cv2.rectangle(img, (663, 250), (1263, 787), (214, 214, 214), -1)
    cv2.rectangle(img, (663, 250), (1263, 787), (140, 140, 140), 2)
    for p, (x, y) in zip(TEMPLATES, ((668, 252), (828, 326), (770, 622), (835, 428))):
        t = imread_u(p, cv2.IMREAD_COLOR)
        if t is None:
            continue
        h, w = t.shape[:2]
        img[y:y + h, x:x + w] = t
    return img


def make(cfg, frame):
    ck = Clock()
    log = []
    st = {"pause": 0, "resume": 0}
    sm = ShapesStateMachine(cfg, log=lambda m: log.append(m), now=ck.now, sleep=ck.sleep)
    td = TriggerDetector(cfg, log=lambda m: None)
    sm.bind(frame_fn=lambda: frame, detect_fn=lambda f: [], pointer=None, trigger=td,
            host_pause=lambda why: st.__setitem__("pause", st["pause"] + 1),
            host_resume=lambda why: st.__setitem__("resume", st["resume"] + 1),
            confirm_fn=lambda: True)
    return sm, td, ck, st, log


def main():
    if not all(os.path.exists(p) for p in TEMPLATES):
        print("  [skip] 缺少真实模板（先跑 tools/crop_trigger_template.py）")
        return 0
    cfg = {"trigger_templates": TEMPLATES, "trigger_threshold": 0.85,
           "trigger_roi": [0, 0, 0, 0],
           "trigger_hits": 2, "idle_hz": 8, "cooldown_s": 2.5,
           "prepare_timeout_sec": 8, "max_takeover_sec": 45}

    print("① 没有弹窗：连续 6 tick 保持 IDLE")
    sm, td, ck, st, _ = make(cfg, build_frame(False))
    states = []
    for _ in range(6):
        ck.t += 0.15
        states.append(sm.step())
    chk(all(s == IDLE for s in states), f"始终 IDLE（{set(states)}）")
    chk(td.last_score < (td.last_limit or 0.85),
        f"触发分 {td.last_score:.3f} < 阈值 {td.last_limit:.2f}")

    print("② 有弹窗：2 帧内 IDLE → PREPARE 并让渡")
    sm2, td2, ck2, st2, log2 = make(cfg, build_frame(True))
    ck2.t += 0.15
    s1 = sm2.step()
    ck2.t += 0.15
    s2 = sm2.step()
    chk(s1 == IDLE, f"第 1 帧仍 IDLE（hits=1）")
    chk(s2 == PREPARE, f"第 2 帧进入 PREPARE（{s2}）")
    chk(st2["pause"] == 1, f"让渡被调用 {st2['pause']} 次")
    chk(0.0 <= td2.last_score <= 1.0, f"触发原始分 {td2.last_score:.3f} ∈[0,1]")
    chk(td2.last_limit > 0 and td2.last_score >= td2.last_limit,
        f"原始分 {td2.last_score:.3f} ≥ 阈值 {td2.last_limit:.2f}")
    chk(any("PREPARE" in m for m in log2), "日志里有状态迁移")

    print("③ PREPARE 超时仍安全收尾")
    ck2.t += 8.5
    s3 = sm2.step()
    chk(s3 in ("RECOVER", "IDLE"), f"超时后 {s3}")
    chk(st2["resume"] >= 1, f"恢复挂机 {st2['resume']} 次")

    print()
    if fail:
        print(f"触发→接管 端到端 FAIL ({len(fail)} 项)")
        return 1
    print("触发→接管 端到端 PASS（无误触 / 2帧触发 / 让渡 / 超时恢复）")
    return 0


if __name__ == "__main__":
    sys.exit(main())