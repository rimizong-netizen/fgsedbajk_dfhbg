# -*- coding: utf-8 -*-
"""怪物血条检测 回归测试 (vision/mob_hpbar.py + mob.engine=hpbar)

[1] 合成帧: 3 根合格血条 -> 检出 3 只; 过窄/过小的绿块必须被丢掉
[2] 检出框在血条**下方** (怪物本体位置), 不是压在血条上
[3] 真实帧 (国服怀旧): 0 只命中 —— 这版平时不显示怪物血条 (结论写进代码注释)
[4] 自检 self_test() 能报"像血条的块数", 便于换版本时先探路
[5] mob.engine=hpbar 能造出检测器, 且与其它引擎同接口 (count/threshold/detect/close)
"""
import os
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from vision.mob_hpbar import DEFAULT_BGR, HpBarMobDetector  # noqa: E402


def _synth():
    fr = np.zeros((400, 600, 3), np.uint8)
    bars = [(100, 100, 160, 104), (250, 200, 320, 205), (400, 50, 440, 53)]
    for x0, y0, x1, y1 in bars:
        cv2.rectangle(fr, (x0, y0), (x1, y1), tuple(int(v) for v in DEFAULT_BGR), -1)
    cv2.rectangle(fr, (500, 300), (510, 302), DEFAULT_BGR, -1)   # 太窄
    cv2.rectangle(fr, (50, 350), (52, 352), DEFAULT_BGR, -1)     # 太小
    return fr, bars


def main():
    fr, bars = _synth()
    det = HpBarMobDetector(verbose=False)

    # [1]
    dets = det.detect(fr)
    assert len(dets) == 3, [(d["x"], d["y"], d["w"], d["h"]) for d in dets]
    print(f"[1] 合成帧 3 命中 PASS (过窄/过小已丢弃)")

    # [2] 框在血条下方
    for d in dets:
        bar_bottom = None
        for x0, y0, x1, y1 in bars:
            if abs(d["x"] + d["w"] / 2 - (x0 + x1) / 2) < 40:
                bar_bottom = y1
        assert bar_bottom is not None
        assert d["y"] >= bar_bottom, (d["y"], bar_bottom)
    print(f"[2] 检出框在血条下方 PASS (y={[d['y'] for d in dets]})")

    # [3] 真实帧 0 命中
    fp = "frames/test_last.png"
    if os.path.exists(fp):
        real = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
        n = len(det.detect(real))
        assert n == 0, f"真实帧竟然检出 {n} 只 (说明这版有血条? 请重跑一遍确认)"
        print("[3] 真实帧 0 命中 PASS (这版不显示怪物血条)")
    else:
        print("[3] SKIP (没有 frames/test_last.png)")

    # [4] 自检
    assert det.self_test(fr) >= 3
    print(f"[4] self_test PASS (合成帧 {det.self_test(fr)} 块)")

    # [5] 引擎接入
    from farm.runner import load_config
    from vision import moblib
    cfg = load_config("config/farm.yaml")
    cfg["mob"]["engine"] = "hpbar"
    d2 = moblib.make_detector(cfg, verbose=False)
    assert d2 is not None and type(d2).__name__ == "HpBarMobDetector", type(d2)
    for attr in ("count", "threshold", "detect", "close"):
        assert hasattr(d2, attr), attr
    assert d2.detect(fr)
    d2.close()
    print(f"[5] engine=hpbar 接入 PASS (阈值 {d2.threshold})")

    print("HPBAR MOB TEST PASS")


if __name__ == "__main__":
    main()
