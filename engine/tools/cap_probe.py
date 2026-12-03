"""采集卡体检：设备在不在、有没有信号、画面是否在动

用法:
    .venv\\Scripts\\python.exe tools\\cap_probe.py
    .venv\\Scripts\\python.exe tools\\cap_probe.py --mode 1920x1080@30 --frames 20

判读:
    打开失败            -> 设备不在 / 被其它程序占用 / 驱动异常
    读到帧但全是同一张   -> 有设备无信号（游戏机没输出 / 线 / 分辨率不支持）
    亮度 < 5 且方差 0    -> 黑屏（无 HDMI 信号）
    多张不同             -> 采集正常
"""
import argparse
import hashlib
import sys
import time


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--backend", default="msmf", choices=["msmf", "dshow", "any"])
    ap.add_argument("--mode", default="1920x1080@30", help="宽x高@帧率")
    ap.add_argument("--frames", type=int, default=15)
    ap.add_argument("--save", default="")
    args = ap.parse_args()

    import cv2

    w, h, fps = (int(v) for v in args.mode.lower().replace("@", "x").split("x"))
    backends = {"msmf": cv2.CAP_MSMF, "dshow": cv2.CAP_DSHOW, "any": cv2.CAP_ANY}
    cap = cv2.VideoCapture(args.index, backends[args.backend])
    if not cap.isOpened():
        print(f"[FAIL] 打不开采集设备 index={args.index} backend={args.backend}")
        print("       原因: 设备未连接 / 被其它程序占用 / 驱动异常")
        return 2

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
    cap.set(cv2.CAP_PROP_FPS, fps)
    aw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    ah = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    af = cap.get(cv2.CAP_PROP_FPS)
    print(f"[OPEN] 设备已打开  实测模式 {aw}x{ah}@{af:.0f}")

    hashes, means, stds, last = [], [], [], None
    t0 = time.monotonic()
    for _ in range(args.frames):
        ok, fr = cap.read()
        if not ok or fr is None:
            break
        hashes.append(hashlib.md5(fr.tobytes()).hexdigest()[:8])
        means.append(float(fr.mean()))
        stds.append(float(fr.std()))
        last = fr
        time.sleep(0.05)
    dt = time.monotonic() - t0
    cap.release()

    n = len(hashes)
    uniq = len(set(hashes))
    if n:
        avg_mean = sum(means) / n
        avg_std = sum(stds) / n
        print(f"[READ] {n} 帧 / {dt:.1f}s | 不同画面 {uniq} 个 | 亮度 {avg_mean:.1f} "
              f"标准差 {avg_std:.1f}")
    else:
        avg_mean = avg_std = 0.0
        print("[READ] 一帧都没读到")

    if n == 0:
        print("[结论] 设备在，但读不到帧 —— 采集线程被占用或驱动卡死，拔插一次采集卡")
        return 3
    if uniq == 1 and avg_mean < 12 and avg_std < 3:
        print("[结论] 黑屏无信号 —— 检查游戏机是否开机/输出、HDMI 线、输出分辨率")
        return 4
    if uniq == 1:
        print("[结论] 有画面但完全静止 —— 源端画面不刷新（游戏机睡眠/卡死/分辨率切换中）")
        return 5
    print("[结论] 采集正常（画面在变化）")

    if args.save and last is not None:
        cv2.imwrite(args.save, last)
        print(f"[SAVE] {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(main())