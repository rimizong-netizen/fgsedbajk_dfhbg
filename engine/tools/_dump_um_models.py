"""稳健读取：按地址顺序拼接可读区段（小空洞补零，大空洞停止），再解模型"""
import os
import sys

import numpy as np
import onnxruntime as ort

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.scan_um_models import k32, rd, region_list  # noqa: E402

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 14988
ADDRS = [int(a, 16) for a in sys.argv[2:]] or [0x1F9A5A38060, 0x1F9BA7CB060, 0x1F9BC157060]
GAP_MAX = 1 << 20          # 超过 1MB 的空洞就停止


def read_chain(h, addr, total, regs):
    out = b""
    cur = addr
    for base, size in regs:
        end = base + size
        if end <= cur:
            continue
        if base > cur:
            gap = base - cur
            if gap > GAP_MAX or len(out) >= total:
                break
            out += b"\x00" * min(gap, total - len(out))
            cur = base
        take = min(total - len(out), end - cur)
        if take <= 0:
            break
        chunk = rd(h, cur, take)
        out += chunk
        cur += len(chunk)
        if len(chunk) < take:
            break
    return out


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


def try_load(blob):
    so = ort.SessionOptions()
    so.log_severity_level = 4
    sess = ort.InferenceSession(blob, so, providers=["CPUExecutionProvider"])
    ins = [(i.name, tuple(i.shape)) for i in sess.get_inputs()]
    outs = [(o.name, tuple(o.shape)) for o in sess.get_outputs()]
    feed = {}
    for i in sess.get_inputs():
        feed[i.name] = np.zeros([d if isinstance(d, int) else 1 for d in i.shape], np.float32)
    y = sess.run(None, feed)
    return sess, ins, outs, [tuple(t.shape) for t in y]


def main():
    h = k32.OpenProcess(0x0400 | 0x0010, False, PID)
    if not h:
        print("OpenProcess 失败")
        return 2
    regs = sorted(region_list(h))
    os.makedirs("logs/um_models", exist_ok=True)
    for addr in ADDRS:
        blob = read_chain(h, addr, 120 * 1024 * 1024, regs)
        end = walk_end(blob)
        print(f"\n@0x{addr:X} 取到 {len(blob)/1048576:.2f}MB，protobuf 长度 {end/1048576:.2f}MB")
        got = None
        for delta in range(0, 128):
            for cand in {end - delta, end + delta}:
                if 0 < cand <= len(blob):
                    try:
                        got = (cand,) + try_load(blob[:cand])
                        break
                    except Exception:              # noqa: BLE001
                        continue
            if got:
                break
        if not got:
            print("  ✗ 无法加载")
            continue
        cut, sess, ins, outs, shp = got
        print(f"  ✅ {cut/1048576:.2f}MB")
        print(f"     inputs={ins}")
        print(f"     outputs={outs} 实测={shp}")
        fp = f"logs/um_models/model_{addr:X}.onnx"
        open(fp, "wb").write(blob[:cut])
        print(f"     -> {fp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())