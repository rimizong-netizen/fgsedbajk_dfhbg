# -*- coding: utf-8 -*-
"""黄点 HSV 实机标定: 采 N 帧 -> 宽松 HSV 全候选 -> 按位置聚类 -> 出现率/饱和度统计

真玩家标记: 闪烁簇 (出现率 0.3~0.95) / 高饱和纯黄;
静态误检簇 (房顶高光/灯): 出现率 ~1.0, 饱和度通常偏低 -> 用于收紧 hsv_lo.S。

用法: python tools/dotcalib.py [帧数=16] [间隔s=0.12]
零注入, 不碰 kmbox。前置: 关 UI、游戏在路线上那张图、角色别动。
"""
import os
import sys
import time

import cv2
import numpy as np
import yaml

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)
sys.path.insert(0, ROOT)

from core.capture import CaptureThread        # noqa: E402
from farm.decision import Decision            # noqa: E402
from vision.anchor import WindowAnchor       # noqa: E402
from vision.extractor import Extractor       # noqa: E402
from vision.marker import PlayerPoint   # noqa: E402


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 16
    gap = float(sys.argv[2]) if len(sys.argv) > 2 else 0.12
    with open("config/farm.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    rp = cfg.get("route_point") or {}

    cap = CaptureThread()
    if not cap.start():
        print("FAIL: 采集卡打开/暖机失败")
        sys.exit(2)
    try:
        time.sleep(0.4)
        dec = Decision(WindowAnchor(), Extractor(), cfg)
        pp = PlayerPoint(rp)
        frame = None
        for _ in range(8):
            frame, _, _ = cap.latest()
            if frame is not None:
                dec.update(frame)
            time.sleep(0.06)
        assert dec.box is not None, "窗口锚点失败"

        # 宽松 HSV (比 farm.yaml 更宽, 用于发现全部可能候选)
        LOOSE_LO = np.array([15, 40, 70], np.uint8)
        LOOSE_HI = np.array([40, 255, 255], np.uint8)
        samples = []          # 每帧: [(cx,cy,area,S,V,hue,circ), ...]
        for i in range(n):
            frame, _, _ = cap.latest()
            if frame is None:
                time.sleep(gap)
                continue
            dec.update(frame)
            crop = pp.crop(frame, dec)
            if crop is None:
                print(f"[{i}] crop=None")
                time.sleep(gap)
                continue
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, LOOSE_LO, LOOSE_HI)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_SIMPLE)
            row = []
            for cnt in contours:
                a = int(cv2.contourArea(cnt))
                if not (3 <= a <= 400):
                    continue
                per = cv2.arcLength(cnt, True)
                if per <= 0:
                    continue
                circ = float(min(1.0, 4.0 * np.pi * a / (per * per)))
                m = cv2.moments(cnt)
                cx = (m["m10"] / m["m00"]) if m["m00"] else 0.0
                cy = (m["m01"] / m["m00"]) if m["m00"] else 0.0
                x, y, w, h = cv2.boundingRect(cnt)
                roi = hsv[y:y + h, x:x + w][mask[y:y + h, x:x + w] > 0]
                if len(roi) == 0:
                    continue
                row.append((float(cx), float(cy), a,
                            float(roi[:, 1].mean()), float(roi[:, 2].mean()),
                            float(roi[:, 0].mean()), circ))
            samples.append(row)
            time.sleep(gap)
        print(f"frames={len(samples)} crop={crop.shape[1]}x{crop.shape[0]}")

        # 聚类 (5px 容差, 贪心)
        clusters = []         # {x,y, hits:[rows], frames:set}
        for fi, row in enumerate(samples):
            for s in row:
                tgt = None
                for c in clusters:
                    if (s[0] - c["x"]) ** 2 + (s[1] - c["y"]) ** 2 <= 25:
                        tgt = c
                        break
                if tgt is None:
                    clusters.append({"x": s[0], "y": s[1], "rows": [s],
                                     "frames": {fi}})
                    # 新簇后更新质心
                    clusters[-1]["x"] = np.mean(
                        [r[0] for r in clusters[-1]["rows"]])
                    clusters[-1]["y"] = np.mean(
                        [r[1] for r in clusters[-1]["rows"]])
                else:
                    tgt["rows"].append(s)
                    tgt["frames"].add(fi)
                    tgt["x"] = np.mean([r[0] for r in tgt["rows"]])
                    tgt["y"] = np.mean([r[1] for r in tgt["rows"]])

        total = max(1, len(samples))
        print(f"\n{'pos':>14} {'出现率':>6} {'帧数':>4} {'area':>5} "
              f"{'S':>5} {'V':>5} {'hue':>5} {'圆度':>5}  判读")
        out = []
        for c in clusters:
            rows = c["rows"]
            if len(rows) < 3:
                continue
            pres = len(c["frames"]) / total
            a = np.mean([r[2] for r in rows])
            S = np.mean([r[3] for r in rows])
            V = np.mean([r[4] for r in rows])
            hue = np.mean([r[5] for r in rows])
            circ = np.mean([r[6] for r in rows])
            verdict = ("闪烁=真标记?" if 0.3 <= pres <= 0.95
                       else ("静态" if pres > 0.95 else "偶发"))
            out.append((pres, c, a, S, V, hue, circ, verdict))
        out.sort(key=lambda t: (-t[2]))
        for pres, c, a, S, V, hue, circ, verdict in out:
            print(f"({c['x']:6.1f},{c['y']:6.1f}) {pres:6.2f} "
                  f"{len(c['frames']):4d} {a:5.1f} {S:5.0f} {V:5.0f} "
                  f"{hue:5.1f} {circ:5.2f}  {verdict}")

        # 建议: 排除静态簇的 S/V 下限
        static_S = [S for pres, _c, _a, S, _V, _h, _ci, v in out
                    if v == "静态"]
        blink = [(c["x"], c["y"], S) for pres, c, _a, S, _V, _h, _ci, v
                 in out if v.startswith("闪烁")]
        if blink and static_S:
            bS = min(s for _x, _y, s in blink)
            hi_S = max(static_S)
            sug = int(min(255, max(hi_S + 25, bS - 10)))
            print(f"\n建议: 真标记最小 S={bS:.0f} 静态最大 S={hi_S:.0f}"
                  f" -> farm.yaml route_point.hsv_lo[1] 提到 {sug}")
        if blink:
            pos = [(round(x, 1), round(y, 1)) for x, y, _ in blink]
            print(f"真标记候选位置 (crop): {pos}")
    finally:
        cap.stop()


if __name__ == "__main__":
    main()
