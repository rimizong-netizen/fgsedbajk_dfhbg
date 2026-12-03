"""M2 提取器联调: 连续 N tick 打印 锚点置信度 + HP/MP/EXP 填充率

用法: python tools/test_extractor.py [ticks=30] [interval=0.1s]

产出:
- 控制台: tick 曲线
- frames/extractor_sample.png: 中间帧画框+数值 (人工核对)
验收: conf 全程>=阈值, 填充率在[0,1]且与画面肉眼一致
"""
import os
import sys
import time

import cv2
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from vision.anchor import WindowAnchor
from vision.extractor import Extractor


def open_cap():
    with open("config/device.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)["capture"]
    cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg["size"][0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg["size"][1])
    cap.set(cv2.CAP_PROP_FPS, cfg.get("fps", 60))
    time.sleep(0.5)
    # 开流瞬态守卫: 推流到标题白区干净再进 tick 循环(需窗口位于标定初值附近)
    s, tries = float("inf"), 0
    while tries < 60 and s >= 5.0:
        ret, fr = cap.read()
        if not ret:
            break
        s = float(cv2.cvtColor(fr[58:80, 300:1200], cv2.COLOR_BGR2GRAY).std())
        tries += 1
        if s >= 5.0:
            time.sleep(0.1)
    print(f"warmup: {tries} frames, title_std={s:.2f}")
    return cap


def annotate(frame, ext, x, y, conf, hp, mp, exp):
    vis = frame.copy()
    cv2.rectangle(vis, (x, y), (x + ext.W, y + ext.H), (0, 255, 0), 2)
    cv2.putText(vis, f"conf={conf:.3f}", (x, max(20, y - 8)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    for name, val, color in (("hp", hp, (0, 0, 255)), ("mp", mp, (255, 0, 0)),
                             ("exp", exp, (0, 255, 0))):
        rx, ry, rw, rh = ext.roi_px(f"{name}_bar", x, y)
        cv2.rectangle(vis, (rx, ry), (rx + rw, ry + rh), color, 1)
    cv2.putText(vis, f"HP {hp:.3f}  MP {mp:.3f}  EXP {exp:.3f}",
                (x + ext.W - 560, y + ext.H - 12),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
    return vis


def main() -> None:
    ticks = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    interval = float(sys.argv[2]) if len(sys.argv) > 2 else 0.1

    anchor = WindowAnchor()
    ext = Extractor()
    print(f"template std={anchor.template_std:.1f} threshold={anchor.threshold}")

    cap = open_cap()
    if not cap.isOpened():
        print("FAIL: 采集卡打开失败")
        sys.exit(2)

    confs, fhp, fmp, fexp = [], [], [], []
    annotated = None
    for i in range(ticks):
        ret, frame = cap.read()
        if not ret:
            print(f"tick{i:03d} READ FAIL")
            continue
        x, y, w, h, conf = anchor.locate(frame)
        ok = conf >= anchor.threshold
        if ok:
            hp = ext.bar_fill(frame, "hp_bar", x, y)
            mp = ext.bar_fill(frame, "mp_bar", x, y)
            exp = ext.bar_fill(frame, "exp_bar", x, y)
        else:
            hp = mp = exp = -1.0
        confs.append(conf)
        if hp >= 0:
            fhp.append(hp); fmp.append(mp); fexp.append(exp)
        print(f"tick{i:03d} conf={conf:.3f} hp={hp:.3f} mp={mp:.3f} exp={exp:.3f}")
        if i == ticks // 2:
            annotated = annotate(frame, ext, x, y, conf, max(hp, 0), max(mp, 0), max(exp, 0))
        time.sleep(interval)
    cap.release()

    if annotated is not None:
        cv2.imwrite("frames/extractor_sample.png", annotated)
        print("-> frames/extractor_sample.png")

    bad_conf = [c for c in confs if c < anchor.threshold]
    print(f"conf: min={min(confs):.3f} max={max(confs):.3f} 低于阈值={len(bad_conf)}/{len(confs)}")
    if fhp:
        print(f"hp:  min={min(fhp):.3f} max={max(fhp):.3f}")
        print(f"mp:  min={min(fmp):.3f} max={max(fmp):.3f}")
        print(f"exp: min={min(fexp):.3f} max={max(fexp):.3f}")
    if confs and not bad_conf and fhp:
        print("PASS: 锚点稳定, 填充率有效")
        sys.exit(0)
    print("FAIL: 锚点丢失或无有效读数")
    sys.exit(1)


if __name__ == "__main__":
    main()
