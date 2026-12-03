"""抓一张全分辨率画面（用于截【确认】按钮模板）

用法（分析机，engine 目录；KINGSMAN 未占用采集卡时；或桥接在跑也行，采集是共享的）：
    .venv\\Scripts\\python.exe tools\\snap_frame.py
    .venv\\Scripts\\python.exe tools\\snap_frame.py --out logs/snap.png --wait 2
    .venv\\Scripts\\python.exe tools\\snap_frame.py --when-confirm   # 等按钮出现再存

输出默认 logs/snap_<时间>.png，并打印尺寸（应与 device.yaml 的 screen 一致，1920x1080）。
"""
import argparse
import os
import sys
import time

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    ap.add_argument("--wait", type=float, default=1.0, help="等采集稳定的秒数")
    a = ap.parse_args()

    from core.capture import CaptureThread
    cap = CaptureThread("config/device.yaml")
    if not cap.acquire("snap"):
        print("❌ 采集卡打不开（检查 device.yaml 的 capture 段/设备索引）")
        return 2
    time.sleep(max(0.2, a.wait))
    f, seq, ts = cap.latest()
    cap.stop()
    if f is None:
        print("❌ 没取到帧")
        return 2
    out = a.out or os.path.join("logs", time.strftime("snap_%Y%m%d_%H%M%S.png"))
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    cv2.imwrite(out, f)
    h, w = f.shape[:2]
    print(f"  已保存 {out}")
    print(f"  画面尺寸 {w}x{h}（seq={seq}）")
    print("  下一步：用小工具裁模板")
    print(f"    .venv\\Scripts\\python.exe tools\\crop_confirm.py --in {out} --box x,y,w,h")
    return 0


if __name__ == "__main__":
    sys.exit(main())