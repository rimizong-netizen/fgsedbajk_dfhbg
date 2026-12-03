"""抓取校准帧: python tools/grab_frame.py [名字=calib] [数量=3]

从采集卡抓帧存 frames/, 用于 ROI 标定与模板制作。
"""
import os
import sys
import time

import cv2
import yaml


def main() -> None:
    tag = sys.argv[1] if len(sys.argv) > 1 else "calib"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 3

    with open("config/device.yaml", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)["capture"]
    w, h = cfg["size"]

    cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
    if not cap.isOpened():
        print("FAIL: 打开采集卡失败")
        sys.exit(2)
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    cap.set(cv2.CAP_PROP_FPS, cfg.get("fps", 60))
    time.sleep(0.5)

    # 开流瞬态守卫: 设备重开后头几帧可能有椒盐瞬态噪声,
    # 推流到标题白区(窗口外框附近)干净才开始保存; 需窗口位于标定初值附近
    def title_std(frame) -> float:
        return float(cv2.cvtColor(frame[58:80, 300:1200], cv2.COLOR_BGR2GRAY).std())

    s, tries = float("inf"), 0
    while tries < 60 and s >= 5.0:
        ret, frame = cap.read()
        if not ret:
            print("FAIL: warmup 读帧失败")
            sys.exit(2)
        s = title_std(frame)
        tries += 1
        if s >= 5.0:
            time.sleep(0.1)
    print(f"warmup: {tries} frames, title_std={s:.2f}")
    if s >= 5.0:
        print("FAIL: 推流60帧仍有瞬态噪声, 检查信号链路")
        sys.exit(2)

    os.makedirs("frames", exist_ok=True)
    for i in range(n):
        ret, frame = cap.read()
        if not ret:
            print(f"frame {i} FAIL")
            continue
        p = f"frames/{tag}_{i}.png"
        cv2.imwrite(p, frame)
        print(p, frame.shape)
        time.sleep(0.3)
    cap.release()


if __name__ == "__main__":
    main()
