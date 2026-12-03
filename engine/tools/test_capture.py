"""M1-⑧ 采集卡持续性能测试 (MSMF 后端)

用法: python tools/test_capture.py [帧数=1000]

实测记录 (2026-10-07):
- cv2 5.0 的 DSHOW 后端无法设置 FOURCC -> 锁死 YUY2 -> USB2 带宽顶死 10/20fps
- MSMF 后端可协商 MJPG: 1080p 实测 ~50fps, 720p 60fps (FOURCC 读回值不可靠, 以 fps 为证据)

验收 (USB2 物理上限修正后):
- 1920x1080: >=45fps 且失败率<=5% -> PASS
- 1280x720 : >=55fps 且失败率<=5% -> PASS
"""
import json
import os
import sys
import time

import cv2

TARGET_W, TARGET_H, TARGET_FPS = 1920, 1080, 60
N_FRAMES = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
MAX_CONSEC_FAIL = 30  # 连续失败超过此数判定设备无效, 避免阻塞

BACKEND = getattr(cv2, "CAP_MSMF", cv2.CAP_DSHOW)
BACKEND_NAME = "MSMF" if BACKEND == getattr(cv2, "CAP_MSMF", -1) else "DSHOW"


def fourcc_str(v: float) -> str:
    v = int(v)
    s = "".join(chr((v >> (8 * i)) & 0xFF) for i in range(4))
    return "".join(c for c in s if c.isprintable()).strip() or "?"


def probe(max_idx: int = 6):
    """枚举视频设备索引 (仅探测可打开性)"""
    devs = []
    for i in range(max_idx):
        cap = cv2.VideoCapture(i, BACKEND)
        if cap.isOpened():
            devs.append(i)
            cap.release()
    return devs


def open_card(idx: int):
    cap = cv2.VideoCapture(idx, BACKEND)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, TARGET_W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, TARGET_H)
    cap.set(cv2.CAP_PROP_FPS, TARGET_FPS)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


def bench(idx: int, n: int):
    cap = open_card(idx)
    if cap is None:
        print(f"[idx {idx}] OPEN FAILED")
        return None
    time.sleep(0.5)  # 等 set() 生效 + 设备预热

    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps_nom = cap.get(cv2.CAP_PROP_FPS)
    fcc = fourcc_str(cap.get(cv2.CAP_PROP_FOURCC))
    print(f"[idx {idx}] handshake: {w}x{h} @ {fps_nom:.1f} fourcc_readback={fcc!r} (MSMF读回不可靠)")

    ok_count = fail = consec = 0
    first = last = prev = None
    diffs = []
    t0 = time.perf_counter()
    while ok_count + fail < n:
        ret, frame = cap.read()
        if not ret or frame is None:
            fail += 1
            consec += 1
            if consec >= MAX_CONSEC_FAIL:
                print(f"[idx {idx}] 连续失败 {consec} 次, 中止该设备")
                break
            continue
        ok_count += 1
        consec = 0
        if first is None:
            first = frame
        last = frame
        if ok_count % 100 == 0:
            if prev is not None:
                diffs.append(float(cv2.absdiff(frame, prev).mean()))
            prev = frame
    elapsed = time.perf_counter() - t0
    cap.release()

    fps = ok_count / elapsed if elapsed > 0 else 0.0
    res = {
        "idx": idx, "w": w, "h": h,
        "ok": ok_count, "fail": fail,
        "elapsed_s": round(elapsed, 2), "fps": round(fps, 1),
    }
    print(f"[idx {idx}] RESULT: {ok_count}帧/{elapsed:.2f}s -> {fps:.1f} fps (失败{fail})")

    if last is not None:
        mean_val = float(last.mean())
        d = diffs[-1] if diffs else -1.0
        res["frame_mean"] = round(mean_val, 1)
        res["motion_diff"] = round(d, 4)
        os.makedirs("frames", exist_ok=True)
        path = f"frames/capture_sample_idx{idx}.png"
        cv2.imwrite(path, last)
        print(f"[idx {idx}] 画面: 末帧均值={mean_val:.1f}(0=全黑) 百帧动态差={d:.4f} -> {path}")
    return res


def main() -> None:
    print("== M1-8 capture bench (MSMF/MJPG) ==")
    print("cv2", cv2.__version__)
    devs = probe()
    print(f"{BACKEND_NAME} 可用设备:", devs)
    if not devs:
        print("FAIL: 无可用采集设备")
        sys.exit(2)

    results = []
    for idx in devs:
        r = bench(idx, N_FRAMES)
        if r:
            results.append(r)

    print("SUMMARY:", json.dumps(results, ensure_ascii=False))

    def passed(r: dict) -> bool:
        if r["fail"] > r["ok"] * 0.05:
            return False
        return r["fps"] >= 45 if r["h"] >= 1080 else r["fps"] >= 55

    good = [r for r in results if passed(r)]
    if good:
        best = max(good, key=lambda r: r["fps"])
        print(f"PASS: idx={best['idx']} {best['w']}x{best['h']} {best['fps']}fps 持续采集达标")
        sys.exit(0)
    print("WARN: 未达标, 按 device.yaml fallback 降级重试")
    sys.exit(1)


if __name__ == "__main__":
    main()
