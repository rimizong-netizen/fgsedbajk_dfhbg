"""定向雕取：从指定内存区域整块导出，再按 ONNX 结构收敛出可加载的模型文件"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import sys

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
k32.OpenProcess.restype = wt.HANDLE
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.restype = wt.BOOL


def dump_region(h, base, size, out):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(base), buf, size, ctypes.byref(got)):
        print(f"  读取失败 0x{base:x} err={ctypes.get_last_error()}")
        return None
    data = buf.raw[:got.value]
    with open(out, "wb") as f:
        f.write(data)
    print(f"  已导出 0x{base:x} -> {out}  {len(data)/1048576:.1f} MB")
    return data


def find_starts(data):
    """返回所有候选 ONNX 起点（\x08 + ir_version, 紧跟 \x12\x0bpytorch）"""
    cands = []
    needle = b"pytorch"
    i = data.find(needle)
    while i >= 0:
        for back in (4, 5, 3, 6):                # "pytorch" 前 4 字节 = \x08 ir + \x12\x0b
            s = i - back
            if s >= 0 and data[s:s + 1] == b"\x08":
                cands.append(s)
                break
        i = data.find(needle, i + 1)
    # 同一处的重复候选去重
    out = []
    for s in sorted(set(cands)):
        if not any(abs(s - t) < 16 for t in out):
            out.append(s)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--base", required=True, help="十六进制区域基址，如 0x2d68dcc0000")
    ap.add_argument("--size", type=int, required=True, help="区域大小（字节）")
    ap.add_argument("--out", default=os.path.join("logs", "um_region.bin"))
    ap.add_argument("--model-out", default=os.path.join("logs", "um_model.onnx"))
    ap.add_argument("--from-file", default="", help="离线模式：直接读已导出的 .bin")
    a = ap.parse_args()

    if getattr(a, "from_file", ""):
        data = open(a.from_file, "rb").read()
        print(f"  离线读取 {a.from_file}  {len(data)/1048576:.1f} MB")
    else:
        h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, a.pid)
    base = int(a.base, 16) if a.base.startswith("0x") else int(a.base, 0)
    if getattr(a, "from_file", ""):
        pass
    else:
        if not h:
            print("❌ OpenProcess 失败")
            return 2
        data = dump_region(h, base, a.size, a.out)
        k32.CloseHandle(h)
    if data is None:
        return 2

    cands = find_starts(data)
    print(f"  候选 ONNX 起点 {len(cands)} 个: {[hex(c) for c in cands[:6]]}")
    if not cands:
        print("  ❌ 未找到候选起点")
        return 2

    import cv2
    best = None
    for s in cands:
        maxlen = len(data) - s
        size = min(maxlen, 40 * 1048576)
        while size >= 4 * 1048576:
            with open(a.model_out, "wb") as f:
                f.write(data[s:s + size])
            try:
                net = cv2.dnn.readNetFromONNX(a.model_out)
                if net is not None and not net.empty():
                    best = (s, size)
                    break
            except Exception:                      # noqa: BLE001
                pass
            size -= 512 * 1024
        if best:
            break
    if best:
        s, size = best
        print(f"  ✅ 成功: 起点 0x{s:x} 长度 {size/1048576:.1f} MB -> {a.model_out}")
        # 打印输入输出层，确认是 YOLO
        try:
            with open(a.model_out, "rb") as f:    # 简易：看输出层名
                pass
            net = cv2.dnn.readNetFromONNX(a.model_out)
            names = net.getUnconnectedOutLayersNames()
            print(f"  输出层: {names}")
            print(f"  输入尺寸: {net.getLayer(0).blobs[0].shape if net.getLayer(0).blobs else 'n/a'}")
        except Exception as e:                     # noqa: BLE001
            print(f"  读层信息失败（不影响使用）: {e}")
        return 0
    print("  ❌ 全部候选都无法被 cv2 加载")
    return 1


if __name__ == "__main__":
    sys.exit(main())