# -*- coding: utf-8 -*-
"""P5/P6 实机检查: 采集 -> YOLOv8 怪物检测 + 安全守卫, 打印实时统计

用法: python tools/yolocheck.py [秒数=6]
零注入, 只读采集卡 (需 A 端游戏在前台、UI 关闭以释放设备)。
"""
import os
import sys
import time

import yaml

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.capture import CaptureThread        # noqa: E402
from farm.decision import Decision            # noqa: E402
from vision.anchor import WindowAnchor       # noqa: E402
from vision.extractor import Extractor       # noqa: E402
from vision.monster import MobYOLO       # noqa: E402
from vision.safety import SafetyWatch        # noqa: E402


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    cfg = yaml.safe_load(open("config/farm.yaml", encoding="utf-8"))
    mo = cfg.get("mob") or {}
    cap = CaptureThread()
    if not cap.start():
        print("FAIL: 采集卡打开失败 (UI 是否占用?)")
        sys.exit(2)
    try:
        time.sleep(0.4)
        dec = Decision(WindowAnchor(), Extractor(), cfg)
        y = MobYOLO(mo.get("yolo_model", "weights/best.onnx"),
                    conf=float(mo.get("detect_conf", 0.3)))
        sw = SafetyWatch(cfg.get("safety_watch") or {})
        n = hits = 0
        t0 = time.time()
        per = []
        while time.time() - t0 < secs:
            frame, _, _ = cap.latest()
            if frame is None:
                time.sleep(0.02)
                continue
            dec.update(frame)
            t = time.perf_counter()
            dets = y.detect(frame)
            per.append((time.perf_counter() - t) * 1000)
            swr = sw.check(frame) if sw.ready() else None
            n += 1
            hits += len(dets)
            if dets or swr:
                boxes = ", ".join(f"{d['cls']}@{d['conf']:.2f}"
                                  f"({d['box'][0]},{d['box'][1]},{d['box'][2]},{d['box'][3]})"
                                  for d in dets[:6])
                print(f"[{n}] anchor={dec.box and dec.box[:2]} mobs={len(dets)} "
                      f"[{boxes}] safety={swr}")
        fps = n / max(1e-6, time.time() - t0)
        avg = sum(per) / max(1, len(per))
        print(f"== {n} 帧, {fps:.1f} fps, YOLO 平均 {avg:.1f} ms/帧, "
              f"共检出 {hits} 次 ==")
        print("safety stats:", sw.stats)
    finally:
        cap.stop()


if __name__ == "__main__":
    main()
