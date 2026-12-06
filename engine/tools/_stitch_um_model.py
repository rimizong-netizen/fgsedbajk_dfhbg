"""续接被截断的 5MB 模型：用尾部字节在内存里找后续片段，拼完整后加载"""
import os
import sys

import numpy as np
import onnxruntime as ort

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tools.scan_um_models import k32, rd, region_list  # noqa: E402

PID = int(sys.argv[1]) if len(sys.argv) > 1 else 14988
TARGETS = [0x1F9BA7CB060, 0x1F9BC157060]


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
    regs = sorted(region_list(h))
    data_by_region = []
    for base, size in regs:
        if size > 512 * 1024 * 1024:
            continue
        d = rd(h, base, size)
        if d:
            data_by_region.append((base, d))

    for addr in TARGETS:
        base, size = next((b, s) for b, s in regs if b <= addr < b + s)
        blob = rd(h, addr, base + size - addr)
        end = walk_end(blob)
        print(f"\n@0x{addr:X} 段内 {len(blob)/1048576:.2f}MB, protobuf 需 {end/1048576:.2f}MB")

        # protobuf 声明长度就在头部 graph 字段里：解析 3a <len>
        i = 0
        declared = None
        while i < 12:
            key = blob[i]; i += 1
            if key == 0x08:
                _, i = varint(blob, i)
            elif key == 0x12:
                ln, i = varint(blob, i); i += ln
            elif key in (0x1A, 0x22):
                ln, i = varint(blob, i); i += ln
            elif key == 0x3A:
                ln, i = varint(blob, i)
                declared = i + ln
                break
            else:
                break
        print(f"   头部声明的模型长度: {declared/1048576:.2f}MB" if declared else "   头部未解析到 graph")

        need = (declared or end) - len(blob)
        if need <= 0:
            print("   长度已够，直接试加载")
            try:
                got = try_load(blob[:declared or end])
                print("   ✅", got[1], got[2], got[3])
            except Exception as e:                 # noqa: BLE001
                print("   ✗", str(e)[:100])
            continue
        print(f"   缺 {need} 字节，开始在内存里找后续片段")
        tail = blob[-96:].rstrip(b"\x00")[-64:]
        found = False
        for b2, d2 in data_by_region:
            pos = d2.find(tail)
            while pos >= 0:
                cand = blob + rd(h, b2 + pos + len(tail), need + 1024)
                try:
                    got = try_load(cand[:declared])
                    print(f"   ✅ 续接成功（片段在 0x{b2+pos:X}）")
                    print("      inputs=", got[1], " outputs=", got[2], " run=", got[3])
                    fp = f"logs/um_models/model_{addr:X}_full.onnx"
                    open(fp, "wb").write(cand[:declared])
                    print("      ->", fp)
                    found = True
                    break
                except Exception:                  # noqa: BLE001
                    pos = d2.find(tail, pos + 1)
            if found:
                break
        if not found:
            print("   ✗ 没找到可利用的后续片段")
    return 0


if __name__ == "__main__":
    sys.exit(main())