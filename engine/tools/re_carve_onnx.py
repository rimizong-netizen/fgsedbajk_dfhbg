"""从运行中的 UM 进程内存里雕出【已解密的 ONNX 模型】

背景（逆向结论）：
  · UnifiedMonitorCore.exe = Nuitka 编译的 Python 3.12（native x64，无 .NET 元数据）
  · 模型文件 *.mxdm = "MXDM-v1-AES-256-GCM" 加密容器（MANIFEST.json 自证）
  · 运行时必然先解密成 ONNX protobuf 再交给 onnxruntime → 明文就在进程堆里

做法：
  1) OpenProcess(PROCESS_VM_READ|QUERY_INFORMATION)
  2) VirtualQueryEx 遍历已提交、可读的私有区域
  3) 逐块搜 ONNX 指纹（b"pytorch" / b"onnx::" / b"graph"）
  4) 命中处向前找 ir_version 起点（\\x08\\x06|\\x08\\x07），向后按 protobuf 长度做窗口导出
  5) 用 cv2.dnn.readNetFromONNX() 验证能否加载（成功即说明雕到了完整 ONNX）

用法：
    .venv\\Scripts\\python.exe tools\\re_carve_onnx.py --pid 10272 --out logs/um_model.onnx
    .venv\\Scripts\\python.exe tools\\re_carve_onnx.py --pid 10272 --scan-only
"""
import argparse
import ctypes
import ctypes.wintypes as wt
import os
import sys

k32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = (0x02, 0x04, 0x20, 0x40, 0x80)      # R, RW, EX_R, EX_RW, WC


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
        n = k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
        if not n:
            break
        base = mbi.BaseAddress or 0
        size = mbi.RegionSize or 0
        if (mbi.State == MEM_COMMIT and size
                and not (mbi.Protect & PAGE_GUARD)
                and mbi.Protect != PAGE_NOACCESS
                and (mbi.Protect & 0xFF) in READABLE):
            yield base, size
        addr = base + size
        if size == 0:
            addr += 0x1000


def read(h, base, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(base), buf, size, ctypes.byref(got)):
        return None
    return buf.raw[:got.value]


def find_onnx_start(data, hit):
    """从命中点附近向前找 protobuf 顶层起点：\\x08\\x06|\\x08\\x07 后跟 \\x12"""
    lo = max(0, hit - 4096)
    for i in range(hit, lo, -1):
        if data[i:i + 2] in (b"\x08\x06", b"\x08\x07", b"\x08\x08", b"\x08\x09"):
            nxt = data[i + 2:i + 3]
            if nxt and nxt[0] in (0x12, 0x10, 0x1A, 0x22):
                return i
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--out", default=os.path.join("logs", "um_model.onnx"))
    ap.add_argument("--scan-only", action="store_true")
    ap.add_argument("--max-dump", type=int, default=80, help="单次最大导出 MB")
    a = ap.parse_args()

    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, a.pid)
    if not h:
        print(f"❌ OpenProcess 失败 pid={a.pid} err={ctypes.get_last_error()}")
        return 2

    pats = [b"\x08\x07\x12\x0bpytorch", b"\x08\x06\x12\x0bpytorch",
            b"\x08\x08\x12\x0bpytorch", b"pytorch", b"onnx::"]
    hits = []
    total = 0
    for base, size in regions(h):
        if size > 512 * 1024 * 1024:               # 跳过超大映射（如 DirectML 显存镜像）
            continue
        total += size
        data = read(h, base, size)
        if not data:
            continue
        for p in pats:
            i = data.find(p)
            if i >= 0:
                hits.append((base, size, p.decode(), i, data))
                break
    print(f"  扫描 {total/1048576:.0f} MB 可读内存，命中 {len(hits)} 个候选区域")
    for base, size, p, i, _ in hits:
        print(f"    区域 0x{base:x} ({size/1048576:.1f} MB) 指纹={p} 偏移 0x{i:x}")

    if a.scan_only or not hits:
        k32.CloseHandle(h)
        return 0 if hits else 1

    # 逐个候选区域导出
    n = 0
    for base, size, p, i, data in hits:
        start = i if p.startswith("\\x08") else find_onnx_start(data, i)
        if start is None:
            print(f"    0x{base:x}: 未定位到 protobuf 起点，跳过")
            continue
        base_blob = data[start:start + a.max_dump * 1048576]
        out = a.out if n == 0 else a.out.replace(".onnx", f"_{n}.onnx")
        import cv2
        best = None
        size = len(base_blob)
        # 长度收敛：从全长开始，每次减 1MB，直到 cv2 能加载
        while size > 1024 * 1024:
            with open(out, "wb") as f:
                f.write(base_blob[:size])
            try:
                net = cv2.dnn.readNetFromONNX(out)
                if net is not None and not net.empty():
                    best = size
                    break
            except Exception:                      # noqa: BLE001
                pass
            size -= 1024 * 1024
        if best:
            print(f"    -> {out}  {best/1048576:.1f} MB  cv2可加载=True")
        else:
            print(f"    -> 候选 0x{base:x} 未能收敛出可加载 ONNX")
        n += 1
    k32.CloseHandle(h)
    return 0


if __name__ == "__main__":
    sys.exit(main())