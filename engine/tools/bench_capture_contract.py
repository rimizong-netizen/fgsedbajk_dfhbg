"""采集端契约实测（真实采集卡）

测量：
  1. 后端与协商结果：backend / 驱动读回 fps / BUFFERSIZE 是否设置成功
  2. 10 秒吞吐：实际 fps、read_ms、publish_ms、gap_ms（p50/p95）
  3. 防连带限速：把 preview 降到 10fps，采集 fps 是否仍然满速
  4. LKVM 共享内存：写端 seq 速率、读端帧率、撕裂（seq 回退/重复）
  5. wait_new / age_ms 行为：视觉循环拿到的帧龄

用法：
    .venv\\Scripts\\python.exe tools\\bench_capture_contract.py
    .venv\\Scripts\\python.exe tools\\bench_capture_contract.py --seconds 6 --name LocalKVM_Frame_v1
"""
import argparse
import os
import statistics
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)


def pct(xs, q):
    if not xs:
        return 0.0
    xs = sorted(xs)
    i = min(len(xs) - 1, int(len(xs) * q))
    return xs[i]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--name", default="")
    ap.add_argument("--cfg", default="config/device.yaml")
    a = ap.parse_args()

    from core.capture import CaptureThread
    cap = CaptureThread(a.cfg)
    if not cap.acquire("bench"):
        print("❌ 采集打不开")
        return 2
    time.sleep(1.2)
    st = cap.status()
    print("=== 1) 后端与协商 ===")
    print(f"  state={st['state']} backend={st['backend']} "
          f"驱动读回fps={st['backend_fps']} BUFFERSIZE已设={bool(st['buffersize'])} "
          f"shm_on={st['shm_on']} shm={st['shm']}")

    # ---------------- 2) 吞吐 ----------------
    print(f"\n=== 2) {a.seconds:.0f}s 吞吐 ===")
    seq0 = st["seq"]
    t0 = time.monotonic()
    ages, read_ms, pub_ms, gaps = [], [], [], []
    last_seq = seq0
    while time.monotonic() - t0 < a.seconds:
        fr, seq, tseq = cap.wait_new(last_seq, timeout_ms=100)
        if seq == last_seq:
            time.sleep(0.005)
            continue
        last_seq = seq
        ages.append(cap.age_ms())
        p = cap.status()["prof"]
        if p.get("read_ms"):
            read_ms.append(float(p["read_ms"]))
        if p.get("pub_ms"):
            pub_ms.append(float(p["pub_ms"]))
        if p.get("gap_ms"):
            gaps.append(float(p["gap_ms"]))
    el = time.monotonic() - t0
    st2 = cap.status()
    fps = (st2["seq"] - seq0) / el
    print(f"  实际 fps={fps:.1f}  seq {seq0}->{st2['seq']}")
    print(f"  read_ms p50={pct(read_ms,.5):.2f} p95={pct(read_ms,.95):.2f}")
    print(f"  publish_ms p50={pct(pub_ms,.5):.2f} p95={pct(pub_ms,.95):.2f}")
    print(f"  帧间隔 gap_ms p50={pct(gaps,.5):.1f} p95={pct(gaps,.95):.1f}")
    print(f"  消费端看到帧龄 p50={pct(ages,.5):.1f}ms p95={pct(ages,.95):.1f}ms")

    # ---------------- 3) 防连带限速 ----------------
    print("\n=== 3) 防连带限速（preview 降到 10fps）===")
    cap.set_fps(10, "preview")
    seq_a = cap.status()["seq"]
    t1 = time.monotonic()
    last = seq_a
    while time.monotonic() - t1 < 3.0:
        _fr, last, _t = cap.wait_new(last, timeout_ms=100)
    seq_b = cap.status()["seq"]
    fps_low = (seq_b - seq_a) / (time.monotonic() - t1)
    eff = cap._effective_fps()
    print(f"  preview@10 时：eff_fps={eff}  实测 {fps_low:.1f} fps "
          f"({'✅ 未被压低' if fps_low > 15 else '❌ 被拖慢了'})")
    cap.set_fps(None, "preview")

    # ---------------- 4) LKVM 读写与撕裂 ----------------
    name = a.name or None
    try:
        from core.lkvm import LkvmReader
        import yaml
        with open(a.cfg, encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        shm_cfg = (cfg.get("lkvm_shm") or {})
        name = name or str(shm_cfg.get("name") or "LocalKVM_Frame_v1")
        rd = LkvmReader(name)
        if rd.open():
            print(f"\n=== 4) LKVM 读端（{name}，{a.seconds/2:.0f}s）===")
            got = 0
            back = 0
            dup = 0
            lastq = 0
            t2 = time.monotonic()
            while time.monotonic() - t2 < a.seconds / 2:
                fr, seq, ts = rd.read(timeout=0.2)
                if fr is None:
                    continue
                got += 1
                if seq < lastq:
                    back += 1
                elif seq == lastq:
                    dup += 1
                lastq = seq
                if got == 1:
                    print(f"  首帧 {fr.shape} dtype={fr.dtype}")
            el2 = time.monotonic() - t2
            print(f"  读端 {got} 帧 / {el2:.1f}s = {got/el2:.1f} fps")
            print(f"  seq 回退={back} 重复={dup} "
                  f"({'✅ 无撕裂/无回退' if back == 0 else '⚠ 有异常'})")
            print(f"  写端已发布 {rd.describe().get('published', 'n/a') if hasattr(rd,'describe') else st2['shm_frames']}")
        else:
            print(f"\n=== 4) LKVM 读端打不开: {getattr(rd, 'error', '')} ===")
    except Exception as e:                          # noqa: BLE001
        print(f"\n=== 4) LKVM 跳过: {e!r} ===")

    cap.stop()
    print("\n完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())