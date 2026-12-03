"""采集 + LKVM 发布帧率基准（诊断 4.1 FPS）

用法:
    python tools\\bench_capture_fps.py                 # 空载 8 秒
    python tools\\bench_capture_fps.py --load 4        # 模拟挂机识别占 4 个满载线程
    python tools\\bench_capture_fps.py --load 4 --sec 10

输出: 采集 fps_ema / 共享内存发布 fps / 读端 seq 速率 / 单帧 read·publish 耗时 / 进程 CPU
"""
import argparse
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.pop("KINGSMAN_NO_CAPTURE", None)


def cpu_load(stop):
    """模拟挂机识别线程: 1080p 上的 numpy/OpenCV 混合负载（会大量占用 GIL）"""
    import cv2
    import numpy as np
    frame = np.random.randint(0, 255, (1080, 1920, 3), np.uint8)
    while not stop.is_set():
        small = frame[::2, ::2]
        _ = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        _ = float(small[:, :, 0].mean()), float(small[:, :, 1].std())
        _ = cv2.resize(small, (480, 270), interpolation=cv2.INTER_AREA)
        # 纯 Python 循环: 模拟"长时间持 GIL"
        s = 0
        for i in range(200000):
            s += i
        _ = s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--load", type=int, default=0, help="模拟识别负载线程数")
    ap.add_argument("--sec", type=float, default=8.0)
    ap.add_argument("--consumer-ms", type=float, default=0.0,
                    help="模拟慢消费者: 每帧处理 N 毫秒（例如测谎模型 ~220ms）")
    a = ap.parse_args()

    from core.capture import CaptureThread
    from core.lkvm import LkvmReader

    cap = CaptureThread("config/device.yaml")
    print(f"  shm 配置: {cap._shm_cfg}")
    if not cap.acquire("farm"):
        print("  ❌ 采集启动失败（没插卡 / 被占用）")
        return 2
    cap.set_fps(None, "farm")          # 挂机要求满速
    print(f"  采集已启动: {cap.status().get('backend')} "
          f"{cap.status().get('size')} @ {cap.status().get('fps_want')}")
    time.sleep(1.5)                    # 等首帧/开段

    rd = LkvmReader("LocalKVM_Frame_v1")
    rd_ok = rd.open()
    seq0 = (rd.info or {}).get("seq") or 0 if rd_ok else 0
    t0 = time.time()
    c0 = time.process_time()

    slow = {"n": 0}

    def slow_consumer():
        """按 KM 模型那样的节奏逐帧消费，统计它自己的抓帧 fps"""
        while not stop.is_set():
            r = LkvmReader("LocalKVM_Frame_v1")
            if not r.open():
                time.sleep(0.2)
                continue
            try:
                while not stop.is_set():
                    img, sq, ts = r.read(timeout=0.5)
                    if img is None:
                        continue
                    slow["n"] += 1
                    time.sleep(a.consumer_ms / 1000.0)   # 单帧处理耗时
            finally:
                r.close()

    stop = threading.Event()
    ths = [threading.Thread(target=cpu_load, args=(stop,), daemon=True)
           for _ in range(max(0, a.load))]
    if a.consumer_ms > 0:
        ths.append(threading.Thread(target=slow_consumer, daemon=True))
    for t in ths:
        t.start()

    fr0 = cap.status().get("shm_frames") or 0
    while time.time() - t0 < a.sec:
        time.sleep(0.5)

    dt = time.time() - t0
    dc = time.process_time() - c0
    st = cap.status()
    fr1 = st.get("shm_frames") or 0
    seq1 = ((rd.info or {}).get("seq") or 0) if rd_ok else 0
    # 重新读一次头拿最新 seq
    if rd_ok:
        rd._parse()
        seq1 = (rd.info or {}).get("seq") or seq1

    print("\n  === 结果 ===")
    print(f"  时长            : {dt:.1f}s  负载线程={a.load}")
    print(f"  采集 fps_ema    : {st.get('fps')}")
    print(f"  LKVM 发布帧数   : {fr1 - fr0} -> {(fr1 - fr0) / dt:.1f} fps")
    if rd_ok:
        print(f"  读端 seq 增量   : {seq1 - seq0} -> {(seq1 - seq0) / dt:.1f} fps")
    else:
        print("  读端            : 打不开（写入端未开启）")
    prof = st.get("prof") or {}
    if prof:
        print(f"  单帧 read       : {prof.get('read_ms', -1):.2f} ms")
        print(f"  单帧 publish    : {prof.get('pub_ms', -1):.2f} ms")
        print(f"  帧间隔          : {prof.get('gap_ms', -1):.2f} ms")
        print(f"  目标帧率        : {prof.get('target', 'unlimited')}")
    if a.consumer_ms > 0:
        print(f"  慢消费者抓帧    : {slow['n'] - 0} 帧 -> {slow['n'] / dt:.2f} fps "
              f"(每帧处理 {a.consumer_ms:.0f}ms)")
    print(f"  进程 CPU        : {dc / dt * 100:.0f}% (单核百分)")

    stop.set()
    rd.close()
    cap.release("farm")
    cap.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())