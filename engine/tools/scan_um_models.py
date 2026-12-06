"""重写 UM 模型枚举：复用已验证的指纹思路（pytorch / onnx:: / ir_version 前缀）

  相比第一版：
    · 指纹改为 b"\x08\x07\x12\x0bpytorch"（ir_version=7 + producer_name="pytorch"）等真实组合
    · 每个命中点都尝试向前回溯到 protobuf 起点，向后按 graph 长度裁一个完整模型
    · 用 onnxruntime 逐个加载，报 in/out 形状与类别数 nc；nc>1 的立刻标出来
    · 可选 --dump-dir 把能加载的模型都存出来
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x20, 0x40, 0x80}

PATS = [b"\x08\x06\x12", b"\x08\x07\x12", b"\x08\x08\x12", b"\x08\x09\x12",
        b"pytorch", b"onnxruntime", b"tf2onnx", b"onnx::"]


class MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD),
                ("__alignment1", wt.DWORD),
                ("RegionSize", ctypes.c_size_t),
                ("State", wt.DWORD),
                ("Protect", wt.DWORD),
                ("Type", wt.DWORD),
                ("__alignment2", wt.DWORD)]


k32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(MBI), ctypes.c_size_t]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.OpenProcess.restype = wt.HANDLE
k32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.ReadProcessMemory.restype = wt.BOOL


def regions(h):
    addr = 0
    max_addr = 0x7FFFFFFFFFFF
    while addr < max_addr:
        mbi = MBI()
        n = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                               ctypes.sizeof(mbi))
        if not n:
            break
        base = int(mbi.BaseAddress or 0)
        size = int(mbi.RegionSize or 0)
        if (mbi.State == MEM_COMMIT and size
                and not (mbi.Protect & PAGE_GUARD)
                and mbi.Protect != PAGE_NOACCESS
                and (mbi.Protect & 0xFF) in READABLE):
            yield base, size
        addr = base + size
        if size == 0:
            addr += 0x1000


def rd(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    n = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(n)):
        return b""
    return buf.raw[:n.value]


def region_list(h):
    return list(regions(h))


def rd_span(h, addr, total, regs):
    """跨区段连续读（模型常跨两个 VirtualAlloc 块）"""
    out = b""
    cur = addr
    left = total
    for base, size in regs:
        end = base + size
        if cur < base or cur >= end:
            continue
        take = min(left, end - cur)
        chunk = rd(h, cur, take)
        out += chunk
        left -= len(chunk)
        cur += len(chunk)
        if left <= 0 or len(chunk) < take:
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


def find_start(data, hit):
    """从命中点向前找 protobuf 起点（ir_version: 0x08 + 小整数）"""
    lo = max(0, hit - 4096)
    for i in range(min(hit + 1, len(data) - 3), lo, -1):
        if data[i] == 0x08 and data[i + 1] in (6, 7, 8, 9) and data[i + 2] in (0x12, 0x10, 0x1A, 0x22):
            return i
    return None


def graph_len_at(data, start):
    """在起始处按 protobuf 走子字段，找到 graph(7) 的长度，返回整模型长度估计"""
    i = start
    while i + 1 < len(data):
        key = data[i]
        field = key >> 3
        wtype = key & 7
        i += 1
        if wtype == 0:
            _, i = varint(data, i)
        elif wtype == 2:
            ln, i2 = varint(data, i)
            if ln is None:
                return None
            if field == 7:                       # graph
                return (i2 + ln) - start
            i = i2 + ln
        else:
            return None
    return None


def probe(blob):
    try:
        import numpy as np
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.log_severity_level = 4
        sess = ort.InferenceSession(blob, so, providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0]
        out = sess.get_outputs()[0]
        h, w = 512, 768
        if isinstance(inp.shape[2], int):
            h = inp.shape[2]
        if isinstance(inp.shape[3], int):
            w = inp.shape[3]
        y = sess.run(None, {inp.name: np.zeros((1, 3, h, w), np.float32)})[0]
        shape = tuple(y.shape)
        nc = int(shape[1]) - 4 if len(shape) >= 2 else -1
        return True, tuple(inp.shape), shape, nc
    except Exception as e:                         # noqa: BLE001
        return False, str(e)[:90], None, -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int)
    ap.add_argument("--name", default="*")
    ap.add_argument("--dump-dir", default="")
    ap.add_argument("--window-mb", type=float, default=200.0,
                    help="命中点后最多取多少 MB 找模型边界")
    a = ap.parse_args()

    pid = a.pid
    if not pid:
        import subprocess
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              f"Get-Process | Where-Object {{ $_.ProcessName -like '{a.name}' }} | "
                              "Select-Object -First 1 -ExpandProperty Id"],
                            capture_output=True, text=True)
        s = (out.stdout or "").strip()
        pid = int(s) if s.isdigit() else None
    if not pid:
        print(f"❌ 没找到进程（name={a.name!r}）")
        return 2

    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        print("❌ OpenProcess 失败")
        return 3
    print(f"=== 目标 pid={pid}，开始扫内存 ===")
    win = int(a.window_mb * 1024 * 1024)
    regs = region_list(h)
    hits = []
    total = 0
    for base, size in regs:
        if size > 512 * 1024 * 1024:
            continue
        data = rd(h, base, size)
        if not data:
            continue
        total += len(data)
        for pat in PATS:
            i = data.find(pat)
            while i >= 0:
                st = find_start(data, i)
                if st is not None:
                    hits.append(base + st)
                i = data.find(pat, i + 1)
    print(f"  扫描 {total/1048576:.0f}MB，候选起点 {len(hits)} 个")

    ok_n, multi = 0, 0
    for addr in sorted(set(hits)):
        blob_all = rd_span(h, addr, win, regs)
        if not blob_all:
            continue
        # 长度未知：从整窗开始每次缩 8MB，直到 onnxruntime 能加载
        step = 8 * 1024 * 1024
        size = len(blob_all)
        got = None
        while size >= 4 * 1024 * 1024:
            ok, ins, outs, nc = probe(blob_all[:size])
            if ok:
                got = (size, ins, outs, nc)
                break
            size -= step
        if not got:
            print(f"  x @0x{addr:X} 未能裁出可加载模型（{len(blob_all)/1048576:.0f}MB 窗口）")
            continue
        size, ins, outs, nc = got
        ok_n += 1
        flag = "  <-- nc>1! 可能是真假分类器" if nc > 1 else ""
        print(f"  OK @0x{addr:X} {size/1048576:6.1f}MB in={ins} out={outs} nc={nc}{flag}")
        if nc > 1:
            multi += 1
        if a.dump_dir:
            os.makedirs(a.dump_dir, exist_ok=True)
            fp = os.path.join(a.dump_dir, f"um_model_nc{nc}_{addr:X}.onnx")
            open(fp, "wb").write(blob_all[:size])
            print(f"       -> {fp}")
    print(f"\n  可加载模型 {ok_n} 个，其中 nc>1 的 {multi} 个")
    return 0


if __name__ == "__main__":
    sys.exit(main())