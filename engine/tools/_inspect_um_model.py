"""看清 5MB 模型的输入/输出类型与形状，并按真实 dtype 跑一次"""
import os
import sys

import numpy as np
import onnxruntime as ort

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.scan_um_models import k32, rd, region_list  # noqa: E402

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 14988
ADDRS = [int(a, 16) for a in sys.argv[2:]] or [0x1F9BA7CB060, 0x1F9BC157060]
NP = {"tensor(float)": np.float32, "tensor(float16)": np.float16,
      "tensor(uint8)": np.uint8, "tensor(int64)": np.int64, "tensor(int32)": np.int32}


def varint(buf, i):
    v = 0
    for k in range(10):
        if i + k >= len(buf):
            return None, i
        b = buf[i + k]
        v |= (b & 0x7F) << (7 * k)
        if not (b & 0x80):
            return v, i + k + 1
    return None, i


def walk_end(buf):
    i, n = 0, len(buf)
    while i < n:
        start = i
        key, i = varint(buf, i)
        if key is None:
            return start
        field, wt = key >> 3, key & 7
        if field == 0 or wt in (3, 4, 6, 7):
            return start
        if wt == 0:
            _, i = varint(buf, i)
            if i is None or i > n:
                return start
        elif wt == 2:
            ln, i = varint(buf, i)
            if ln is None or i + ln > n:
                return start
            i += ln
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        if i > n:
            return start
    return i


def main():
    h = k32.OpenProcess(0x0400 | 0x0010, False, PID)
    regs = sorted(region_list(h))
    os.makedirs("logs/um_models", exist_ok=True)
    for addr in ADDRS:
        base, size = next((b, s) for b, s in regs if b <= addr < b + s)
        blob = rd(h, addr, base + size - addr)
        end = walk_end(blob)
        ok = False
        for delta in range(0, 256):
            for cand in {end - delta, end + delta}:
                if not (0 < cand <= len(blob)):
                    continue
                try:
                    so = ort.SessionOptions()
                    so.log_severity_level = 4
                    sess = ort.InferenceSession(blob[:cand], so,
                                                providers=["CPUExecutionProvider"])
                    ok = True
                    break
                except Exception:                  # noqa: BLE001
                    continue
            if ok:
                break
        if not ok:
            print(f"\n@0x{addr:X} 加载失败")
            continue
        print(f"\n@0x{addr:X} ✅ 可加载 {cand/1048576:.2f}MB")
        for i in sess.get_inputs():
            print(f"   in  name={i.name!r} shape={i.shape} type={i.type}")
        for o in sess.get_outputs():
            print(f"   out name={o.name!r} shape={o.shape} type={o.type}")
        feed = {}
        for i in sess.get_inputs():
            shp = [d if isinstance(d, int) else 1 for d in i.shape]
            feed[i.name] = np.zeros(shp, NP.get(i.type, np.float32))
        try:
            y = sess.run(None, feed)
            print(f"   实测输出: {[tuple(t.shape) for t in y]}  dtype={[str(t.dtype) for t in y]}")
            if len(y) and len(y[0].shape) >= 2:
                print(f"   → nc 估计 = {y[0].shape[1] - 4}")
        except Exception as e:                     # noqa: BLE001
            print("   实测失败:", str(e)[:110])
        fp = f"logs/um_models/model_{addr:X}_full.onnx"
        open(fp, "wb").write(blob[:cand])
        print(f"   -> {fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())